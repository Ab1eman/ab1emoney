"""Настройки человека (core.user_settings): напоминания и уведомления бота (волна 6, п. 5; contract.md §4.24).

Они у пользователя, а не у бюджета: один человек — одно время и один набор видов, бот шлёт по всем его бюджетам,
где он владелец. Хранится только то, что меняли; остальное — DEFAULTS.
"""
from __future__ import annotations

import json
import re
import sqlite3

from budget import timeutil
from budget.errors import ApiError, ErrorCode

REMINDERS = "reminders"
DEFAULTS = {
    "enabled": True,          # все напоминания бота разом
    "time": "09:00",          # во сколько (Бишкек) слать утренние напоминания
    "promises": True,         # обещания должников: срок сегодня / просрочено
    "incomes": True,          # окна ожидаемых доходов
    "obligations": True,      # списания обязательных и подписок завтра
    "credit": True,           # кредитка ≥ 80% лимита
    "month_report": True,     # 1-го числа — Excel за прошлый месяц (B4)
    "weekly_backup": True,    # раз в неделю — зашифрованная копия (только если задан пароль, п. 7)
    "repeat_hint": False,     # утром — «как вчера» (по умолчанию выключено)
}
TIME_RE = re.compile(r"([01]\d|2[0-3]):[0-5]\d")


def reminders(conn: sqlite3.Connection, user_id: int) -> dict:
    r = conn.execute("SELECT value FROM user_settings WHERE user_id=? AND key=?", (user_id, REMINDERS)).fetchone()
    stored = json.loads(r[0]) if r else {}
    return {**DEFAULTS, **{k: v for k, v in stored.items() if k in DEFAULTS}}


def patch_reminders(conn: sqlite3.Connection, user_id: int, changes: dict, channel: str) -> dict:
    changes = {k: v for k, v in changes.items() if v is not None}
    if "time" in changes and not TIME_RE.fullmatch(str(changes["time"])):
        raise ApiError(ErrorCode.VALIDATION_ERROR, "Проверь поля.", {"fields": {"time": "время ЧЧ:ММ"}})
    value = {**reminders(conn, user_id), **changes}
    conn.execute("INSERT INTO user_settings (user_id, key, value, updated_at) VALUES (?,?,?,?) "
                 "ON CONFLICT(user_id, key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
                 (user_id, REMINDERS, json.dumps(value, ensure_ascii=False), timeutil.now_ts()))
    return value


def kinds(settings: dict) -> tuple[str, ...]:
    """Виды событий services.schedule, включённые у человека."""
    from budget.services.schedule import KINDS, SETTING_OF

    if not settings.get("enabled", True):
        return ()
    return tuple(k for k in KINDS if settings.get(SETTING_OF[k], True))



# ------------------------------------------------------------------ входы: плашки и сообщения ботом (T3-8, FA2)
# FA2 (решение владельца 2026-12-06): вход сам пользователь не заменяет — только добавляет недостающий; отвязать
# вход может только админ («Доступ»). Ключ login_since (прод v62) и прочие ключи правок T3-R4…R10 (login_linked,
# link_issuers, former_tg), если где-то остались в user_settings, никто не читает — миграция не нужна.
LOGIN_NOTICE = "login_notice"          # для /me: плашки о входах (список), пока их не закроет ДРУГОЙ вход
TG_OUTBOX = "login_notify_tg"          # для бота: сообщения на Telegram id (в т. ч. на только что отвязанный)
ADMIN_HINT = "Если это сделал не ты — сразу напиши администратору."
MAX_NOTICES = 10


def _get(conn: sqlite3.Connection, user_id: int, key: str, default=None):
    r = conn.execute("SELECT value FROM user_settings WHERE user_id=? AND key=?", (user_id, key)).fetchone()
    return json.loads(r[0]) if r else default


def _put(conn: sqlite3.Connection, user_id: int, key: str, value) -> None:
    if value is None:
        conn.execute("DELETE FROM user_settings WHERE user_id=? AND key=?", (user_id, key))
        return
    conn.execute("INSERT INTO user_settings (user_id, key, value, updated_at) VALUES (?,?,?,?) "
                 "ON CONFLICT(user_id, key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
                 (user_id, key, json.dumps(value, ensure_ascii=False), timeutil.now_ts()))


# ---- плашки
def _notices(conn: sqlite3.Connection, user_id: int) -> list[dict]:
    value = _get(conn, user_id, LOGIN_NOTICE, [])
    return [value] if isinstance(value, dict) else value          # до T3-R1 хранилась одна плашка-словарь


def add_notice(conn: sqlite3.Connection, user_id: int, *, login: str, action: str, value: str | None,
               by: str | None) -> None:
    """by — вид входа, который эту плашку закрыть НЕ может (тот, о ком она)."""
    items = _notices(conn, user_id)
    items.append({"at": timeutil.now_ts(), "login": login, "action": action, "value": value, "by": by})
    _put(conn, user_id, LOGIN_NOTICE, items[-MAX_NOTICES:])


def _queue_tg(conn: sqlite3.Connection, user_id: int, tg_user_id: int, text: str) -> None:
    outbox = _get(conn, user_id, TG_OUTBOX, [])
    at = timeutil.now().isoformat(timespec="microseconds")      # он же ключ tg_notice_sent: уникален
    while any(i["at"] == at for i in outbox):
        at += "0"
    outbox.append({"tg_user_id": tg_user_id, "at": at, "text": text})
    _put(conn, user_id, TG_OUTBOX, outbox[-20:])


def _tell_tgs(conn: sqlite3.Connection, user_id: int, ids, text: str) -> None:
    """Одно сообщение на каждый Telegram из ids (без повторов и пустых)."""
    for tg in dict.fromkeys(i for i in ids if i):
        _queue_tg(conn, user_id, tg, text)


def note_login_added(conn: sqlite3.Connection, user, kind: str, new_value) -> None:
    """После привязки недостающего входа (invites.accept): плашка в /me (закрывает только другой вход) и сообщение
    ботом всем Telegram аккаунта, бывшим ДО привязки (при добавлении почты — текущему Telegram; при добавлении
    Telegram прежнего Telegram у аккаунта не было — только плашка). user — пользователь ДО изменения.
    Значения входов в тексты — только маской."""
    from budget.access.users import mask

    when = f"{timeutil.now():%d.%m.%Y %H:%M}"
    add_notice(conn, user.id, login=kind, action="added", value=mask(kind, new_value), by=kind)
    if kind == "email":
        _tell_tgs(conn, user.id, [user.tg_user_id],
                  f"Вход в аккаунт «{user.name}» по почте: {when} привязана {mask('email', new_value)} — с неё "
                  f"теперь открываются бюджеты аккаунта. {ADMIN_HINT}")


def note_login_removed(conn: sqlite3.Connection, user, kind: str, old_value) -> None:
    """Админ отвязал вход (users.unlink): плашка оставшемуся входу и сообщение ботом каждому Telegram аккаунта,
    бывшему до отвязки (отвязанному Telegram — что он больше не входит; при отвязке почты — текущему Telegram).
    user — пользователь ДО изменения."""
    from budget.access.users import mask

    when = f"{timeutil.now():%d.%m.%Y %H:%M}"
    add_notice(conn, user.id, login=kind, action="unlinked", value=mask(kind, old_value), by=kind)
    if kind == "tg":
        text = (f"Этот Telegram больше не входит в аккаунт «{user.name}»: {when} администратор отвязал его. "
                f"Если это ошибка — напиши администратору.")
    else:
        text = (f"Вход в аккаунт «{user.name}» по почте: {when} администратор отвязал {mask('email', old_value)} — "
                f"с неё бюджеты аккаунта больше не открываются. {ADMIN_HINT}")
    _tell_tgs(conn, user.id, [user.tg_user_id], text)


def login_notice(conn: sqlite3.Connection, user_id: int) -> dict | None:
    """Для /me: последняя незакрытая плашка (added — привязан вход, unlinked — админ отвязал) + сколько их всего.
    Плашки о попытках замены (replace_*) новым кодом не пишутся, но могли остаться на проде с v62 — они не
    заслоняют привязку (T3-R5)."""
    items = _notices(conn, user_id)
    if not items:
        return None
    linked = [i for i in items if not i["action"].startswith("replace_")]
    last = (linked or items)[-1]
    return {"at": last["at"], "login": last["login"], "action": last["action"], "value": last.get("value"),
            "count": len(items)}


def can_dismiss(item: dict, session: str | None, logins: list[str]) -> bool:
    """Плашку закрывает другой вход: любой вход аккаунта, кроме того, о ком она (новый вход не снимет плашку о себе,
    notice_needs_old_login). Если другого входа у аккаунта нет — закрыть может и он сам."""
    by = item.get("by")
    return by is None or session != by or not [k for k in logins if k != by]


def dismiss_login_notice(conn: sqlite3.Connection, user_id: int, session: str | None, logins: list[str]) -> tuple[int, int]:
    """→ (закрыто, осталось). Остаются плашки, которые этому входу закрывать нельзя."""
    items = _notices(conn, user_id)
    left = [i for i in items if not can_dismiss(i, session, logins)]
    _put(conn, user_id, LOGIN_NOTICE, left or None)
    return len(items) - len(left), len(left)


def pending_tg_notices(conn: sqlite3.Connection) -> list[dict]:
    """Для бота: [{user_id, tg_user_id, at, text}] — отправить и отметить tg_notice_sent(user_id, at)."""
    out = []
    for r in conn.execute("SELECT user_id, value FROM user_settings WHERE key=? ORDER BY user_id", (TG_OUTBOX,)):
        out += [{"user_id": r["user_id"], **item} for item in json.loads(r["value"])]
    return out


def tg_notice_sent(conn: sqlite3.Connection, user_id: int, at: str) -> None:
    left = [i for i in _get(conn, user_id, TG_OUTBOX, []) if i["at"] != at]
    _put(conn, user_id, TG_OUTBOX, left or None)
