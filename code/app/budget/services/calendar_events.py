"""Календарь: ожидаемые доходы, обязательные, обещания, покупки (contract.md §1.1)."""
from __future__ import annotations

import sqlite3
from datetime import date, timedelta

from budget import timeutil
from budget.services import common, debts, plan

MAX_DAYS = 92


def months_between(first: date, last: date) -> list[str]:
    out, m = [], timeutil.month_of(first)
    while m <= timeutil.month_of(last):
        out.append(m)
        m = timeutil.add_months(m, 1)
    return out


def parse_range(date_from: str | None, date_to: str | None) -> tuple[date, date]:
    """По умолчанию — текущий месяц. Окно не больше 92 дней."""
    try:
        first = date.fromisoformat(date_from) if date_from else timeutil.today().replace(day=1)
        last = date.fromisoformat(date_to) if date_to else timeutil.month_bounds(timeutil.month_of(first))[1]
    except ValueError as exc:
        raise common.invalid({"from": "нужны даты вида 2026-12-01"}) from exc
    if last < first:
        raise common.invalid({"to": "конец раньше начала"})
    if last - first > timedelta(days=MAX_DAYS):
        raise common.invalid({"to": f"окно не больше {MAX_DAYS} дней"})
    return first, last


def calendar(conn: sqlite3.Connection, first: date, last: date) -> dict:
    d1, d2 = str(first), str(last)
    items = []

    def add(on: str, until: str | None, kind: str, title: str, amount, currency: str, amount_kgs, status: str,
            entity: str, ident: int) -> None:
        items.append({"date": on, "date_to": until, "kind": kind, "title": title, "amount": amount,
                      "currency": currency, "amount_kgs": amount_kgs, "status": status,
                      "ref": {"entity": entity, "id": ident}})

    for e in common.rows(conn, "SELECT * FROM expected_incomes WHERE status<>'cancelled' AND window_from<=? "
                               "AND window_to>=? ORDER BY id", (d2, d1)):
        out = plan.income_out(conn, e)
        add(e["window_from"], e["window_to"], "income", e["title"], e["amount"], e["currency"], out["amount_kgs"],
            e["status"], "expected_income", e["id"])

    for ob in plan.obligation_rows(conn):
        for month in months_between(first, last):
            due = plan.due_in(ob, month)
            if not due or not first <= due <= last:
                continue
            state = plan.payment_state(conn, ob, month)
            if state == "skipped":
                continue
            out = plan.obligation_out(conn, ob)
            add(str(due), None, "obligation", ob["title"], ob["amount"], ob["currency"], out["amount_kgs"],
                "paid" if state == "paid" else "due", "obligation", ob["id"])

    today = timeutil.today()
    for p in debts.promise_rows(conn, status="open"):
        start = p["due_from"] or p["due_to"] or str(max(first, min(today, last)))
        until = p["due_to"] or (d2 if p["trigger"] in ("soon", "own_salary") else None)
        if start > d2 or (until or start) < d1:
            continue
        out = debts.promise_out(conn, p)
        if out["expected_amount"] < debts.DUST:
            continue
        add(start, until, "promise", f"{out['person_name']}: {p['text'] or 'обещал вернуть'}", out["expected_amount"],
            "KGS", out["expected_amount"], "overdue" if out["overdue"] else "open", "promise", p["id"])

    for p in plan.purchase_rows(conn):
        if p["status"] != "planned" or not p["target_month"]:
            continue
        start, end = timeutil.month_bounds(p["target_month"])
        if start > last or end < first:
            continue
        out = plan.purchase_out(conn, p)
        add(str(max(start, first)), str(min(end, last)), "purchase", p["title"], p["amount"], p["currency"],
            out["amount_kgs"], "planned", "purchase", p["id"])

    items.sort(key=lambda x: (x["date"], x["kind"], x["ref"]["id"]))
    return {"date_from": d1, "date_to": d2, "items": items}
