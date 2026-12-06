"""Волна 2, часть FB «Бот» (поток T, findings/T5.md): исправления T5-1, 4, 5, 7, 8, 10, 11, 13, 17–20, 23, 25."""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone

import pytest
from aiogram.types import Chat, Message, Update, User

from bot_support import OWNER
from budget.bot import fmt, reminders, views
from budget.services import common, debts, operations
from test_accounts_bot import BOB, VIEWER
from test_files_bot import FIRST, PASSWORD, SUNDAY, exports, only_files, set_password
from test_reminders_bot import (MORNING, add_promise, buttons, delivered, documents, quiet, settings_of, tick,
                                world)  # noqa: F401 — фикстура world
from test_accounts_bot import debtor


def with_db(world, fn, write: bool = False):
    owner = world.hub.bot_ctx(OWNER)

    def inner():
        with (owner.db.write() if write else owner.db.read()) as conn:
            return fn(conn)

    return world.hub.run_in(owner, inner)


def day(world, set_now, number: int, hour: str = "09:05") -> None:
    world.tg.session.calls.clear()
    set_now(f"2026-12-{number:02d}T{hour}:00+06:00")


# ------------------------------------------------------------------ T5-1 «Пришло» после удаления операции
def test_got_it_after_the_operation_was_deleted_makes_a_new_income(world, set_now):
    set_now(MORNING)
    tick(world)
    got = next(d for d in buttons(world, "in") if d.endswith(":ok"))
    ident = int(got.split(":")[3])
    world.tg.press(got, 900, text="Ожидается доход")
    first = with_db(world, lambda c: common.scalar(c, "SELECT operation_id FROM expected_incomes WHERE id=?", (ident,)))
    assert first
    with_db(world, lambda c: operations.delete(c, first, "miniapp"), write=True)
    # как на проде 2026-12-04: операцию стёрли, а доход остался в «ожидается» (или связан с мёртвой операцией)
    with_db(world, lambda c: c.execute("UPDATE expected_incomes SET status='expected', operation_id=? WHERE id=?",
                                       (first, ident)), write=True)
    calls = world.tg.press(got, 900, text="Ожидается доход")
    assert "Отмечено: пришло" in world.tg.texts(calls)
    status, linked, deleted = with_db(world, lambda c: (
        common.scalar(c, "SELECT status FROM expected_incomes WHERE id=?", (ident,)),
        common.scalar(c, "SELECT operation_id FROM expected_incomes WHERE id=?", (ident,)),
        common.scalar(c, "SELECT deleted_at FROM operations WHERE id=(SELECT operation_id FROM expected_incomes "
                         "WHERE id=?)", (ident,))))
    assert status == "received" and linked and linked != first and deleted is None, "деньги на счёте есть"
    alive = with_db(world, lambda c: common.scalar(
        c, "SELECT COUNT(*) FROM operations WHERE client_id LIKE ? AND deleted_at IS NULL", (f"bot:rem:in:{ident}%",)))
    assert alive == 1


def test_got_it_never_marks_received_with_a_dead_operation(world, set_now, monkeypatch):
    """Даже если ядро вернёт удалённую операцию, бот доход не отметит — защита и на стороне бота."""
    set_now(MORNING)
    tick(world)
    got = next(d for d in buttons(world, "in") if d.endswith(":ok"))
    ident = int(got.split(":")[3])
    real = reminders.plan.receive_income

    def broken(conn, i, data, actor):
        out = real(conn, i, data, actor)
        conn.execute("UPDATE operations SET deleted_at='2026-12-01T00:00:00+06:00' WHERE id="
                     "(SELECT operation_id FROM expected_incomes WHERE id=?)", (i,))
        return out

    monkeypatch.setattr(reminders.plan, "receive_income", broken)
    alerts = world.tg.alerts(world.tg.press(got, 900, text="Ожидается доход"))
    assert "запиши его в приложении" in alerts
    assert with_db(world, lambda c: common.scalar(c, "SELECT status FROM expected_incomes WHERE id=?",
                                                  (ident,))) == "expected", "откат: доход остался ожидаемым"


# ------------------------------------------------------------------ T5-23 «как вчера» после удаления
def test_repeat_hint_after_deleting_the_record_does_not_lie(world, set_now, monkeypatch):
    owner = world.hub.bot_ctx(OWNER)
    account = with_db(world, lambda c: common.row(c, "SELECT id FROM accounts WHERE is_archived=0 AND currency='KGS' "
                                                     "ORDER BY id"))
    category = with_db(world, lambda c: common.row(
        c, "SELECT c.id FROM categories c JOIN category_groups g ON g.id=c.group_id WHERE g.kind='expense' "
           "ORDER BY c.id"))
    suggestion = {"merchant": "Тестовое кафе", "category_id": category["id"], "category_name": "Кафе",
                  "account_id": account["id"], "account_name": "Счёт", "amount": 35000, "currency": "KGS",
                  "times": 3, "last_ts": MORNING, "usual_time": "09:00",
                  "operation": {"type": "expense", "amount": -35000, "account_id": account["id"],
                                "category_id": category["id"], "merchant": "Тестовое кафе"}}
    monkeypatch.setattr(reminders.repeat, "suggestions", lambda conn, now, limit=5: [suggestion])
    set_now(MORNING)
    quiet(world)
    settings_of(world, OWNER, promises=False, incomes=False, obligations=False, credit=False, repeat_hint=True)
    with_db(world, lambda c: c.execute("DELETE FROM settings WHERE key=?", (reminders.SENT_KEY,)), write=True)
    assert tick(world) == 1
    (button,) = [b.callback_data for row in delivered(world)[0].reply_markup.inline_keyboard for b in row]
    world.tg.press(button, 900)
    rid = with_db(world, lambda c: common.scalar(c, "SELECT id FROM operations WHERE client_id LIKE 'bot:rep:%'"))
    with_db(world, lambda c: operations.delete(c, rid, "miniapp"), write=True)
    alerts = world.tg.alerts(world.tg.press(button, 900))
    assert "потом удалили" in alerts
    assert with_db(world, lambda c: common.scalar(
        c, "SELECT COUNT(*) FROM operations WHERE client_id LIKE 'bot:rep:%' AND deleted_at IS NULL")) == 0


# ------------------------------------------------------------------ T5-7 сбой посреди рассылки
def test_failure_in_the_middle_of_the_mailing_does_not_repeat_delivered(world, set_now, monkeypatch):
    add_promise(world)
    quiet(world)
    set_now(MORNING)
    real, state = world.tg.bot.send_message, {"n": 0}

    async def flaky(chat_id, text, **kwargs):
        state["n"] += 1
        if state["n"] == 2:
            raise RuntimeError("сеть")
        return await real(chat_id, text, **kwargs)

    monkeypatch.setattr(world.tg.bot, "send_message", flaky)
    tick(world)                                    # один ушёл, на втором сбой
    tick(world)                                    # следующий тик досылает только недоставленное
    texts = [m.text for m in delivered(world)]
    assert len(texts) >= 2 and len(texts) == len(set(texts)), texts
    before = len(texts)
    assert tick(world) == 0 and len(delivered(world)) == before, "день закрыт"


# ------------------------------------------------------------------ T5-8 просроченные обещания
def promise_days(world, set_now, name: str, days) -> list[int]:
    found = []
    for number in days:
        day(world, set_now, number)
        tick(world)
        if any(name in m.text and "обещал вернуть" in m.text for m in delivered(world)):
            found.append(number)
    return found


def test_overdue_promise_is_reminded_less_and_less_and_then_stops(world, set_now):
    quiet(world)
    settings_of(world, OWNER, incomes=False, obligations=False, credit=False)
    name = debtor(world)
    with_db(world, lambda c: c.execute("UPDATE promises SET status='kept' WHERE status='open'"), write=True)
    add_promise(world, due="2026-11-20")
    assert promise_days(world, set_now, name, range(1, 32)) == [1, 2, 4, 8, 15, 22, 29]


def test_snooze_works_for_promises(world, set_now):
    quiet(world)
    settings_of(world, OWNER, incomes=False, obligations=False, credit=False)
    name = debtor(world)
    with_db(world, lambda c: c.execute("UPDATE promises SET status='kept' WHERE status='open'"), write=True)
    add_promise(world, due="2026-11-20")
    assert promise_days(world, set_now, name, range(1, 5)) == [1, 2, 4]
    later = next(d for d in buttons(world, "pr") if d.endswith(":zz"))
    assert "напомню завтра" in world.tg.texts(world.tg.press(later, 900, text=f"{name}: обещал вернуть"))
    day(world, set_now, 5)
    tick(world)
    assert any(m.text.startswith("Напоминаю:") and name in m.text for m in delivered(world)), \
        "отложенное пришло завтра, хотя по графику следующее — через 4 дня"
    assert promise_days(world, set_now, name, range(6, 9)) == []


# ------------------------------------------------------------------ T5-4 новый человек
def test_new_person_button_creates_the_person_once(world):
    calls = world.tg.send("дал Рустаму 3000")
    assert "Новый: Рустам" in world.tg.buttons(calls)
    assert "в людях такого нет" in world.tg.texts(calls)
    persons = lambda: with_db(world, lambda c: common.scalar(c, "SELECT COUNT(*) FROM people WHERE display_name='Рустам'"))
    assert persons() == 0
    new = world.tg.buttons(calls)["Новый: Рустам"]
    world.tg.press(new, 900)
    calls = world.tg.press(new, 900)               # двойное нажатие
    assert persons() == 1 and "Человек: Рустам" in world.tg.texts(calls)
    save = world.tg.buttons(calls).get("✓ Сохранить")
    if save is None:                               # счёт по умолчанию не определён — выбираем первый
        accounts = world.tg.buttons(world.tg.press(world.tg.buttons(calls)["Счёт…"], 900))
        calls = world.tg.press(next(v for k, v in accounts.items() if ":acc:" in v), 900)
        save = world.tg.buttons(calls)["✓ Сохранить"]
    ops = with_db(world, lambda c: common.scalar(c, "SELECT COUNT(*) FROM operations"))
    assert "Записал: Займ выдан" in world.tg.texts(world.tg.press(save, 900))
    assert with_db(world, lambda c: common.scalar(c, "SELECT COUNT(*) FROM operations")) > ops
    owed = with_db(world, lambda c: debts.owed(c, common.scalar(c, "SELECT id FROM people WHERE display_name='Рустам'"))[0])
    assert owed >= 300000, "долг записан на нового человека"


# ------------------------------------------------------------------ T5-5 «кредитные средства +3%»
def credit_account(world) -> dict:
    with_db(world, lambda c: c.execute("UPDATE accounts SET transfer_fee_bp=300 WHERE id="
                                       "(SELECT id FROM accounts WHERE kind='credit_card' AND is_archived=0 "
                                       "ORDER BY sort, id LIMIT 1)"), write=True)
    return with_db(world, lambda c: common.row(c, "SELECT * FROM accounts WHERE kind='credit_card' AND is_archived=0 "
                                                  "ORDER BY sort, id"))


def fee_rows(world) -> int:
    return with_db(world, lambda c: common.scalar(c, "SELECT COUNT(*) FROM operations WHERE is_fee=1 "
                                                     "AND deleted_at IS NULL"))


def test_credit_funds_switch_for_saving_and_it_is_remembered(world):
    account = credit_account(world)
    calls = world.tg.send("отложил 5000")
    picked = world.tg.buttons(world.tg.press(world.tg.buttons(calls)["Счёт…"], 900))
    calls = world.tg.press(picked[account["name"]], 900)
    assert "Кредитные средства +3%: да" in world.tg.texts(calls)
    off = world.tg.buttons(calls)["Кредитные средства: выключить"]
    calls = world.tg.press(off, 900)
    assert "Кредитные средства +3%: нет" in world.tg.texts(calls)
    assert "Кредитные средства: включить" in world.tg.buttons(calls)
    before = fee_rows(world)
    assert "Записал" in world.tg.texts(world.tg.press(world.tg.buttons(calls)["✓ Сохранить"], 900))
    assert fee_rows(world) == before, "комиссии нет: свои деньги"
    # запомнилось для «своих денег»; для людей выбор отдельный
    again = world.tg.send("отложил 3000")
    assert "Кредитные средства +3%: нет" in world.tg.texts(again) or "Кредитные средства" not in world.tg.texts(again)


def test_credit_funds_switch_on_gives_the_fee(world):
    account = credit_account(world)
    with_db(world, lambda c: c.execute("INSERT INTO settings (key, value, updated_at) VALUES ('bot_credit_fee', "
                                       "'{\"own\": false}', '2026-12-01T00:00:00+06:00')"), write=True)
    calls = world.tg.send("отложил 5000")
    picked = world.tg.buttons(world.tg.press(world.tg.buttons(calls)["Счёт…"], 900))
    calls = world.tg.press(picked[account["name"]], 900)
    assert "Кредитные средства +3%: нет" in world.tg.texts(calls)
    calls = world.tg.press(world.tg.buttons(calls)["Кредитные средства: включить"], 900)
    assert "Комиссия 150 сом" in world.tg.texts(calls)
    before = fee_rows(world)
    world.tg.press(world.tg.buttons(calls)["✓ Сохранить"], 900)
    assert fee_rows(world) == before + 1


# ------------------------------------------------------------------ T5-13 переплата
def test_overpaid_person_is_not_shown_as_owing(world, monkeypatch):
    monkeypatch.setattr(views.debts, "owed", lambda conn, person_id: (-200000, 0))
    result = {"operation": {"type": "loan_back", "amount": 200000, "currency": "KGS", "category_name": None,
                            "person_name": "Иван", "account_name": "Счёт"},
              "debt_event": {"person_id": 1}, "warnings": []}
    text = with_db(world, lambda c: views.recorded(c, result))
    assert "переплатил мне 2 000 сом" in text and "−" not in text.split("\n")[1]


# ------------------------------------------------------------------ T5-17 длинные строки
def test_split_text_keeps_every_word_of_a_long_line():
    long = "слово " * 1500
    parts = fmt.split_text(long)
    assert all(len(p) <= fmt.MAX_MESSAGE for p in parts) and len(parts) > 1
    assert " ".join(parts).split() == long.split()
    solid = "ы" * 9000
    assert "".join(fmt.split_text(solid)) == solid


# ------------------------------------------------------------------ T5-18, T5-25 отчёт и копия
def test_month_report_catches_up_and_skips_empty_budgets(world, set_now):
    only_files(world)
    settings_of(world, OWNER, weekly_backup=False)
    settings_of(world, BOB, weekly_backup=False)
    set_now("2026-12-03T09:05:00+06:00")                       # бота не было 1-го — догоняем
    assert tick(world) == 1
    (sent,) = documents(world)
    assert sent.chat_id == OWNER and sent.caption.startswith("Отчёт за ноябрь 2026"), "Боб пуст — ему не шлём"
    assert tick(world) == 0
    set_now("2026-12-09T09:05:00+06:00")
    world.tg.session.calls.clear()
    with_db(world, lambda c: c.execute("DELETE FROM settings WHERE key=?", (reminders.REPORT_SENT_KEY,)), write=True)
    assert tick(world) == 0 and not documents(world), "после 7-го числа не догоняем"


def test_backup_catches_up_until_wednesday_and_tells_about_missing_password(world, set_now):
    only_files(world)
    for who in (OWNER, BOB):
        settings_of(world, who, month_report=False)
    set_password(world, PASSWORD)
    set_now("2026-12-07T09:05:00+06:00")                       # понедельник: воскресенье пропущено
    assert tick(world) == 1 and len(documents(world)) == 1
    assert tick(world) == 0, "за неделю одна"
    set_now("2026-12-13T09:05:00+06:00")                       # новое воскресенье, пароль убрали
    set_password(world, None)
    assert tick(world) == 1 and len(documents(world)) == 1
    note = delivered(world)[-1]
    assert "не задан пароль" in note.text and note.chat_id == OWNER
    assert tick(world) == 0, "одно сообщение в воскресенье"
    set_now("2026-12-17T09:05:00+06:00")                       # четверг — поздно
    set_password(world, PASSWORD)
    world.tg.session.calls.clear()
    with_db(world, lambda c: c.execute("DELETE FROM settings WHERE key=?", (reminders.BACKUP_SENT_KEY,)), write=True)
    assert tick(world) == 0 and not documents(world)


# ------------------------------------------------------------------ T5-19 «Вернул» несколько раз
def test_returned_button_does_not_pile_up_cards(world, set_now):
    add_promise(world)
    set_now(MORNING)
    tick(world)
    returned = next(d for d in buttons(world, "pr") if d.endswith(":ok"))
    world.tg.press(returned, 900, text="Иван обещал вернуть")
    alerts = world.tg.alerts(world.tg.press(returned, 900, text="Иван обещал вернуть"))
    assert "уже ниже" in alerts
    assert with_db(world, lambda c: common.scalar(
        c, "SELECT COUNT(*) FROM bot_drafts WHERE status='pending' AND text LIKE '% вернул %'")) == 1


# ------------------------------------------------------------------ T5-20 правка сообщения
def test_edited_message_gets_an_answer(world):
    message = Message(message_id=77, date=datetime.now(timezone.utc), edit_date=1, chat=Chat(id=OWNER, type="private"),
                      from_user=User(id=OWNER, is_bot=False, first_name="T"), text="350 кофе правка")
    calls = world.tg._feed(Update(update_id=77, edited_message=message))
    assert "Исправление сообщения не вижу" in world.tg.texts(calls)
    stranger = Message(message_id=78, date=datetime.now(timezone.utc), edit_date=1, chat=Chat(id=555, type="private"),
                       from_user=User(id=555, is_bot=False, first_name="X"), text="x")
    assert world.tg._feed(Update(update_id=78, edited_message=stranger)) == [], "чужим — молчание"


def test_polling_asks_for_edited_messages():
    source = open(__import__("budget.bot.main", fromlist=["x"]).__file__, encoding="utf-8").read()
    assert '"edited_message"' in source


# ------------------------------------------------------------------ T5-10, T5-11 тексты
def test_report_caption_and_app_text(world, set_now):
    assert fmt.month_name("2026-11") == "ноябрь 2026"
    assert "пока недоступно" in world.tg.texts(world.tg.send("/app"))
    assert "WEBAPP" not in world.tg.texts(world.tg.send("/app"))


# ------------------------------------------------------------------ заявка FA: уведомления о входе, отказы приглашений, просмотрщик
def test_login_notices_go_to_the_old_telegram_and_are_marked(world):
    import asyncio

    from budget.access import user_settings

    item = {"tg_user_id": 777001, "at": "2026-12-06T09:00:00+06:00", "text": "К аккаунту добавлен новый вход."}
    with world.hub.core.write() as conn:
        user_settings._put(conn, world.admin.id, user_settings.TG_OUTBOX, [item])       # noqa: SLF001
    assert asyncio.run(reminders.tg_notices(world.tg.bot, world.hub)) == 1
    (sent,) = [m for m in delivered(world)]
    assert sent.chat_id == 777001 and sent.text == item["text"]
    with world.hub.core.read() as conn:
        assert user_settings.pending_tg_notices(conn) == []
    assert asyncio.run(reminders.tg_notices(world.tg.bot, world.hub)) == 0


def test_invite_refusals_are_explained_not_hidden(world):
    token = world.invite()
    text = world.tg.texts(world.tg.send(f"/start inv_{token}", user=BOB))     # у Боба бюджет уже есть
    assert text and "Ссылка недействительна" not in text and "Готово" not in text


def test_viewer_does_not_see_promise_texts_and_comments(world):
    name = debtor(world)
    owner = world.hub.bot_ctx(OWNER)

    def create(conn):
        from budget.services import debts as d
        conn.execute("UPDATE promises SET status='kept' WHERE status='open'")
        person = common.scalar(conn, "SELECT id FROM people WHERE display_name=?", (name,))
        d.create_promise(conn, {"client_id": "promise-secret-01", "person_id": person, "amount": None,
                                "due_from": "2026-12-07", "due_to": "2026-12-07", "trigger": "date",
                                "expected_income_id": None, "text": "верну за секретный ноутбук",
                                "include_in_forecast": True}, "bot")

    world.hub.run_in(owner, lambda: __import__("test_reminders_bot")._write(owner, create))
    mine = world.tg.texts(world.tg.send("/debts"))
    assert "секретный ноутбук" in mine, "владелец тексты видит"
    theirs = world.tg.texts(world.tg.send("/debts", user=VIEWER))
    assert "секретный" not in theirs and "обещал вернуть" in theirs
    assert "секретный" not in world.tg.texts(world.tg.send(f"/person {name}", user=VIEWER))
    hidden = with_db(world, lambda c: views.today_text(c, True))
    assert "Сегодня" in hidden


# ------------------------------------------------------------------ перепроверка волны 3 (T5-R1, R2, R4, R6, R7)
def record_income_by_hand(world, wanted: int | None = None):
    """Доход под сегодняшнее ожидание записан руками (как зарплата 03.12), ожидание не отмечено."""
    from budget.services import plan

    def run(conn):
        e = (common.row(conn, "SELECT * FROM expected_incomes WHERE id=?", (wanted,)) if wanted else
             common.row(conn, "SELECT * FROM expected_incomes WHERE status='expected' ORDER BY id"))
        account = e["account_id"] or common.scalar(conn, "SELECT id FROM accounts WHERE is_archived=0 AND currency=? "
                                                         "ORDER BY id", (e["currency"],))
        created, _ = operations.create(conn, {
            "client_id": "hand-income-0001", "ts": "2026-12-01T08:00:00+06:00", "account_id": account,
            "amount": e["amount"], "currency": e["currency"], "type": "income",
            "category_id": plan.income_category(conn, e), "person_id": None, "merchant": e["title"], "comment": None,
            "one_off": False, "fee": 0, "fee_to_debt": None, "counter_account_id": None, "counter_amount": None,
            "source": "manual"}, "miniapp")
        return e["id"], created["operation"]["id"]

    return with_db(world, run, write=True)


def test_income_already_recorded_by_hand_is_not_reminded(world, set_now):
    set_now(MORNING)
    quiet(world)
    ident, _ = record_income_by_hand(world)
    tick(world)
    assert f":in:{ident}:" not in " ".join(buttons(world, "in")), "по записанному доходу напоминания нет"


def test_got_it_links_the_recorded_income_instead_of_duplicating(world, set_now):
    set_now(MORNING)
    quiet(world)
    tick(world)
    ident = int(next(d for d in buttons(world, "in") if d.endswith(":ok")).split(":")[3])
    got = next(d for d in buttons(world, "in") if d.endswith(f":in:{ident}:ok"))
    ident, op_id = record_income_by_hand(world, ident)
    before = with_db(world, lambda c: common.scalar(c, "SELECT COUNT(*) FROM operations"))
    calls = world.tg.press(got, 900, text="Доход не отмечен")
    assert "Уже записан" in world.tg.texts(calls) and "отметил полученным" in world.tg.texts(calls)
    assert with_db(world, lambda c: common.scalar(c, "SELECT COUNT(*) FROM operations")) == before
    assert with_db(world, lambda c: common.row(c, "SELECT status, operation_id FROM expected_incomes WHERE id=?",
                                               (ident,))) == {"status": "received", "operation_id": op_id}


def test_new_person_for_my_debt_gets_the_new_button(world):
    calls = world.tg.send("взял в долг у Нурлана 2000")
    assert "Новый: Нурлан" in world.tg.buttons(calls)
    assert "✓ Сохранить" not in world.tg.buttons(calls), "без человека долг не пишем"


def test_onhand_says_balances_are_not_counted(world):
    from budget.services import forecast

    month = "2026-12"
    note = with_db(world, lambda c: forecast.forecast(c, month).get("balances_note"))
    text = world.tg.texts(world.tg.send("/onhand"))
    if note:
        assert note.lower() in text


@pytest.mark.parametrize("text, expected", [
    ("99999999999 кофе", "Слишком большая сумма"),
    ("500 руб такси", "Рубли не поддерживаю"),
    ("31.02 300 кофе", "Нет такой даты"),
])
def test_parse_problems_are_explained(world, text, expected):
    answer = world.tg.texts(world.tg.send(text))
    assert expected in answer and "Сохранить" not in answer


def test_plain_amounts_are_not_taken_for_problems(world):
    for text in ("350 кофе", "350р кофе"):
        answer = world.tg.texts(world.tg.send(text))
        assert "Сумма: 350 сом" in answer and "Рубли" not in answer and "Слишком" not in answer


def test_fee_text_after_loan_mentions_the_switch():
    text = views._warning_text({"code": "fee_applied", "text": "С кредитки взята комиссия 3% = 90 сом. "
                                                                  "Своими деньгами было бы бесплатно. Добавил к долгу."})
    assert "Кредитные средства" in text and "Добавил к долгу" in text and "Своими деньгами" not in text
