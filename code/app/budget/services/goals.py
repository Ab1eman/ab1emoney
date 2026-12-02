"""Цели накоплений (волна 6, п. 1; contract.md §4.20). Работают внутри файла бюджета, как всё остальное.

Прогресс: source='savings' — «Отложил» с start_date (минус суммы списаний типа saving), source='balance' —
остаток выбранного счёта в сомах. «Сколько нужно»: до срока — в день и в месяц (месяцы с текущим по месяц срока).
"""
from __future__ import annotations

import sqlite3
from datetime import date

from budget import timeutil
from budget.services import common

STATUSES = ("active", "done", "dropped")


def _ceil_div(a: int, b: int) -> int:
    return -(-a // b)


def progress(conn: sqlite3.Connection, g: dict) -> int:
    if g["source"] == "balance":
        from budget.services import accounts

        acc = common.row(conn, "SELECT * FROM accounts WHERE id=?", (g["account_id"],))
        return max(accounts.account_out(conn, acc)["balance_kgs"], 0) if acc else 0
    return -common.scalar(conn, "SELECT COALESCE(SUM(amount_kgs),0) FROM v_ops WHERE type='saving' AND amount<0 "
                                "AND substr(ts, 1, 10) >= ?", (g["start_date"],))


def _months_left(today: date, due: date) -> int:
    return max((due.year - today.year) * 12 + due.month - today.month + 1, 1)


def goal_out(conn: sqlite3.Connection, g: dict) -> dict:
    saved = progress(conn, g)
    remaining = max(g["amount"] - saved, 0)
    per_day = per_month = days_left = None
    today = timeutil.today()
    if g["due_date"] and g["status"] == "active":
        due = date.fromisoformat(g["due_date"])
        days_left = max((due - today).days + 1, 1)
        per_day = _ceil_div(remaining, days_left)
        per_month = _ceil_div(remaining, _months_left(today, due))
    return {"id": g["id"], "title": g["title"], "amount": g["amount"], "due_date": g["due_date"],
            "account_id": g["account_id"], "source": g["source"], "start_date": g["start_date"],
            "status": g["status"], "include_in_forecast": bool(g["include_in_forecast"]), "note": g["note"],
            "saved": saved, "remaining": remaining, "percent": min(round(saved * 100 / g["amount"]), 100),
            "days_left": days_left, "per_day": per_day, "per_month": per_month,
            "reached": saved >= g["amount"], "version": g["version"]}


def list_goals(conn: sqlite3.Connection) -> list[dict]:
    return [goal_out(conn, g) for g in common.rows(conn, "SELECT * FROM goals ORDER BY status='active' DESC, "
                                                         "due_date IS NULL, due_date, id")]


def monthly_need(conn: sqlite3.Connection) -> tuple[int, list[dict]]:
    """Для прогноза: сумма «в месяц» активных целей, отмеченных «учитывать в прогнозе»."""
    items = [goal_out(conn, g) for g in common.rows(conn, "SELECT * FROM goals WHERE status='active' "
                                                          "AND include_in_forecast=1 ORDER BY id")]
    items = [i for i in items if i["per_month"]]
    return sum(i["per_month"] for i in items), items


def _check(conn: sqlite3.Connection, g: dict) -> None:
    if g.get("amount") is not None and g["amount"] <= 0:
        raise common.invalid({"amount": "больше нуля"})
    for key in ("due_date", "start_date"):
        if g.get(key):
            try:
                date.fromisoformat(g[key])
            except ValueError:
                raise common.invalid({key: "дата YYYY-MM-DD"}) from None
    if g.get("status") not in (None, *STATUSES):
        raise common.invalid({"status": "active, done или dropped"})
    common.require_ref(conn, "accounts", g.get("account_id"), "account_id")
    if g.get("source") == "balance" and not g.get("account_id"):
        raise common.invalid({"account_id": "для прогресса по остатку нужен счёт"})


def create(conn: sqlite3.Connection, data: dict, actor: str) -> tuple[dict, bool]:
    existing = common.row(conn, "SELECT * FROM goals WHERE client_id=?", (data["client_id"],))
    if existing:
        return goal_out(conn, existing), True
    data = dict(data, source=str(data.get("source") or "savings"))
    data["start_date"] = data.get("start_date") or timeutil.today().isoformat()
    _check(conn, data)
    now = timeutil.now_ts()
    data.update(include_in_forecast=int(bool(data.get("include_in_forecast"))), created_at=now, updated_at=now)
    ident = common.insert(conn, "goals", data)
    common.audit(conn, actor, "goals", ident, "create")
    return goal_out(conn, common.get_or_404(conn, "goals", ident, "goal")), False


def patch(conn: sqlite3.Connection, ident: int, changes: dict, actor: str) -> dict:
    g = common.get_or_404(conn, "goals", ident, "goal")
    version = changes.pop("version")
    if common.check_version(g, version, lambda: goal_out(conn, g), changes, ("include_in_forecast",)):
        return goal_out(conn, g)
    required = ("title", "amount", "source", "start_date", "status", "include_in_forecast")
    changes = {k: (str(v) if k in ("source", "status") and v is not None else v)
               for k, v in changes.items() if v is not None or k not in required}
    _check(conn, {**g, **changes})
    if "include_in_forecast" in changes:
        changes["include_in_forecast"] = int(changes["include_in_forecast"])
    common.update(conn, "goals", ident, changes, bump_version=True, touch=True)
    common.audit(conn, actor, "goals", ident, "update", common.diff_of(g, changes))
    return goal_out(conn, common.get_or_404(conn, "goals", ident, "goal"))


def delete(conn: sqlite3.Connection, ident: int, actor: str) -> None:
    g = common.get_or_404(conn, "goals", ident, "goal")
    conn.execute("DELETE FROM goals WHERE id=?", (ident,))
    common.audit(conn, actor, "goals", ident, "delete", {"title": [g["title"], None]})
