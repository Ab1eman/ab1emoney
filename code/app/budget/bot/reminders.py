"""Напоминания и «как вчера» (волна 6): расписание ядра → сообщения владельцу бюджета с кнопками.

Получатель — только `tg_user_id` владельца бюджета (Hub.reminder_targets): зрители и админ в чужом бюджете
напоминаний не получают. Время, виды и включённость — настройки человека в core; отметки «уже слали» и
отложенное — в настройках самого бюджета (ключи bot_*), как у сводки.
Сбой одного бюджета не мешает остальным.
"""
from __future__ import annotations

import asyncio
import json
import logging
import sqlite3
from datetime import datetime

from aiogram.types import FSInputFile

from budget import timeutil
from budget.access import user_settings
from budget.bot import drafts, fmt, keyboards, views
from budget.bot.fmt import split_text
from budget.bot.session import Attempts
from budget.export import monthly
from budget.services import common, debts, encrypted_backup, operations, plan, repeat, schedule, settings

log = logging.getLogger("budget.bot")
# при постоянном сбое отправки не пересобираем файл каждые 30 секунд: три попытки в час на (бюджет, вид, день)
TRIES = Attempts(limit=3, window=3600)
REPORT_SENT_KEY = "bot_report_sent"      # месяц, за который отчёт уже отправлен
BACKUP_SENT_KEY = "bot_backup_sent"      # неделя ISO последней отправленной копии
SENT_KEY = "bot_reminders_sent"          # дата последней отправки утренних напоминаний
SNOOZE_KEY = "bot_snoozed"               # [{code, id, on, text}] — «отложить на завтра»
REPEAT_SENT_KEY = "bot_repeat_sent"
REPEAT_OFFER_KEY = "bot_repeat_offer"    # {day, items, done}
CHECK_SECONDS = 30
CODE = {"promise": "pr", "income_start": "in", "income_end": "in"}   # у этих событий есть кнопки
OPEN = {"pr": ("promises", "open"), "in": ("expected_incomes", "expected")}


# ------------------------------------------------------------------ хранение в настройках бюджета
def _get(conn: sqlite3.Connection, key: str, default=None):
    value = common.scalar(conn, "SELECT value FROM settings WHERE key=?", (key,))
    return json.loads(value) if value else default


def time_reached(value: str, now: datetime) -> bool:
    try:
        hour, minute = (int(x) for x in str(value).split(":"))
    except ValueError:
        return False
    return (now.hour, now.minute) >= (hour, minute)


def _still_open(conn: sqlite3.Connection, code: str, ident: int) -> bool:
    table, status = OPEN[code]
    return common.scalar(conn, f"SELECT status FROM {table} WHERE id=?", (ident,)) == status  # noqa: S608


# ------------------------------------------------------------------ утренние напоминания
def prepare(db, kinds: tuple[str, ...]) -> dict | None:
    """В контексте бюджета. → {day, items[{text, code, id}]} или None, если сегодня уже слали."""
    day = timeutil.today().isoformat()
    with db.read() as conn:
        if _get(conn, SENT_KEY) == day:
            return None
        found = schedule.events(conn, kinds=kinds)["items"] if kinds else []
        items = [{"text": x["text"], "code": CODE.get(x["kind"]), "id": x["ref"]["id"]} for x in found]
        shown = {(i["code"], i["id"]) for i in items if i["code"]}
        for entry in _get(conn, SNOOZE_KEY, []):
            key = (entry["code"], entry["id"])
            if entry["on"] <= day and key not in shown and _still_open(conn, *key):
                items.append({"text": f"Напоминаю: {entry['text']}", "code": entry["code"], "id": entry["id"]})
    return {"day": day, "items": items}


def finish(db, day: str) -> None:
    """Отметить отправку и убрать отложенное, срок которого пришёл."""
    with db.write() as conn:
        left = [e for e in _get(conn, SNOOZE_KEY, []) if e["on"] > day]
        settings.put(conn, SNOOZE_KEY, left)
        settings.put(conn, SENT_KEY, day)


def snooze(conn: sqlite3.Connection, code: str, ident: int, text: str, until: str) -> None:
    entries = [e for e in _get(conn, SNOOZE_KEY, []) if (e["code"], e["id"]) != (code, ident)]
    entries.append({"code": code, "id": ident, "on": until, "text": text[:500]})
    settings.put(conn, SNOOZE_KEY, entries)


def receive_income(conn: sqlite3.Connection, ident: int) -> str:
    """«Пришло»: на счёт ожидания; нет его — на счёт в валюте дохода (доллары чаще всего на долларовый), иначе на
    счёт по умолчанию, и тогда сумма записывается в сомах по курсу. Сумма — ожидаемая, как в приложении."""
    e = common.get_or_404(conn, "expected_incomes", ident, "expected_income")
    data = {"client_id": f"bot:rem:in:{ident}", "account_id": e["account_id"]}
    if not e["account_id"]:
        data["account_id"] = common.scalar(
            conn, "SELECT id FROM accounts WHERE is_archived=0 AND currency=? ORDER BY sort, id LIMIT 1",
            (e["currency"],))
        if not data["account_id"]:
            data["account_id"] = settings.get(conn, "default_account_id")
            data["amount"] = plan.income_out(conn, e)["amount_kgs"]
    plan.receive_income(conn, ident, data, drafts.ACTOR)
    account = common.scalar(conn, "SELECT name FROM accounts WHERE id=?", (data["account_id"] or e["account_id"],))
    return f"Отмечено: пришло «{e['title']}»" + (f" на счёт «{account}»." if account else ".")


def promise_draft(conn: sqlite3.Connection, chat_id: int, ident: int) -> list[int]:
    """«Вернул»: черновик «<имя> вернул <сумма>», дальше обычная карточка с выбором счёта."""
    p = common.get_or_404(conn, "promises", ident, "promise")
    out = debts.promise_out(conn, p)
    if p["status"] != "open" or out["expected_amount"] < debts.DUST:
        raise drafts.DraftError("По этому обещанию уже ничего не ждём.")
    size = f"{out['expected_amount'] / 100:.2f}".rstrip("0").rstrip(".")
    ids, _ = drafts.create_from_text(conn, chat_id, f"{out['person_name']} вернул {size}")
    if not ids:
        raise drafts.DraftError("Не получилось оформить возврат — запиши его в приложении.")
    return ids


async def deliver(bot, chat_id: int, public_id: str, found: dict, prefix: str) -> None:
    info = [i["text"] for i in found["items"] if not i["code"]]
    if info:
        for chunk in split_text(prefix + "Напоминания:\n" + "\n".join(f"• {t}" for t in info)):
            await bot.send_message(chat_id, chunk)
    for item in found["items"]:
        if item["code"]:
            await bot.send_message(chat_id, prefix + item["text"],
                                   reply_markup=keyboards.reminder(public_id, item["code"], item["id"]))


async def remind(bot, hub, user, settings_: dict, ctx, many: bool) -> int:
    kinds = user_settings.kinds(settings_)
    if not kinds:
        return 0                     # все виды выключены: ничего не шлём и день не закрываем — передумает, получит
    found = await asyncio.to_thread(hub.run_in, ctx, prepare, ctx.db, kinds)
    if found is None or not TRIES.allow((ctx.public_id, "morning", found["day"])):
        return 0
    if found["items"]:
        await deliver(bot, user.tg_user_id, ctx.public_id, found, f"[{ctx.name}] " if many else "")
    await asyncio.to_thread(hub.run_in, ctx, finish, ctx.db, found["day"])
    return len(found["items"])


# ------------------------------------------------------------------ «как вчера»
def offer(db, now: datetime) -> dict | None:
    """В контексте бюджета. → предложение (и оно запоминается) или None."""
    day = now.date().isoformat()
    with db.read() as conn:
        if _get(conn, REPEAT_SENT_KEY) == day:
            return None
        found = repeat.suggestions(conn, now)
    with db.write() as conn:
        settings.put(conn, REPEAT_SENT_KEY, day)
        if found:
            settings.put(conn, REPEAT_OFFER_KEY, {"day": day, "items": [s["operation"] | {
                "currency": s["currency"], "label": s["merchant"] or s["category_name"]} for s in found],
                "done": []})
    return {"day": day, "items": found} if found else None


def repeat_view(conn: sqlite3.Connection, public_id: str) -> tuple[str, object]:
    data = _get(conn, REPEAT_OFFER_KEY)
    if not data:
        return "Подсказки на сегодня нет.", None
    left = [(n, x) for n, x in enumerate(data["items"]) if n not in data["done"]]
    text = "Привычные траты в это время. Нажми — запишу сегодняшним числом."
    if not left:
        return "Все привычные траты записаны.", None
    return text, keyboards.repeat(public_id, [(n, f"{x['label']} · {fmt.amount(-x['amount'], x['currency'])}")
                                              for n, x in left])


def repeat_apply(conn: sqlite3.Connection, public_id: str, index: int) -> tuple[str, object, str]:
    data = _get(conn, REPEAT_OFFER_KEY)
    if not data or data["day"] != timeutil.today().isoformat() or not 0 <= index < len(data["items"]):
        raise drafts.DraftError("Эта подсказка устарела.")
    item = data["items"][index]
    result, _ = operations.create(conn, {
        "client_id": f"bot:rep:{data['day']}:{index}:{public_id}", "ts": None, "account_id": item["account_id"],
        "amount": item["amount"], "currency": item["currency"], "type": "expense",
        "category_id": item["category_id"], "person_id": None, "merchant": item["merchant"], "comment": None,
        "one_off": False, "fee": None, "fee_to_debt": None, "counter_account_id": None, "counter_amount": None,
        "source": "bot"}, drafts.ACTOR)
    if index not in data["done"]:
        data["done"].append(index)
        settings.put(conn, REPEAT_OFFER_KEY, data)
    text, markup = repeat_view(conn, public_id)
    return f"{views.recorded(conn, result)}\n\n{text}", markup, "Записал"


async def suggest(bot, hub, user, ctx, now: datetime) -> int:
    found = await asyncio.to_thread(hub.run_in, ctx, offer, ctx.db, now)
    if not found:
        return 0
    text, markup = await asyncio.to_thread(hub.run_in, ctx, _view_in_read, ctx, ctx.public_id)
    await bot.send_message(user.tg_user_id, text, reply_markup=markup)
    return len(found["items"])


def _view_in_read(ctx, public_id: str):
    with ctx.db.read() as conn:
        return repeat_view(conn, public_id)


# ------------------------------------------------------------------ файлы: отчёт 1-го числа и копия раз в неделю
def _marked(db, key: str, value: str) -> bool:
    with db.read() as conn:
        return _get(conn, key) == value


def _mark(db, key: str, value: str) -> None:
    with db.write() as conn:
        settings.put(conn, key, value)


async def send_file(bot, chat_id: int, path, caption: str) -> None:
    """Файл с отчётом или копией уходит только в личный чат владельца и удаляется всегда, и после сбоя тоже."""
    try:
        await bot.send_document(chat_id, FSInputFile(path), caption=caption)
    finally:
        path.unlink(missing_ok=True)


async def month_report(bot, hub, user, ctx, now: datetime, many: bool) -> int:
    """1-го числа — Excel за прошлый месяц без строк из банка. Подпись без сумм."""
    if now.day != 1:
        return 0
    month = monthly.previous_month(now.date())
    if await asyncio.to_thread(hub.run_in, ctx, _marked, ctx.db, REPORT_SENT_KEY, month):
        return 0
    if not TRIES.allow((ctx.public_id, "report", month)):      # только когда правда собираемся слать
        return 0
    path = await asyncio.to_thread(hub.run_in, ctx, monthly.month_report, ctx)
    await send_file(bot, user.tg_user_id, path, f"{f'[{ctx.name}] ' if many else ''}Отчёт за {fmt.month_title(month)}.")
    await asyncio.to_thread(hub.run_in, ctx, _mark, ctx.db, REPORT_SENT_KEY, month)
    return 1


async def weekly_backup(bot, hub, user, ctx, now: datetime, many: bool) -> int:
    """По воскресеньям — зашифрованная копия, если владелец задал пароль. Пароля и сумм в подписи нет."""
    week = f"{now.isocalendar().year}-W{now.isocalendar().week:02d}"
    if now.isoweekday() != 7:
        return 0
    if await asyncio.to_thread(hub.run_in, ctx, _marked, ctx.db, BACKUP_SENT_KEY, week):
        return 0
    if not TRIES.allow((ctx.public_id, "backup", week)):
        return 0
    path = await asyncio.to_thread(hub.run_in, ctx, encrypted_backup.make, ctx)
    if path is None:
        return 0                     # пароль не задан: функция выключена, ничего не шлём
    caption = f"{f'[{ctx.name}] ' if many else ''}Копия бюджета, зашифрована. Расшифровать: python -m budget decrypt-backup <файл>"
    await send_file(bot, user.tg_user_id, path, caption)
    await asyncio.to_thread(hub.run_in, ctx, _mark, ctx.db, BACKUP_SENT_KEY, week)
    return 1


# ------------------------------------------------------------------ цикл
async def tick(bot, hub, now: datetime | None = None) -> int:
    """Один проход по пользователям и их бюджетам. → сколько сообщений/файлов/подсказок ушло."""
    now = now or timeutil.now()
    sent = 0
    for user, settings_, contexts in await asyncio.to_thread(hub.reminder_targets):
        if not settings_["enabled"] or not time_reached(settings_["time"], now):
            continue
        for ctx in contexts:
            many = len(contexts) > 1
            try:
                sent += await remind(bot, hub, user, settings_, ctx, many)
                if settings_["repeat_hint"]:
                    sent += await suggest(bot, hub, user, ctx, now)
                if settings_["month_report"]:
                    sent += await month_report(bot, hub, user, ctx, now, many)
                if settings_["weekly_backup"]:
                    sent += await weekly_backup(bot, hub, user, ctx, now, many)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 — в тексте ошибки бывают суммы и имена
                log.error("напоминания бюджета %s: %s", ctx.public_id, type(exc).__name__)
    return sent


async def loop(bot, hub, pause: float = CHECK_SECONDS) -> None:
    while True:
        try:
            await tick(bot, hub)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            log.error("напоминания: %s", type(exc).__name__)
        await asyncio.sleep(pause)
