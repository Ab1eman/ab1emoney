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

