"""«Как вчера» — подсказки повторить привычную трату (волна 6, п. 4; contract.md §4.23). Только чтение.

Привычка — одинаковые место (или категория, если места нет) и счёт, которые встречались в похожее время:
тот же тип дня (будни / выходные) и ± WINDOW_HOURS от часа «сейчас», не меньше MIN_REPEATS раз за DAYS дней.
Уже сделанное сегодня не предлагается. Сумма — медиана (обычно она одна и та же: кофе, автобус, обед).
Для экрана «Ввод» и для бота (B4: `repeat.suggestions(conn, now)` в контексте бюджета).
"""
from __future__ import annotations

import sqlite3
from collections import defaultdict
from datetime import datetime, timedelta
from statistics import median

from budget import timeutil

DAYS = 30
MIN_REPEATS = 3
WINDOW_HOURS = 2
LIMIT = 5


def _key(r) -> tuple:
    merchant = (r["merchant"] or "").strip().lower().replace("ё", "е")
    return (f"m:{merchant}" if merchant else f"c:{r['category_id']}", r["account_id"])


def _weekend(dt: datetime) -> bool:
    return dt.isoweekday() >= 6


def _near(dt: datetime, at: datetime) -> bool:
    diff = abs((dt.hour * 60 + dt.minute) - (at.hour * 60 + at.minute))
    return min(diff, 24 * 60 - diff) <= WINDOW_HOURS * 60


def suggestions(conn: sqlite3.Connection, at: datetime | None = None, limit: int = LIMIT) -> list[dict]:
    at = at or timeutil.now()
    since = timeutil.to_ts(at - timedelta(days=DAYS))
    rows = conn.execute(
        "SELECT o.ts, o.amount, o.currency, o.account_id, o.category_id, o.merchant, o.day, c.name AS category_name, "
        "a.name AS account_name FROM v_ops o JOIN categories c ON c.id=o.category_id "
        "JOIN accounts a ON a.id=o.account_id WHERE o.type='expense' AND o.amount<0 AND o.is_fee=0 "
        "AND o.status='ok' AND a.is_archived=0 AND o.ts>=? AND o.ts<? ORDER BY o.ts",
        (since, timeutil.to_ts(at))).fetchall()
    today = at.date().isoformat()
    groups: dict[tuple, list] = defaultdict(list)
    done_today: set[tuple] = set()
    for r in rows:
        key = _key(r)
        if r["day"] == today:
            done_today.add(key)
            continue
        dt = datetime.fromisoformat(r["ts"])
        if _weekend(dt) == _weekend(at) and _near(dt, at):
            groups[key].append(r)
    out = []
    for key, items in groups.items():
        days = {r["day"] for r in items}
        if len(days) < MIN_REPEATS or key in done_today:
            continue
        last = items[-1]
        amount = -int(median(r["amount"] for r in items))
        minutes = int(median(datetime.fromisoformat(r["ts"]).hour * 60 + datetime.fromisoformat(r["ts"]).minute
                             for r in items))
        out.append({"key": f"{key[0]}|a:{key[1]}", "merchant": last["merchant"], "category_id": last["category_id"],
                    "category_name": last["category_name"], "account_id": last["account_id"],
                    "account_name": last["account_name"], "amount": amount, "currency": last["currency"],
                    "times": len(days), "last_ts": last["ts"], "usual_time": f"{minutes // 60:02d}:{minutes % 60:02d}",
                    "operation": {"type": "expense", "amount": -amount, "account_id": last["account_id"],
                                  "category_id": last["category_id"], "merchant": last["merchant"]}})
    out.sort(key=lambda s: (-s["times"], s["usual_time"]))
    return out[:limit]
