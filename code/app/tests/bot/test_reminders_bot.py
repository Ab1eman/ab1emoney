"""Напоминания и «как вчера» (волна 6): получатели, время, кнопки, отложить, чужие.

Бюджет A — эталонная база владельца OWNER (в ней на «сегодня» есть ожидаемый доход), B — пустой бюджет Боба.
Расписание событий — настоящее (services.schedule), подменена только отправка в Telegram.
"""
from __future__ import annotations

import asyncio
import re

import pytest
from aiogram.methods import SendDocument, SendMessage

from bot_support import OWNER, Tg
from budget.access import user_settings, users
from budget.bot import reminders
from budget.services import common, debts, encrypted_backup
from test_accounts_bot import BOB, VIEWER, World, count_rows, debtor, fingerprint

MORNING = "2026-12-01T09:05:00+06:00"


@pytest.fixture
def world(db) -> World:
    return World(Tg(db))


def tick(world: World) -> int:
    return asyncio.run(reminders.tick(world.tg.bot, world.hub))


def delivered(world: World) -> list[SendMessage]:
    return [c for c in world.tg.session.calls if isinstance(c, SendMessage)]


def buttons(world: World, code: str) -> list[str]:
    return [b.callback_data for m in delivered(world) if m.reply_markup
            for row in m.reply_markup.inline_keyboard for b in row if f":{code}:" in (b.callback_data or "")]


def settings_of(world: World, tg_user: int, **changes) -> None:
    with world.hub.core.write() as conn:
        user_settings.patch_reminders(conn, users.by_tg(conn, tg_user).id, changes, "bot")


def quiet(world: World) -> None:
    """Без файлов: отчёт 1-го числа и копия приходят в свои дни и мешали бы считать остальное."""
    for who in (OWNER, BOB):
        settings_of(world, who, month_report=False, weekly_backup=False)


def documents(world: World) -> list[SendDocument]:
    return [c for c in world.tg.session.calls if isinstance(c, SendDocument)]


def add_promise(world: World, due: str = "2026-12-01") -> int:
    name = debtor(world)
    owner = world.hub.bot_ctx(OWNER)

    def create(conn):
        person = common.scalar(conn, "SELECT id FROM people WHERE display_name=?", (name,))
        out, _ = debts.create_promise(conn, {"client_id": "promise-test-0001", "person_id": person, "amount": None,
                                             "due_from": due, "due_to": due, "trigger": "date", "expected_income_id": None,
                                             "text": None, "include_in_forecast": True}, "bot")
        return out["id"]

    return world.hub.run_in(owner, _write, owner, create)


def _write(owner, fn):
    with owner.db.write() as conn:
        return fn(conn)


def test_morning_reminders_go_to_the_owner_once(world, set_now):
    add_promise(world)
    set_now(MORNING)
    assert tick(world) > 0
    chats = {m.chat_id for m in delivered(world)}
    assert chats == {OWNER}, "зрителю, Бобу и чужим ничего: только владельцу бюджета с событиями"
    text = " ".join(m.text for m in delivered(world))
    assert "обещал вернуть" in text and "Ожидается доход" in text
    assert all(len(data.encode()) <= 64 for code in ("pr", "in") for data in buttons(world, code))
    assert buttons(world, "pr") and buttons(world, "in")
    before = len(delivered(world))
    assert tick(world) == 0 and len(delivered(world)) == before


def test_time_and_switches(world, set_now):
    add_promise(world)
    quiet(world)
    set_now("2026-12-01T08:59:00+06:00")
    assert tick(world) == 0 and not delivered(world)
    set_now(MORNING)
    settings_of(world, OWNER, enabled=False)
    assert tick(world) == 0 and not delivered(world)
    settings_of(world, OWNER, enabled=True, promises=False, incomes=False, obligations=False, credit=False)
    assert tick(world) == 0 and not delivered(world)          # включено, но все виды выключены
    settings_of(world, OWNER, promises=True)
    assert tick(world) > 0                                    # передумал в то же утро — получил сразу
    assert "обещал вернуть" in delivered(world)[0].text


def test_each_budget_gets_only_its_own_and_one_failure_does_not_stop_others(world, set_now, monkeypatch, caplog):
    set_now(MORNING)
    real = reminders.prepare

    def prepare(db, kinds):
        if db.path == world.db(world.b).path:
            raise RuntimeError("суммы и имена в тексте ошибки")
        return real(db, kinds)

    monkeypatch.setattr(reminders, "prepare", prepare)
    assert tick(world) > 0 and {m.chat_id for m in delivered(world)} == {OWNER}
    assert "RuntimeError" in caplog.text and "суммы и имена" not in caplog.text


def test_got_it_button_marks_the_income_once(world, set_now):
    set_now(MORNING)
    tick(world)
    got = next(d for d in buttons(world, "in") if d.endswith(":ok"))
    ops = count_rows(world.db(world.a), "operations")
    calls = world.tg.press(got, 900, text="Ожидается доход")
    assert "Отмечено: пришло" in world.tg.texts(calls)
    assert count_rows(world.db(world.a), "operations") == ops + 1
    assert "уже отмечен" in world.tg.alerts(world.tg.press(got, 900))
    assert count_rows(world.db(world.a), "operations") == ops + 1


def test_returned_button_opens_a_normal_draft_card(world, set_now):
    add_promise(world)
    set_now(MORNING)
    tick(world)
    returned = next(d for d in buttons(world, "pr") if d.endswith(":ok"))
    ops = count_rows(world.db(world.a), "operations")
    calls = world.tg.press(returned, 900, text="Иван обещал вернуть")
    assert "Черновик" in world.tg.texts(calls) and "оформляю возврат ниже" in world.tg.texts(calls)
    assert count_rows(world.db(world.a), "operations") == ops, "деньги записывает только кнопка «Сохранить»"


def test_snooze_brings_the_reminder_back_tomorrow(world, set_now):
    set_now(MORNING)
    tick(world)
    later = next(d for d in buttons(world, "in") if d.endswith(":zz"))
    assert "напомню завтра" in world.tg.texts(world.tg.press(later, 900, text="Ожидается доход «Тест»"))
    world.tg.session.calls.clear()
    set_now("2026-12-02T09:05:00+06:00")
    tick(world)
    assert any(m.text.startswith("Напоминаю: Ожидается доход «Тест»") for m in delivered(world))
    world.tg.session.calls.clear()
    set_now("2026-12-03T09:05:00+06:00")
    tick(world)
    assert not any(m.text.startswith("Напоминаю:") for m in delivered(world)), "отложенное приходит один раз"


def test_foreign_and_viewer_buttons_do_nothing(world, set_now):
    add_promise(world)
    set_now(MORNING)
    tick(world)
    data = [*buttons(world, "pr"), *buttons(world, "in")]
    before = fingerprint(world.db(world.a)), fingerprint(world.db(world.b))
    for one in data:
        assert "недоступен" in world.tg.alerts(world.tg.press(one, 900, user=BOB)), one
        assert "только просмотр" in world.tg.alerts(world.tg.press(one, 900, user=VIEWER)), one
    assert (fingerprint(world.db(world.a)), fingerprint(world.db(world.b))) == before


def test_repeat_hint_is_off_by_default_and_works_once_on(world, set_now, monkeypatch):
    owner = world.hub.bot_ctx(OWNER)
    with owner.db.read() as conn:
        account = common.row(conn, "SELECT id FROM accounts WHERE is_archived=0 AND currency='KGS' ORDER BY id")
        category = common.row(conn, "SELECT c.id FROM categories c JOIN category_groups g ON g.id=c.group_id "
                                    "WHERE g.kind='expense' ORDER BY c.id")
    suggestion = {"merchant": "Тестовое кафе", "category_id": category["id"], "category_name": "Кафе",
                  "account_id": account["id"], "account_name": "Счёт", "amount": 35000, "currency": "KGS",
                  "times": 3, "last_ts": MORNING, "usual_time": "09:00",
                  "operation": {"type": "expense", "amount": -35000, "account_id": account["id"],
                                "category_id": category["id"], "merchant": "Тестовое кафе"}}
    monkeypatch.setattr(reminders.repeat, "suggestions", lambda conn, now, limit=5: [suggestion])
    set_now(MORNING)
    quiet(world)
    settings_of(world, OWNER, promises=False, incomes=False, obligations=False, credit=False)
    assert tick(world) == 0 and not delivered(world), "по умолчанию «как вчера» выключено"
    settings_of(world, OWNER, repeat_hint=True)
    world.hub.run_in(owner, lambda: _write(owner, lambda c: c.execute("DELETE FROM settings WHERE key=?",
                                                                      (reminders.SENT_KEY,))))
    assert tick(world) == 1
    (message,) = delivered(world)
    (button,) = [b.callback_data for row in message.reply_markup.inline_keyboard for b in row]
    assert button.startswith(f"y:{owner.public_id}:") and len(button.encode()) <= 64
    assert tick(world) == 0, "за день предлагаем один раз"
    ops = count_rows(world.db(world.a), "operations")
    done = world.tg.press(button, 900)
    assert "Записал: Расход · 350 сом" in world.tg.texts(done) and count_rows(world.db(world.a), "operations") == ops + 1
    world.tg.press(button, 900)
    assert count_rows(world.db(world.a), "operations") == ops + 1, "повторное нажатие не двоит запись"
    assert "устарела" in world.tg.alerts(world.tg.press(f"y:{owner.public_id}:7", 900))
    assert "недоступен" in world.tg.alerts(world.tg.press(button, 900, user=BOB))
    assert "только просмотр" in world.tg.alerts(world.tg.press(button, 900, user=VIEWER))
