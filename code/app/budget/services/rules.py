"""Правила авторазметки: CRUD, «перекрасить похожие», обучение на исправлениях (contract.md §8.5).

Проверка «подходит ли правило» — одна с импортом: budget.importer.rule_matches.
"""
from __future__ import annotations

import logging
import re
import sqlite3

from budget import timeutil
from budget.errors import ApiError, ErrorCode
from budget.services import categories, common, operations, people

log = logging.getLogger("budget.rules")
LEARNED_PRIORITY = 10
UNTOUCHABLE = ("loan_out", "loan_back", "my_debt", "saving", "found")   # долги, накопления и находки не трогаем
KEYS = ("id", "priority", "field", "pattern", "account_id", "direction", "amount_min", "amount_max", "ts_from",
        "ts_to", "set_type", "set_category_id", "set_person_id", "set_comment", "origin", "hits", "active")


def rule_out(r: dict) -> dict:
    out = {k: r[k] for k in KEYS}
    out["active"] = bool(out["active"])
    return out


def list_out(conn: sqlite3.Connection) -> list[dict]:
    return [rule_out(r) for r in common.rows(conn, "SELECT * FROM rules ORDER BY priority, id")]


def _get(conn: sqlite3.Connection, ident: int) -> dict:
    return common.get_or_404(conn, "rules", ident, "rule")


def _check(conn: sqlite3.Connection, data: dict) -> None:
    try:
        re.compile(data["pattern"])
    except re.error as exc:
        raise common.invalid({"pattern": f"неверное регулярное выражение: {exc}"}) from exc
    if not data["pattern"]:
        raise common.invalid({"pattern": "пустой шаблон подойдёт ко всему"})
    if data.get("set_type") == "found":
        raise common.invalid({"set_type": "«Найдено» ставится только вручную"})
    if not (data.get("set_type") or data.get("set_category_id") or data.get("set_person_id")
            or data.get("set_comment")):
        raise common.invalid({"set_type": "правило ничего не меняет"})
    common.require_ref(conn, "accounts", data.get("account_id"), "account_id")
    common.require_ref(conn, "categories", data.get("set_category_id"), "set_category_id")
    common.require_ref(conn, "people", data.get("set_person_id"), "set_person_id")


def insert_rule(conn: sqlite3.Connection, data: dict) -> int:
    now = timeutil.now_ts()
    return common.insert(conn, "rules", dict(data, created_at=now, updated_at=now))


def create(conn: sqlite3.Connection, data: dict, actor: str) -> dict:
    data = dict(data, set_type=None if data.get("set_type") is None else str(data["set_type"]), origin="manual")
    _check(conn, data)
    ident = insert_rule(conn, data)
    common.audit(conn, actor, "rules", ident, "create")
    return rule_out(_get(conn, ident))


def patch(conn: sqlite3.Connection, ident: int, changes: dict, actor: str) -> dict:
    old = _get(conn, ident)
    nullable = ("set_type", "set_category_id", "set_person_id", "set_comment")
    changes = {k: v for k, v in changes.items() if v is not None or k in nullable}
    if changes.get("set_type") is not None:
        changes["set_type"] = str(changes["set_type"])
    _check(conn, {**old, **changes})
    if "active" in changes:
        changes["active"] = int(changes["active"])
    common.update(conn, "rules", ident, changes, touch=True)
    common.audit(conn, actor, "rules", ident, "update", common.diff_of(old, changes))
    return rule_out(_get(conn, ident))


def delete(conn: sqlite3.Connection, ident: int, actor: str) -> None:
    rule = _get(conn, ident)
    if rule["origin"] in ("classify", "override"):
        raise ApiError(ErrorCode.IN_USE, "Это встроенное правило — его можно только выключить.",
                       {"origin": rule["origin"]})
    conn.execute("UPDATE operations SET rule_id=NULL WHERE rule_id=?", (ident,))
    conn.execute("DELETE FROM rules WHERE id=?", (ident,))
    common.audit(conn, actor, "rules", ident, "delete")


# ------------------------------------------------------------------ применение
def to_ref(r: dict):
    from budget.importer.base import RuleRef

    return RuleRef(r["id"], r["priority"], r["field"], r["pattern"], r["account_id"], r["direction"], r["amount_min"],
                   r["amount_max"], r["ts_from"], r["ts_to"], r["set_type"], r["set_category_id"],
                   r["set_person_id"], r["set_comment"])


def _candidates(conn: sqlite3.Connection) -> list[dict]:
    """Операции, которые не правились руками: размечены правилом, с вопросом или пришли из выписки."""
    return common.rows(conn, """
        SELECT o.*, COALESCE(s.counterparty, o.merchant) AS counterparty, s.description
        FROM operations o LEFT JOIN statement_lines s ON s.id=o.statement_line_id
        WHERE o.deleted_at IS NULL AND o.is_fee=0 AND o.debt_event_id IS NULL
          AND (o.rule_id IS NOT NULL OR o.status='review'
               OR (o.source IN ('import','migration') AND NOT EXISTS (
                     SELECT 1 FROM audit_log a WHERE a.entity='operations' AND a.entity_id=o.id
                     AND a.action='update' AND a.actor IN ('web','miniapp','bot'))))
        ORDER BY o.ts, o.id""")


def _changes_for(conn: sqlite3.Connection, rule: dict, op: dict) -> dict:
    """Что изменит правило у операции. Пусто — нечего менять или получилось бы неверно."""
    if op["type"] in UNTOUCHABLE:
        return {}
    new_type = rule["set_type"] or op["type"]
    category_id = rule["set_category_id"] or (op["category_id"] if new_type in ("expense", "income") else None)
    if new_type not in ("expense", "income"):
        category_id = None
    person_id = rule["set_person_id"] or op["person_id"]
    category = categories.cat_by_id(conn, category_id) if category_id else None
    if operations.check_fields(new_type, op["amount"], category, person_id, "ok", is_leg=new_type == "transfer"):
        return {}
    wanted = {"type": new_type, "category_id": category_id, "person_id": person_id}
    if rule["set_comment"] and not op["comment"]:
        wanted["comment"] = rule["set_comment"]
    return {k: v for k, v in wanted.items() if op[k] != v}


def _matching(conn: sqlite3.Connection, rule: dict, exclude: int | None = None):
    from budget.importer import rule_matches

    ref = to_ref(rule)
    for op in _candidates(conn):
        if op["id"] == exclude or not rule_matches(
                ref, counterparty=op["counterparty"], description=op["description"] or op["comment"],
                amount=op["amount"], account_id=op["account_id"], ts=op["ts"]):
            continue
        changes = _changes_for(conn, rule, op)
        if changes:
            yield op, changes


def apply(conn: sqlite3.Connection, ident: int, actor: str) -> dict:
    rule = _get(conn, ident)
    done = []
    for op, changes in _matching(conn, rule):
        changes["rule_id"] = ident
        if op["status"] == "review":
            changes.update(status="ok", question=None)
        common.update(conn, "operations", op["id"], changes, bump_version=True, touch=True)
        common.audit(conn, "system", "operations", op["id"], "update",
                     {**common.diff_of(op, changes), "applied_by_rule": [None, ident], "asked_by": [None, actor]})
        done.append(op["id"])
    if done:
        conn.execute("UPDATE rules SET hits=hits+?, last_hit_at=? WHERE id=?", (len(done), timeutil.now_ts(), ident))
    return {"rule_id": ident, "updated": len(done), "operation_ids": done}


# ------------------------------------------------------------------ обучение (§8.5)
def save_draft(conn: sqlite3.Connection, draft, actor: str) -> tuple[str, int] | None:
    """Сохранить, что вернуло обучение B2: ('rule', id) | ('alias', id) | None."""
    from budget.importer.base import AliasDraft

    if draft is None:
        return None
    if isinstance(draft, AliasDraft):
        if people.is_anonymous(conn, draft.alias) or people.alias_owner(conn, draft.alias, draft.person_id):
            return None
        ident = people.add_alias_row(conn, draft.person_id, draft.alias, "learned")
        if ident is None:
            return None
        common.audit(conn, actor, "person_aliases", ident, "create")
        return "alias", ident
    person_id = None
    if draft.set_person_full_name:
        person_id = common.scalar(conn, "SELECT id FROM people WHERE full_name=? OR display_name=? ORDER BY id LIMIT 1",
                                  (draft.set_person_full_name, draft.set_person_full_name))
    row = {"priority": draft.priority, "field": draft.field, "pattern": draft.pattern,
           "direction": draft.direction, "set_type": draft.set_type,
           "set_category_id": categories.id_by_code(conn, draft.set_category_code) if draft.set_category_code else None,
           "set_person_id": person_id, "set_comment": draft.set_comment, "origin": draft.origin, "active": 1}
    existing = common.scalar(conn, "SELECT id FROM rules WHERE origin='learned' AND pattern=? AND field=? "
                                   "AND direction=?", (row["pattern"], row["field"], row["direction"]))
    if existing:
        common.update(conn, "rules", existing, row, touch=True)
        common.audit(conn, actor, "rules", existing, "update")
        return "rule", existing
    ident = insert_rule(conn, row)
    common.audit(conn, actor, "rules", ident, "create")
    return "rule", ident


def learn_from_patch(conn: sqlite3.Connection, before: dict, after: dict, actor: str) -> tuple[dict | None, int]:
    """Владелец исправил операцию из выписки → правило или алиас. Сбой обучения не отменяет правку."""
    from budget.importer import base
    from budget.services import imports

    conn.execute("SAVEPOINT learn")
    try:
        line = common.row(conn, "SELECT counterparty FROM statement_lines WHERE id=?", (before["statement_line_id"],))
        counterparty = (line or {}).get("counterparty") or before["merchant"]
        snapshot = base.OperationSnapshot(before["id"], before["account_id"], before["amount"], before["type"],
                                          before["category_id"], before["person_id"], counterparty, before["rule_id"],
                                          before["source"], ts=before["ts"])
        correction = base.Correction(
            type=after["type"] if after["type"] != before["type"] else None,
            category_id=after["category_id"] if after["category_id"] != before["category_id"] else None,
            person_id=after["person_id"] if after["person_id"] != before["person_id"] else None)
        context = imports.build_context(conn, before["account_id"], before["day"], before["day"])
        saved = save_draft(conn, base.learn_from_correction(snapshot, correction, context), actor)
        result: tuple[dict | None, int] = (None, 0)
        if saved and saved[0] == "rule":
            rule = _get(conn, saved[1])
            result = rule_out(rule), sum(1 for _ in _matching(conn, rule, exclude=before["id"]))
        conn.execute("RELEASE learn")
        return result
    except Exception:  # noqa: BLE001 — обучение вторично: правка операции должна пройти
        conn.execute("ROLLBACK TO learn")
        conn.execute("RELEASE learn")
        log.exception("не получилось запомнить правило по исправлению операции %s", before["id"])
        return None, 0
