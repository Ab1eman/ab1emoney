"""Бот на несколько людей (docs/accounts.md §5, тесты B1–B5 из §8.3).

Бюджет A — эталонная база владельца OWNER (он же админ), бюджет B — Боба с выдуманной меткой, VIEWER видит A,
LONER — пользователь без участия, STRANGER — не пользователь.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import sqlite3
from contextlib import closing

import pytest

from bot_support import OWNER, STRANGER, Tg
from budget.access import budgets, invites, setup, users
from budget.bot import digest, views
from budget.bot.session import BAD_LINK, Attempts
from budget.services import common, debts

BOB, VIEWER, LONER, NEWBIE = 3001, 3002, 3003, 3004
MARK = "МЕТКАБОБА"


def fingerprint(db) -> str:
    """Все строки файла бюджета: «ничего не изменилось» сравнивается по нему."""
    with closing(sqlite3.connect(db.path.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
        return hashlib.sha256("\n".join(conn.iterdump()).encode()).hexdigest()


def count_rows(db, table: str) -> int:
    with db.read() as conn:
        return common.scalar(conn, f"SELECT COUNT(*) FROM {table}")


class World:
    def __init__(self, tg: Tg) -> None:
        self.tg, self.hub = tg, tg.hub
        self.a = tg.pid
        with self.hub.core.write() as conn:
            self.admin = users.first_admin(conn)
            bob = users.create(conn, name="Боб", tg_user_id=BOB)
            budget_b = self.hub.create_budget(conn, "Мой бюджет", bob, self.admin.id, "web")
            viewer = users.create(conn, name="Зритель", tg_user_id=VIEWER)
            users.create(conn, name="Одиночка", tg_user_id=LONER)
            self.membership = budgets.grant_view(conn, self.admin, budgets.by_public_id(conn, self.a), viewer, "web")
        self.hub.init_budget(budget_b)
        self.b = budget_b.public_id

    def db(self, public_id: str):
        return self.hub.registry.open(public_id, readonly=False)

    def invite(self, **kw) -> str:
        with self.hub.core.write() as conn:
            return invites.create(conn, self.admin, label=kw.pop("label", "Мама"), kind=kw.pop("kind", "new_user"),
                                  grant_budget=kw.pop("grant", None), **kw)[1]


@pytest.fixture
def world(db) -> World:
    return World(Tg(db))


# ------------------------------------------------------------------ B1: незнакомые и приглашения
def test_b1_invite_creates_user_and_budget(world, caplog):
    token = world.invite()
    assert world.tg.send("350 кофе", user=NEWBIE) == []
    with caplog.at_level(logging.DEBUG):
        calls = world.tg.send(f"/start inv_{token}", user=NEWBIE, name="Мама")
    assert "это твой бюджет" in world.tg.texts(calls).lower()
    assert token not in caplog.text
    created = world.hub.bot_ctx(NEWBIE)
    assert created.role == "owner" and created.public_id not in (world.a, world.b)
    assert "Черновик" in world.tg.texts(world.tg.send("350 кофе", user=NEWBIE))
    # ссылка одноразовая: второму она не откроет ничего
    assert world.tg.texts(world.tg.send(f"/start inv_{token}", user=STRANGER)) == BAD_LINK
    assert world.hub.bot_user(STRANGER) is None


def test_b1_viewer_invite_and_bad_links(world):
    token = world.invite(kind="viewer", grant=world.a, label="Папа")
    calls = world.tg.send(f"/start inv_{token}", user=NEWBIE)
    assert "доступ открыт" in world.tg.texts(calls)
    assert world.hub.bot_ctx(NEWBIE).role == "viewer"
    for text in ("/start inv_мусор", "/start inv_" + "x" * 43, "/start setup_ABCDEFGH"):
        assert world.tg.texts(world.tg.send(text, user=STRANGER)) == BAD_LINK, text
    assert world.hub.bot_user(STRANGER) is None


def test_b1_invite_attempts_are_limited(world):
    # лимит считает ядро (10 неверных в час на личность); после него — понятное «Подожди час», не молчание (T5-21)
    answers = [world.tg.texts(world.tg.send("/start inv_" + "y" * 43, user=STRANGER)) for _ in range(12)]
    assert answers[:10] == [BAD_LINK] * 10
    assert all("Подожди час" in a for a in answers[10:])


def test_attempts_window_and_size():
    now = [0.0]
    limiter = Attempts(limit=2, window=10, size=2, clock=lambda: now[0])
    assert [limiter.allow(1) for _ in range(3)] == [True, True, False]
    now[0] = 11
    assert limiter.allow(1)
    limiter.allow(2)
    limiter.allow(3)
    assert list(limiter.seen) == [2, 3]


def test_setup_code_makes_first_admin(db, tmp_path):
    from budget.api.app import build_hub
    from budget.bot.main import build_dispatcher
    from bot_support import core

    fresh = tmp_path / "fresh"
    fresh.mkdir()
    hub = build_hub(core.make_config(fresh, auth_mode="cf_access"))
    with hub.core.write() as conn:                     # код из журнала в тесте подменяем известным
        from budget.access import core as core_db

        core_db.put_setting(conn, setup.CODE_KEY, setup._hash("ABCD2345"))  # noqa: SLF001
    tg = Tg(db, hub=hub)
    tg.dp = build_dispatcher(hub)
    assert tg.send("/start", user=NEWBIE) == []
    assert tg.texts(tg.send("/start setup_WRONG999", user=NEWBIE)) == BAD_LINK
    assert "это твой бюджет" in tg.texts(tg.send("/start setup_ABCD2345", user=NEWBIE)).lower()
    assert hub.bot_ctx(NEWBIE).role == "owner" and hub.bot_user(NEWBIE).is_admin
    assert tg.texts(tg.send("/start setup_ABCD2345", user=STRANGER)) == BAD_LINK


def test_standalone_run_polls_over_the_core(tmp_path, monkeypatch):
    """python -m budget bot: без FastAPI собирает то же ядро и берёт токен из .env."""
    from budget.api.app import build_hub
    from budget.bot import main
    from bot_support import FAKE_TOKEN, core

    config = core.make_config(tmp_path, tg_bot_token=FAKE_TOKEN, admin_tg_id=OWNER)
    build_hub(config)                                      # «сервер уже запускали»: core.sqlite есть
    seen = {}

    async def poll(config, hub, **kwargs):
        seen["known"], seen["budgets"] = hub.active_tg_ids(), len(hub.digest_targets())

    monkeypatch.setattr(main, "poll", poll)
    assert main.run(config) == 0
    assert seen == {"known": frozenset({OWNER}), "budgets": 1}


def test_bot_tests_have_no_stand_in_budget_context():
    """Страховка самой проверки: всё, что бот читает и пишет в этих тестах, идёт через его собственный контекст."""
    from budget import scope

    assert scope.current() is None


@pytest.mark.parametrize("text", ["350 кофе мбанк", "/rate 99"])
def test_update_without_budget_context_fails_and_writes_nothing(world, monkeypatch, caplog, text):
    """Если контекст из bot_ctx не доезжает до работы с базой, апдейт падает, а не пишет «куда-то» (C1, п. 3)."""
    before = fingerprint(world.db(world.a)), fingerprint(world.db(world.b))
    monkeypatch.setattr(world.hub, "run_in", lambda budget, fn, *args: fn(*args))     # без scope.use
    calls = world.tg.send(text)
    assert "Что-то пошло не так" in world.tg.texts(calls) and not world.tg.buttons(calls)
    assert "NoBudgetContext" in caplog.text
    assert (fingerprint(world.db(world.a)), fingerprint(world.db(world.b))) == before


def test_other_budgets_never_get_owners_personal_file(world):
    from budget import personal

    own = world.hub.bot_ctx(BOB)
    assert own.personal_path != personal.legacy_path() and own.personal_path.parent == own.folder
    assert own.folder.name == world.b


# ------------------------------------------------------------------ B2: без участия
def test_b2_user_without_membership_never_writes(world):
    before = fingerprint(world.db(world.a)), fingerprint(world.db(world.b))
    for text in ("350 кофе", "/onhand", "/undo", "/rate 99", "/start"):
        calls = world.tg.send(text, user=LONER)
        assert "недоступен" in world.tg.texts(calls), text
    assert "не открыт ни один бюджет" in world.tg.texts(world.tg.send("/budget", user=LONER))
    assert (fingerprint(world.db(world.a)), fingerprint(world.db(world.b))) == before


def test_disabled_user_gets_silence(world):
    with world.hub.core.write() as conn:
        users.set_disabled(conn, world.admin, users.by_tg(conn, BOB).id, True, "web")
    assert world.tg.send("/debts", user=BOB) == []


# ------------------------------------------------------------------ бюджеты не смешиваются
def test_each_owner_writes_into_own_budget(world):
    before_a = fingerprint(world.db(world.a))
    calls = world.tg.send(f"350 кофе {MARK}", user=BOB)
    card = world.tg.session.calls[-1]
    assert "Черновик" in card.text
    assert all(data.startswith(f"d:{world.b}:") for data in world.tg.buttons(calls).values())
    assert count_rows(world.db(world.b), "bot_drafts") == 1
    assert fingerprint(world.db(world.a)) == before_a
    assert MARK not in world.tg.texts(world.tg.send("/today"))


# ------------------------------------------------------------------ viewer: только чтение
READ_COMMANDS = ("/start", "/help", "/onhand", "/month", "/month 2026-11", "/today", "/debts", "/rate",
                 "/digest now")
WRITE_COMMANDS = ("350 кофе", "дал другу 3000", "/undo", "/rate 99", "/rate auto", "/digest off", "/digest")


def debtor(world) -> str:
    """Имя должника, которое находится однозначно. Берётся из тестовой базы: настоящих имён в коде нет."""
    def find(db):
        with db.read() as conn:
            for person in debts.debts_out(conn)["people"]:
                if person["owed_to_me"] >= debts.DUST and len(views.find_people(conn, person["display_name"])) == 1:
                    return person["display_name"]
        raise AssertionError("в эталонной базе нет подходящего должника")

    owner = world.hub.bot_ctx(OWNER)
    return world.hub.run_in(owner, find, owner.db)


def test_viewer_reads_on_read_only_connection(world, caplog):
    person = f"/person {debtor(world)}"
    before = fingerprint(world.db(world.a))
    for text in (*READ_COMMANDS, person):
        answer = world.tg.texts(world.tg.send(text, user=VIEWER))
        assert answer.startswith("Только просмотр: «Мой бюджет» (Владелец)"), (text, answer)
        assert "Что-то пошло не так" not in answer, text
    assert "ReadOnly" not in caplog.text and fingerprint(world.db(world.a)) == before


def test_viewer_cannot_write(world):
    before = fingerprint(world.db(world.a))
    for text in WRITE_COMMANDS:
        calls = world.tg.send(text, user=VIEWER)
        assert "только просмотр" in world.tg.texts(calls) and not world.tg.buttons(calls), text
    assert fingerprint(world.db(world.a)) == before


def test_viewer_has_no_reminder_and_no_write_help(world):
    person = f"/person {debtor(world)}"
    calls = world.tg.send(person, user=VIEWER)
    assert "Надёжность" in world.tg.texts(calls) and not world.tg.buttons(calls)
    owner = world.tg.buttons(world.tg.send(person))["Напомнить (текст)"]
    assert "только просмотр" in world.tg.alerts(world.tg.press(owner, 500, user=VIEWER))
    assert "/undo" not in world.tg.texts(world.tg.send("/help", user=VIEWER))


# ------------------------------------------------------------------ B3, B4: кнопки
def test_b3_revoked_viewer_cannot_press_owner_buttons(world):
    buttons = world.tg.buttons(world.tg.send("350 кофе"))
    before = fingerprint(world.db(world.a))
    assert "только просмотр" in world.tg.alerts(world.tg.press(buttons["✓ Сохранить"], 500, user=VIEWER))
    with world.hub.core.write() as conn:
        budgets.revoke(conn, world.admin, world.membership, "web")
    assert "недоступен" in world.tg.alerts(world.tg.press(buttons["✓ Сохранить"], 500, user=VIEWER))
    assert fingerprint(world.db(world.a)) == before


def test_b4_foreign_budget_or_draft_in_button(world):
    buttons = world.tg.buttons(world.tg.send("350 кофе"))
    before = fingerprint(world.db(world.a))
    calls = world.tg.press(buttons["✓ Сохранить"], 500, user=BOB)
    assert "недоступен" in world.tg.alerts(calls) and not world.tg.texts(calls)
    draft_id = buttons["✓ Сохранить"].split(":")[2]
    assert "Не нашёл" in world.tg.alerts(world.tg.press(f"d:{world.b}:{draft_id}:ok", 500, user=BOB))
    assert "недоступен" in world.tg.alerts(world.tg.press(f"p:{world.a}:1:card", 500, user=BOB))
    assert fingerprint(world.db(world.a)) == before and count_rows(world.db(world.b), "operations") == 0


# ------------------------------------------------------------------ /budget
def test_budget_switch_and_old_button_stays_in_its_budget(world):
    # админ открывает бюджет Боба: только чтение, в журнале одна запись за день
    buttons = world.tg.buttons(world.tg.send("350 кофе мбанк"))
    menu = world.tg.buttons(world.tg.send("/budget"))
    assert menu["✓ Мой бюджет"] == f"b:{world.a}" and menu["Мой бюджет · Боб · просмотр"] == f"b:{world.b}"
    before_b = fingerprint(world.db(world.b))
    calls = world.tg.press(menu["Мой бюджет · Боб · просмотр"], 700)
    assert "Сейчас: Мой бюджет · Боб · просмотр" in world.tg.texts(calls)
    assert "только просмотр" in world.tg.texts(world.tg.send("100 кофе"))
    assert world.tg.texts(world.tg.send("/debts")).startswith("Только просмотр: «Мой бюджет» (Боб)")
    # старая карточка своего бюджета по-прежнему пишет в свой
    ops = count_rows(world.db(world.a), "operations")
    assert "Записал" in world.tg.texts(world.tg.press(buttons["✓ Сохранить"], 500))
    assert count_rows(world.db(world.a), "operations") == ops + 1
    assert fingerprint(world.db(world.b)) == before_b
    with world.hub.core.read() as conn:
        assert common.scalar(conn, "SELECT COUNT(*) FROM core_audit WHERE action='budget.admin_view'") == 1


def test_budget_list_is_personal(world):
    assert list(world.tg.buttons(world.tg.send("/budget", user=BOB)).values()) == [f"b:{world.b}"]
    assert list(world.tg.buttons(world.tg.send("/budget", user=VIEWER)).values()) == [f"b:{world.a}"]
    assert "недоступен" in world.tg.alerts(world.tg.press(f"b:{world.a}", 500, user=BOB))
    assert world.hub.bot_ctx(BOB).public_id == world.b


def test_record_remembers_who(world):
    calls = world.tg.send("350 кофе мбанк", user=BOB)
    buttons = world.tg.buttons(calls)
    if "✓ Сохранить" not in buttons:                       # в пустом бюджете нет такого счёта или категории
        pytest.skip("в новом бюджете карточке чего-то не хватает")
    world.tg.press(buttons["✓ Сохранить"], 500, user=BOB)
    with world.db(world.b).read() as conn:
        row = common.row(conn, "SELECT actor, user_id FROM audit_log WHERE entity='operations' ORDER BY id DESC LIMIT 1")
    assert row == {"actor": "bot", "user_id": world.hub.bot_user(BOB).id}


# ------------------------------------------------------------------ B5: сводки
def enable_bobs_digest(world) -> None:
    """В новом бюджете сводка выключена, пока владелец сам не включит."""
    assert "по воскресеньям" in world.tg.texts(world.tg.send("/digest weekly", user=BOB))
    world.tg.session.calls.clear()


def test_b5_new_budget_gets_no_digest_until_asked(world, set_now):
    set_now("2026-12-06T21:00:30+06:00")
    assert asyncio.run(digest.tick_all(world.tg.bot, world.hub)) == 1
    assert {c.chat_id for c in world.tg.session.calls} == {OWNER}


def test_b5_digest_goes_to_owners_only_with_own_numbers(world, set_now):
    enable_bobs_digest(world)
    set_now("2026-12-06T21:00:30+06:00")
    assert asyncio.run(digest.tick_all(world.tg.bot, world.hub)) == 2
    sent: dict[int, str] = {}
    for call in world.tg.session.calls:
        sent[call.chat_id] = sent.get(call.chat_id, "") + call.text
    assert set(sent) == {OWNER, BOB}
    assert "Мне должны: 0 сом" in sent[BOB] and "Мне должны: 0 сом" not in sent[OWNER]
    assert asyncio.run(digest.tick_all(world.tg.bot, world.hub)) == 0


def test_b5_broken_budget_does_not_stop_others(world, set_now, monkeypatch, caplog):
    enable_bobs_digest(world)
    set_now("2026-12-06T21:00:30+06:00")
    real = digest.prepare

    def prepare(db):
        if db.path == world.db(world.a).path:
            raise RuntimeError("суммы и имена в тексте ошибки")
        return real(db)

    monkeypatch.setattr(digest, "prepare", prepare)
    assert asyncio.run(digest.tick_all(world.tg.bot, world.hub)) == 1
    assert "RuntimeError" in caplog.text and "суммы и имена" not in caplog.text
