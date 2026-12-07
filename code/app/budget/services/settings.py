"""Настройки приложения (таблица settings, ключ → JSON, contract.md §4.14)."""
from __future__ import annotations

import json
import sqlite3

from budget import timeutil
from budget.services import common

DEFAULTS: dict = {
    "default_account_id": None,
    "loan_fee_to_debt": True,
    "avg_window_months": 3,
    "avg_one_off_threshold": 1_500_000,
    # свою подпись в банке («Имя Ф.») владелец добавляет в настройках: она хранится в базе, не в коде
    "anonymous_counterparties": ["ElQR", "CASH IN", "КЭШИН", "Перевод по номеру карты", "QR-перевод: Simbank",
                                 "Demir Bank"],
    "fallback_rate_e4": 873_000,
    "digest": {"enabled": False, "period": "weekly", "time": "21:00", "weekday": 7},
    "hints_enabled": True,
    "backup_keep": 30,
    "overdue_days": 60,
    # S1 (2026-12-07): в «На руках» добавлять отложенное на копилках до начала месяца
    "forecast_include_savings": False,
}


def get_all(conn: sqlite3.Connection) -> dict:
    out = dict(DEFAULTS)
    for r in conn.execute("SELECT key, value FROM settings"):
        if r["key"] in DEFAULTS:
            out[r["key"]] = json.loads(r["value"])
    if out["default_account_id"] is None:
        out["default_account_id"] = common.scalar(
            conn, "SELECT id FROM accounts WHERE is_archived = 0 ORDER BY sort, id LIMIT 1")
    return out


def get(conn: sqlite3.Connection, key: str):
    return get_all(conn)[key]


def put(conn: sqlite3.Connection, key: str, value) -> None:
    conn.execute("INSERT INTO settings (key, value, updated_at) VALUES (?,?,?) "
                 "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
                 (key, json.dumps(value, ensure_ascii=False), timeutil.now_ts()))


def patch(conn: sqlite3.Connection, changes: dict, actor: str) -> dict:
    changes = {k: v for k, v in changes.items() if v is not None}
    if "default_account_id" in changes:
        common.require_ref(conn, "accounts", changes["default_account_id"], "default_account_id")
    if "backup_keep" in changes and not 1 <= changes["backup_keep"] <= 1000:
        raise common.invalid({"backup_keep": "от 1 до 1000"})
    if "avg_one_off_threshold" in changes and changes["avg_one_off_threshold"] <= 0:
        raise common.invalid({"avg_one_off_threshold": "должно быть больше нуля"})
    if "digest" in changes:
        d = changes["digest"]
        if set(d) != {"enabled", "period", "time", "weekday"} or d.get("period") not in ("daily", "weekly"):
            raise common.invalid({"digest": "нужны enabled, period (daily|weekly), time, weekday"})
    for key, value in changes.items():
        put(conn, key, value)
    return get_all(conn)
