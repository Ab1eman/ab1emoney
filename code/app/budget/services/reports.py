"""Отчёт месяца и ряды по месяцам (contract.md §6.1, §6.2, §6.10)."""
from __future__ import annotations

import sqlite3

from budget import money, timeutil
from budget.enums import OP_TYPE_LABELS
from budget.services import common, forecast, plan


def real_expenses(conn: sqlite3.Connection, month: str) -> int:
    return -common.scalar(conn, "SELECT COALESCE(SUM(amount_kgs),0) FROM v_ops WHERE type='expense' AND month=?",
                          (month,))


def partner_net(conn: sqlite3.Connection, month: str) -> int:
    return -common.scalar(conn, "SELECT COALESCE(SUM(amount_kgs),0) FROM v_ops WHERE type='expense' AND month=? "
                                "AND group_code='partner'", (month,))


def income_split(conn: sqlite3.Connection, month: str) -> tuple[int, int, int]:
    """(всего, на обычные счета, на крипто-счета) — в сомах по курсу операции."""
    r = conn.execute("SELECT COALESCE(SUM(o.amount_kgs),0), "
                     "COALESCE(SUM(CASE WHEN a.kind='crypto' THEN o.amount_kgs END),0) "
                     "FROM v_ops o JOIN accounts a ON a.id=o.account_id WHERE o.type='income' AND o.month=?",
                     (month,)).fetchone()
    return r[0], r[0] - r[1], r[1]


def _journal(conn: sqlite3.Connection, month: str, kind: str) -> int:
    return common.scalar(conn, "SELECT COALESCE(SUM(amount),0) FROM debt_events WHERE deleted_at IS NULL "
                               "AND kind=? AND substr(date,1,7)=?", (kind, month))


def _type_sum(conn: sqlite3.Connection, month: str, op_type: str) -> int:
    return common.scalar(conn, "SELECT COALESCE(SUM(amount_kgs),0) FROM v_ops WHERE month=? AND type=?",
                         (month, op_type))


def saved_in_month(conn: sqlite3.Connection, month: str) -> int:
    row = common.row(conn, "SELECT saved_amount FROM month_plans WHERE month=?", (month,))
    if row:
        return row["saved_amount"]
    return -common.scalar(conn, "SELECT COALESCE(SUM(amount_kgs),0) FROM v_ops WHERE month=? AND type='saving' "
                                "AND amount<0", (month,))


def month_report(conn: sqlite3.Connection, month: str) -> dict:
    first, last = timeutil.month_bounds(month)
    total = real_expenses(conn, month)
    window = forecast.avg_window(conn, month)    # «как обычно» — всё окно целиком, как в эталоне
    limits = {(s["scope"], s["code"]): s for s in plan.limits_status(conn, month)["items"]}

    cat_rows = common.rows(conn, """
        SELECT g.id AS group_id, g.code AS group_code, g.name AS group_name, g.color, g.sort AS gsort,
               c.id AS category_id, c.code, c.name, -SUM(o.amount_kgs) AS total, COUNT(*) AS count
        FROM operations o JOIN categories c ON c.id=o.category_id JOIN category_groups g ON g.id=c.group_id
        WHERE o.deleted_at IS NULL AND o.type='expense' AND o.month=?
        GROUP BY c.id ORDER BY g.sort, g.id, c.sort, c.id""", (month,))
    window_totals: dict[int, int] = {}
    if window:
        marks = ",".join("?" * len(window))
        for r in conn.execute(f"SELECT c.group_id, -SUM(o.amount_kgs) FROM operations o "  # noqa: S608
                              f"JOIN categories c ON c.id=o.category_id WHERE o.deleted_at IS NULL "
                              f"AND o.type='expense' AND o.month IN ({marks}) GROUP BY c.group_id", window):
            window_totals[r[0]] = r[1]
    groups: dict[int, dict] = {}
    for r in cat_rows:
        g = groups.setdefault(r["group_id"], {
            "group_id": r["group_id"], "code": r["group_code"], "name": r["group_name"], "color": r["color"],
            "total": 0, "share_pct": 0.0,
            "avg": money.div_round(window_totals.get(r["group_id"], 0), len(window)) if window else 0,
            "limit": limits.get(("group", r["group_code"])), "categories": []})
        g["total"] += r["total"]
        g["categories"].append({"category_id": r["category_id"], "code": r["code"], "name": r["name"],
                                "total": r["total"], "count": r["count"]})
    group_list = list(groups.values())
    for g in group_list:
        g["share_pct"] = round(100 * g["total"] / total, 1) if total else 0.0
        g["categories"].sort(key=lambda x: -x["total"])
    group_list.sort(key=lambda x: -x["total"])

    types = []
    found = {r["type"]: r for r in common.rows(conn, """
        SELECT type, COALESCE(SUM(CASE WHEN amount_kgs>0 THEN amount_kgs END),0) AS inflow,
               COALESCE(-SUM(CASE WHEN amount_kgs<0 THEN amount_kgs END),0) AS outflow, COUNT(*) AS count
        FROM v_ops WHERE month=? GROUP BY type""", (month,))}
    for code, label in OP_TYPE_LABELS.items():
        if code in found:
            r = found[code]
            types.append({"type": code, "label": label, "inflow": r["inflow"], "outflow": r["outflow"],
                          "net": r["inflow"] - r["outflow"], "count": r["count"]})

    income_total, on_accounts, on_crypto = income_split(conn, month)
    income_cats = common.rows(conn, """
        SELECT c.id AS category_id, c.code, c.name, SUM(o.amount_kgs) AS total, COUNT(*) AS count
        FROM operations o JOIN categories c ON c.id=o.category_id
        WHERE o.deleted_at IS NULL AND o.type='income' AND o.month=? GROUP BY c.id ORDER BY c.sort, c.id""",
        (month,))
    daily = [{"day": r["day"], "expense": r["expense"]} for r in common.rows(
        conn, "SELECT day, -SUM(amount_kgs) AS expense FROM v_ops WHERE type='expense' AND month=? "
              "GROUP BY day ORDER BY day", (month,))]
    merchants = common.rows(conn, """
        SELECT COALESCE(merchant,'без названия') AS merchant, -SUM(amount_kgs) AS total, COUNT(*) AS count
        FROM v_ops WHERE type='expense' AND month=? AND amount_kgs<0 AND is_fee=0
        GROUP BY COALESCE(merchant,'без названия') ORDER BY total DESC, MIN(id) LIMIT 10""", (month,))
    spent_without_partner = total - partner_net(conn, month)
    return {
        "month": month, "period_from": str(first), "period_to": str(last), "complete": last < timeutil.today(),
        "income": {"total": income_total, "on_accounts": on_accounts, "on_crypto": on_crypto,
                   "by_category": income_cats},
        "real_expenses": total, "real_expenses_without_partner": spent_without_partner,
        "partner_net": partner_net(conn, month), "groups": group_list, "types": types,
        "lent": _journal(conn, month, "lent"), "returned": _journal(conn, month, "repaid"),
        "my_debt_net": _type_sum(conn, month, "my_debt"), "for_other_net": -_type_sum(conn, month, "for_other"),
        "saved": saved_in_month(conn, month), "net": income_total - total, "daily": daily,
        "top_merchants": merchants,
        "review_count": common.scalar(conn, "SELECT COUNT(*) FROM v_ops WHERE month=? AND status='review'", (month,)),
    }


def months_series(conn: sqlite3.Connection, month_from: str | None = None, month_to: str | None = None) -> dict:
    months = [r[0] for r in conn.execute(
        "SELECT DISTINCT month FROM operations WHERE deleted_at IS NULL ORDER BY month")]
    items = []
    for m in months:
        if (month_from and m < month_from) or (month_to and m > month_to):
            continue
        by_group = {r["group_code"]: r["total"] for r in common.rows(
            conn, "SELECT COALESCE(group_code,'none') AS group_code, -SUM(amount_kgs) AS total FROM v_ops "
                  "WHERE type='expense' AND month=? GROUP BY group_code ORDER BY total DESC", (m,))}
        income = income_split(conn, m)[0]
        spent = real_expenses(conn, m)
        items.append({"month": m, "income": income, "real_expenses": spent, "partner_net": partner_net(conn, m),
                      "net": income - spent, "by_group": by_group})
    return {"items": items}
