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
from datetime import date, datetime, timedelta

from aiogram.types import FSInputFile

from budget import timeutil
from budget.access import user_settings
from budget.bot import drafts, fmt, keyboards, views
from budget.bot.fmt import split_text
from budget.bot.session import Attempts
from budget.export import monthly
from budget.services import common, debts, encrypted_backup, operations, pay, plan, repeat, schedule, settings

log = logging.getLogger("budget.bot")
# при постоянном сбое отправки не пересобираем файл каждые 30 секунд: три попытки в час на (бюджет, вид, день)
TRIES = Attempts(limit=3, window=3600)
REPORT_SENT_KEY = "bot_report_sent"      # месяц, за который отчёт уже отправлен
BACKUP_SENT_KEY = "bot_backup_sent"      # неделя ISO последней отправленной копии
SENT_KEY = "bot_reminders_sent"          # дата последней отправки утренних напоминаний
SNOOZE_KEY = "bot_snoozed"               # [{code, id, on, text}] — «отложить на завтра»
PROGRESS_KEY = "bot_reminders_progress"  # {day, sent:[ключи]} — что из утренней рассылки уже ушло (T5-7)
PROMISE_KEY = "bot_promise_reminded"     # {id обещания: {due, last, n}} — как часто напоминать о просроченном (T5-8)
BACKUP_NOTE_KEY = "bot_backup_note"      # неделя, на которой написали «копия не ушла: нет пароля»
# просроченное обещание: 1-е напоминание в срок, дальше через 1, 2, 4, 7, 7, 7 дней и хватит (семь штук, ~месяц)
PROMISE_GAPS = (1, 2, 4, 7, 7, 7)
REPORT_CATCHUP_DAYS = 7                  # отчёт за прошлый месяц догоняем до 7-го числа
BACKUP_CATCHUP_DAYS = 3                  # копию за воскресенье догоняем до среды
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
def recorded_income(conn: sqlite3.Connection, ident: int) -> dict | None:
    """T5-R1: доход под это ожидание уже записан руками (живая операция), но «пришло» не отмечено."""
    e = common.row(conn, "SELECT * FROM expected_incomes WHERE id=? AND status='expected'", (ident,))
    return plan.recorded_income_for(conn, e) if e else None


def promise_due(record: dict | None, due: str, day: str) -> bool:
    """T5-8: пора ли снова напомнить об обещании. Первый раз — в срок; дальше всё реже и не бесконечно."""
    if not record or record.get("due") != due:
        return True                                    # новое обещание или срок передвинули
    n = record["n"]
    if n > len(PROMISE_GAPS):
        return False                                   # семь напоминаний ушло — дальше долг виден в /debts
    return (date.fromisoformat(day) - date.fromisoformat(record["last"])).days >= PROMISE_GAPS[n - 1]


def prepare(db, kinds: tuple[str, ...]) -> dict | None:
    """В контексте бюджета. → {day, items[{text, code, id, kind, key, date}]} или None, если сегодня уже слали.

    Уже отправленное сегодня (PROGRESS_KEY) не возвращается: сбой посреди рассылки не шлёт повторов (T5-7).
    Отложенное на завтра («Отложить») сегодня не приходит, даже если событие ещё действует (T5-8).
    """
    day = timeutil.today().isoformat()
    with db.read() as conn:
        if _get(conn, SENT_KEY) == day:
            return None
        found = schedule.events(conn, kinds=kinds)["items"] if kinds else []
        snoozed = _get(conn, SNOOZE_KEY, [])
        later = {(e["code"], e["id"]) for e in snoozed if e["on"] > day}
        reminded = _get(conn, PROMISE_KEY, {})
        items = []
        for x in found:
            code, ident = CODE.get(x["kind"]), x["ref"]["id"]
            if code and (code, ident) in later:
                continue
            if code == "in" and recorded_income(conn, ident):
                continue                               # деньги уже записаны — «Пришло» создало бы дубль (T5-R1)
            if x["kind"] == "promise" and not promise_due(reminded.get(str(ident)), x["date"], day):
                continue
            items.append({"text": x["text"], "code": code, "id": ident, "kind": x["kind"], "date": x["date"],
                          "key": f"{x['kind']}:{ident}:{x['date']}"})
        shown = {(i["code"], i["id"]) for i in items if i["code"]}
        for entry in snoozed:
            key = (entry["code"], entry["id"])
            if (entry["on"] <= day and key not in shown and _still_open(conn, *key)
                    and not (entry["code"] == "in" and recorded_income(conn, entry["id"]))):
                items.append({"text": f"Напоминаю: {entry['text']}", "code": entry["code"], "id": entry["id"],
                              "kind": "snooze", "date": None, "key": f"snooze:{entry['code']}:{entry['id']}:{day}"})
        progress = _get(conn, PROGRESS_KEY, {})
        done = set(progress.get("sent", [])) if progress.get("day") == day else set()
    return {"day": day, "items": [i for i in items if i["key"] not in done]}


def mark_sent(db, day: str, items: list[dict]) -> None:
    """Ушло — записать сразу, не дожидаясь конца рассылки (T5-7); у обещаний — ещё и счётчик напоминаний (T5-8)."""
    with db.write() as conn:
        progress = _get(conn, PROGRESS_KEY, {})
        if progress.get("day") != day:
            progress = {"day": day, "sent": []}
        reminded = _get(conn, PROMISE_KEY, {})
        for item in items:
            if item["key"] not in progress["sent"]:
                progress["sent"].append(item["key"])
            if item["code"] == "pr" and item["kind"] in ("promise", "snooze"):
                old = reminded.get(str(item["id"]))
                due = item["date"] or (old or {}).get("due") or "?"
                n = old["n"] + 1 if old and old.get("due") == due else 1
                reminded[str(item["id"])] = {"due": due, "last": day, "n": n}
        settings.put(conn, PROGRESS_KEY, progress)
        settings.put(conn, PROMISE_KEY, reminded)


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


def free_client_id(conn: sqlite3.Connection, base: str) -> str:
    """T5-1: client_id для новой записи бота. Живая запись с таким id — это повторное нажатие, ядро вернёт её же
    (без дубля). Удалённая (в вебе стёрли созданное ботом) — не воскрешаем: берём следующий свободный id."""
    ident, n = base, 1
    while True:
        row = common.row(conn, "SELECT deleted_at FROM operations WHERE client_id=?", (ident,))
        if row is None or row["deleted_at"] is None:
            return ident
        n += 1
        ident = f"{base}:r{n}"


def receive_income(conn: sqlite3.Connection, ident: int) -> str:
    """«Пришло»: на счёт ожидания; нет его — на счёт в валюте дохода (доллары чаще всего на долларовый), иначе на
    счёт по умолчанию, и тогда сумма записывается в сомах по курсу. Сумма — ожидаемая, как в приложении.

    Доход становится полученным только вместе с живой операцией: удалённая операция его не закрывает (T5-1)."""
    e = common.get_or_404(conn, "expected_incomes", ident, "expected_income")
    recorded = recorded_income(conn, ident)
    if recorded:                                  # T5-R1: не создаём вторую операцию — отмечаем ту, что есть
        plan.receive_income(conn, ident, {"operation_id": recorded["id"]}, drafts.ACTOR)
        return f"Уже записан {timeutil.ru_date(recorded['day'])} — отметил полученным."
    data = {"client_id": free_client_id(conn, f"bot:rem:in:{ident}"), "account_id": e["account_id"]}
    if not e["account_id"]:
        data["account_id"] = common.scalar(
            conn, "SELECT id FROM accounts WHERE is_archived=0 AND currency=? ORDER BY sort, id LIMIT 1",
            (e["currency"],))
        if not data["account_id"]:
            data["account_id"] = settings.get(conn, "default_account_id")
            data["amount"] = plan.income_out(conn, e)["amount_kgs"]
    plan.receive_income(conn, ident, data, drafts.ACTOR)
    linked = common.scalar(conn, "SELECT operation_id FROM expected_incomes WHERE id=?", (ident,))
    alive = linked and common.scalar(conn, "SELECT 1 FROM operations WHERE id=? AND deleted_at IS NULL", (linked,))
    if not alive:                                 # защита и в боте, не только в ядре: без денег «пришло» не отмечаем
        raise drafts.DraftError("Не получилось записать поступление — запиши его в приложении.")
    account = common.scalar(conn, "SELECT name FROM accounts WHERE id=?", (data["account_id"] or e["account_id"],))
    return f"Отмечено: пришло «{e['title']}»" + (f" на счёт «{account}»." if account else ".")


def promise_draft(conn: sqlite3.Connection, chat_id: int, ident: int) -> list[int]:
    """«Вернул»: черновик «<имя> вернул <сумма>», дальше обычная карточка с выбором счёта."""
    p = common.get_or_404(conn, "promises", ident, "promise")
    out = debts.promise_out(conn, p)
    if p["status"] != "open" or out["expected_amount"] < debts.DUST:
        raise drafts.DraftError("По этому обещанию уже ничего не ждём.")
    size = f"{out['expected_amount'] / 100:.2f}".rstrip("0").rstrip(".")
    text = f"{out['person_name']} вернул {size}"
    if common.scalar(conn, "SELECT 1 FROM bot_drafts WHERE chat_id=? AND text=? AND status='pending' "
                           "AND created_at>?", (chat_id, text, timeutil.to_ts(timeutil.now() - drafts.TTL))):
        # T5-19: карточка этого возврата уже лежит в чате — новую не плодим (быстрые повторные нажатия)
        raise drafts.DraftError("Карточка возврата уже ниже — нажми «Сохранить» там.")
    ids, _ = drafts.create_from_text(conn, chat_id, text)
    if not ids:
        raise drafts.DraftError("Не получилось оформить возврат — запиши его в приложении.")
    return ids


async def deliver(bot, chat_id: int, public_id: str, found: dict, prefix: str, mark=None) -> int:
    """Сообщения по одному. После каждого успешного — mark(items): сбой посреди рассылки не заставит слать
    ушедшее ещё раз (T5-7). → сколько напоминаний ушло."""
    sent = 0
    info = [i for i in found["items"] if not i["code"]]
    if info:
        for chunk in split_text(prefix + "Напоминания:\n" + "\n".join(f"• {i['text']}" for i in info)):
            await bot.send_message(chat_id, chunk)
        if mark:
            await mark(info)
        sent += len(info)
    for item in found["items"]:
        if item["code"]:
            await bot.send_message(chat_id, prefix + item["text"],
                                   reply_markup=keyboards.reminder(public_id, item["code"], item["id"]))
            if mark:
                await mark([item])
            sent += 1
    return sent


async def remind(bot, hub, user, settings_: dict, ctx, many: bool) -> int:
    kinds = user_settings.kinds(settings_)
    if not kinds:
        return 0                     # все виды выключены: ничего не шлём и день не закрываем — передумает, получит
    found = await asyncio.to_thread(hub.run_in, ctx, prepare, ctx.db, kinds)
    if found is None or not TRIES.allow((ctx.public_id, "morning", found["day"])):
        return 0
    sent = 0
    if found["items"]:
        async def mark(items):
            await asyncio.to_thread(hub.run_in, ctx, mark_sent, ctx.db, found["day"], items)

        sent = await deliver(bot, user.tg_user_id, ctx.public_id, found, f"[{ctx.name}] " if many else "", mark)
    await asyncio.to_thread(hub.run_in, ctx, finish, ctx.db, found["day"])
    return sent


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
    client_id = f"bot:rep:{data['day']}:{index}:{public_id}"
    live = common.scalar(conn, "SELECT 1 FROM operations WHERE client_id=? AND deleted_at IS NULL", (client_id,))
    if index in data["done"] and not live:
        # T5-23: эту подсказку уже записали, а запись потом удалили — «Записал» без записи говорить нельзя
        raise drafts.DraftError("Эту трату уже записывали, а потом удалили. Нужна — напиши её текстом.")
    result, _ = operations.create(conn, {
        "client_id": client_id, "ts": None, "account_id": item["account_id"],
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


def _has_operations(db, month: str | None) -> bool:
    """Есть ли в бюджете живые операции (за месяц, если задан) — пустым бюджетам файлы не шлём."""
    with db.read() as conn:
        if month is None:
            return bool(common.scalar(conn, "SELECT 1 FROM operations WHERE deleted_at IS NULL LIMIT 1"))
        return bool(common.scalar(conn, "SELECT 1 FROM operations WHERE deleted_at IS NULL AND month=? LIMIT 1",
                                  (month,)))


async def send_file(bot, chat_id: int, path, caption: str) -> None:
    """Файл с отчётом или копией уходит только в личный чат владельца и удаляется всегда, и после сбоя тоже."""
    try:
        await bot.send_document(chat_id, FSInputFile(path), caption=caption)
    finally:
        path.unlink(missing_ok=True)


async def month_report(bot, hub, user, ctx, now: datetime, many: bool) -> int:
    """1-го числа — Excel за прошлый месяц без строк из банка. Подпись без сумм.

    Не было бота 1-го — догоняем при первом запуске до 7-го числа (T5-25). Бюджету без операций за тот месяц
    отчёт не шлём (новый пользователь, T5-18)."""
    if now.day > REPORT_CATCHUP_DAYS:
        return 0
    month = monthly.previous_month(now.date())
    if await asyncio.to_thread(hub.run_in, ctx, _marked, ctx.db, REPORT_SENT_KEY, month):
        return 0
    if not await asyncio.to_thread(hub.run_in, ctx, _has_operations, ctx.db, month):
        return 0
    if not TRIES.allow((ctx.public_id, "report", month)):      # только когда правда собираемся слать
        return 0
    path = await asyncio.to_thread(hub.run_in, ctx, monthly.month_report, ctx)
    await send_file(bot, user.tg_user_id, path, f"{f'[{ctx.name}] ' if many else ''}Отчёт за {fmt.month_name(month)}.")
    await asyncio.to_thread(hub.run_in, ctx, _mark, ctx.db, REPORT_SENT_KEY, month)
    return 1


async def weekly_backup(bot, hub, user, ctx, now: datetime, many: bool) -> int:
    """По воскресеньям — зашифрованная копия, если владелец задал пароль. Пароля и сумм в подписи нет.

    Не было бота в воскресенье — догоняем до среды (T5-25). Нет пароля — в воскресенье одно сообщение
    «копия не ушла: задай пароль в Настройках», больше не пристаём."""
    since = now.isoweekday() % 7                      # дней после воскресенья (в воскресенье 0)
    if since > BACKUP_CATCHUP_DAYS:
        return 0
    sunday = (now - timedelta(days=since)).isocalendar()
    week = f"{sunday.year}-W{sunday.week:02d}"
    if await asyncio.to_thread(hub.run_in, ctx, _marked, ctx.db, BACKUP_SENT_KEY, week):
        return 0
    if not await asyncio.to_thread(hub.run_in, ctx, _has_operations, ctx.db, None):
        return 0                     # пустой бюджет копировать нечего
    if not TRIES.allow((ctx.public_id, "backup", week)):
        return 0
    path = await asyncio.to_thread(hub.run_in, ctx, encrypted_backup.make, ctx)
    if path is None:                 # пароль не задан: функция выключена
        if since == 0 and not await asyncio.to_thread(hub.run_in, ctx, _marked, ctx.db, BACKUP_NOTE_KEY, week):
            await bot.send_message(user.tg_user_id, f"{f'[{ctx.name}] ' if many else ''}Копия на эту неделю не ушла: "
                                                    "не задан пароль. Задай его в Настройках — копия придёт сама.")
            await asyncio.to_thread(hub.run_in, ctx, _mark, ctx.db, BACKUP_NOTE_KEY, week)
            return 1
        return 0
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


def _pending_notices(hub) -> list[dict]:
    with hub.core.read() as conn:
        return user_settings.pending_tg_notices(conn)


def _notice_sent(hub, user_id: int, at: str) -> None:
    with hub.core.write() as conn:
        user_settings.tg_notice_sent(conn, user_id, at)


async def tg_notices(bot, hub) -> int:
    """T3-8: ядро копит сообщения о смене входа («к аккаунту добавлен/заменён вход»). Шлём их на тот Telegram,
    что был у человека (он мог уже перестать быть пользователем — всё равно шлём) и отмечаем отправленными.
    Не доставилось (бот заблокирован) — не больше трёх попыток в час, текст в журнал не пишем."""
    sent = 0
    for item in await asyncio.to_thread(_pending_notices, hub):
        if not item.get("tg_user_id") or not TRIES.allow((item["user_id"], "notice", item["at"])):
            continue
        try:
            await bot.send_message(item["tg_user_id"], item["text"])
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            log.warning("уведомление о входе не доставлено: %s", type(exc).__name__)
            continue
        await asyncio.to_thread(_notice_sent, hub, item["user_id"], item["at"])
        sent += 1
    return sent


# ------------------------------------------------------------------ «Я перевёл» со страницы должника (§4.28)
def _claims(db) -> list[dict]:
    with db.read() as conn:
        return pay.waiting(conn)


def _claim_notified(db, ident: int) -> None:
    with db.write() as conn:
        pay.mark_notified(conn, ident)


async def pay_claims(bot, hub) -> int:
    """Спросить владельца, пришли ли деньги. Сразу, а не в час напоминаний, и даже если они выключены:
    без ответа долг у человека так и висит."""
    sent = 0
    for user, _, contexts in await asyncio.to_thread(hub.reminder_targets):
        for ctx in contexts:
            try:
                for claim in await asyncio.to_thread(hub.run_in, ctx, _claims, ctx.db):
                    if not TRIES.allow((ctx.public_id, "claim", claim["id"])):
                        continue
                    prefix = f"[{ctx.name}] " if len(contexts) > 1 else ""
                    await bot.send_message(
                        user.tg_user_id, f"{prefix}{claim['display_name']}: на странице долга отмечен перевод "
                                         f"{fmt.som(claim['amount'])} ({timeutil.ru_date(claim['created_at'][:10])}, "
                                         f"{claim['created_at'][11:16]}).\nДеньги пришли? Без твоего «Да» долг не "
                                         "изменится.",
                        reply_markup=keyboards.pay_claim(ctx.public_id, claim["id"]))
                    await asyncio.to_thread(hub.run_in, ctx, _claim_notified, ctx.db, claim["id"])
                    sent += 1
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 — в тексте ошибки бывают суммы и имена
                log.error("вопрос о переводе, бюджет %s: %s", ctx.public_id, type(exc).__name__)
    return sent


async def loop(bot, hub, pause: float = CHECK_SECONDS) -> None:
    while True:
        try:
            await tg_notices(bot, hub)
            await pay_claims(bot, hub)
            await tick(bot, hub)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            log.error("напоминания: %s", type(exc).__name__)
        await asyncio.sleep(pause)
