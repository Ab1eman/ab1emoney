"""Бюджет по группам «план против факта» (волна 6, п. 3; contract.md §4.22).

План — сумма на группу расходов в месяц (`group_plans`). Факт — реальные расходы группы за месяц (возвраты
уменьшают, как в отчёте месяца). Предупреждение мягкое, как у лимитов: от 80% — warn, больше плана — over.
Шаблон «как в прошлом месяце»: план прошлого месяца, а если его нет — факт прошлого месяца (округлённый до 100 сом).
"""
from __future__ import annotations

import sqlite3

from budget import money, timeutil
from budget.services import common

WARN_PCT = 80
ROUND_TO = 10_000                  # 100 сом


def _spent(conn: sqlite3.Connection, month: str) -> dict[int, int]:
    rows = conn.execute("SELECT c.group_id, -SUM(o.amount_kgs) FROM v_ops o JOIN categories c ON c.id=o.category_id "
                        "WHERE o.type='expense' AND o.month=? GROUP BY c.group_id", (month,))
    return {r[0]: r[1] for r in rows}


def _planned(conn: sqlite3.Connection, month: str) -> dict[int, int]:
    return {r[0]: r[1] for r in conn.execute("SELECT group_id, amount FROM group_plans WHERE month=?", (month,))}


def _state(planned: int | None, spent: int) -> tuple[int | None, str]:
    if not planned:
        return None, "none" if planned is None else ("over" if spent > 0 else "ok")
    pct = max(money.div_round(100 * spent, planned), 0)
    return pct, "over" if spent > planned else "warn" if pct >= WARN_PCT else "ok"


def status(conn: sqlite3.Connection, month: str) -> dict:
    planned, spent = _planned(conn, month), _spent(conn, month)
    items = []
    for g in common.rows(conn, "SELECT id, code, name, is_archived FROM category_groups WHERE kind='expense' "
                               "ORDER BY sort, id"):
        p, s = planned.get(g["id"]), spent.get(g["id"], 0)
        if p is None and (s == 0 or g["is_archived"]):
            continue
        pct, state = _state(p, s)
        items.append({"group_id": g["id"], "code": g["code"], "name": g["name"], "planned": p, "spent": s,
                      "left": None if p is None else p - s, "pct": pct, "state": state})
    total_planned = sum(i["planned"] or 0 for i in items)
    total_spent = sum(i["spent"] for i in items if i["planned"] is not None)
    return {"month": month, "items": items, "total_planned": total_planned, "total_spent_planned": total_spent,
            "total_left": total_planned - total_spent, "unplanned_spent": sum(i["spent"] for i in items
                                                                           if i["planned"] is None)}


def put(conn: sqlite3.Connection, month: str, items: list[dict], actor: str) -> dict:
    """Задать план месяца по группам: amount=None — убрать группу из плана. Остальные группы не трогаются."""
    for i, item in enumerate(items):
        g = common.require_ref(conn, "category_groups", item["group_id"], f"items.{i}.group_id")
        if g["kind"] != "expense":
            raise common.invalid({f"items.{i}.group_id": "только группа расходов"})
        if item.get("amount") is not None and item["amount"] < 0:
            raise common.invalid({f"items.{i}.amount": "не меньше нуля"})
    now = timeutil.now_ts()
    before = _planned(conn, month)
    for item in items:
        if item.get("amount") is None:
            conn.execute("DELETE FROM group_plans WHERE month=? AND group_id=?", (month, item["group_id"]))
        else:
            conn.execute("INSERT INTO group_plans (month, group_id, amount, updated_at) VALUES (?,?,?,?) "
                         "ON CONFLICT(month, group_id) DO UPDATE SET amount=excluded.amount, "
                         "updated_at=excluded.updated_at", (month, item["group_id"], item["amount"], now))
    after = _planned(conn, month)
    diff = {str(g): [before.get(g), after.get(g)] for g in set(before) | set(after) if before.get(g) != after.get(g)}
    common.audit(conn, actor, "group_plans", int(month.replace("-", "")), "update", diff)
    return status(conn, month)


def copy_previous(conn: sqlite3.Connection, month: str, actor: str) -> dict:
    """«Как в прошлом месяце»: план прошлого месяца, иначе его факт. Уже заданные группы этого месяца не меняются."""
    prev = timeutil.add_months(month, -1)
    source = _planned(conn, prev)
    if not source:
        source = {g: -(-s // ROUND_TO) * ROUND_TO for g, s in _spent(conn, prev).items() if s > 0}
        source = {g: s for g, s in source.items()
                  if common.scalar(conn, "SELECT kind FROM category_groups WHERE id=?", (g,)) == "expense"}
    current = _planned(conn, month)
    items = [{"group_id": g, "amount": a} for g, a in source.items() if g not in current]
    return put(conn, month, items, actor) if items else status(conn, month)


def warnings_for(conn: sqlite3.Connection, month: str, category_id: int | None) -> list[dict]:
    """Мягкие предупреждения к записи расхода (как у лимитов): группа этой категории на 80%+ или сверх плана."""
    if not category_id:
        return []
    group_id = common.scalar(conn, "SELECT group_id FROM categories WHERE id=?", (category_id,))
    planned = common.scalar(conn, "SELECT amount FROM group_plans WHERE month=? AND group_id=?", (month, group_id))
    if planned is None:
        return []
    spent = _spent(conn, month).get(group_id, 0)
    pct, state = _state(planned, spent)
    if state not in ("warn", "over"):
        return []
    name = common.scalar(conn, "SELECT name FROM category_groups WHERE id=?", (group_id,))
    month_text = timeutil.MONTHS_ACC[int(month[5:]) - 1]
    text = (f"{name}: план на {month_text} превышен — потрачено {money.format_som(spent)} из "
            f"{money.format_som(planned)}." if state == "over" else
            f"{name}: потрачено {pct}% плана на {month_text}.")
    return [{"code": "group_plan", "ref": None, "text": text}]
