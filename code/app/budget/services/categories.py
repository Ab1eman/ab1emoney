"""Дерево категорий: группа → категории; in_avg наследуется от группы (contract.md §4.3)."""
from __future__ import annotations

import sqlite3

from budget import personal
from budget.enums import CATEGORY_ICONS
from budget.errors import ApiError, ErrorCode
from budget.services import common

CAT_SQL = """
SELECT c.*, g.code AS group_code, g.name AS group_name, g.kind AS group_kind,
       COALESCE(c.in_avg, g.in_avg, 1) AS eff_in_avg
FROM categories c JOIN category_groups g ON g.id = c.group_id
"""


def cat_by_id(conn: sqlite3.Connection, ident: int) -> dict | None:
    return common.row(conn, CAT_SQL + " WHERE c.id = ?", (ident,))


def cat_by_code(conn: sqlite3.Connection, code: str) -> dict | None:
    return common.row(conn, CAT_SQL + " WHERE c.code = ?", (code,))


def id_by_code(conn: sqlite3.Connection, code: str) -> int | None:
    return common.scalar(conn, "SELECT id FROM categories WHERE code = ?", (code,))


def code_map(conn: sqlite3.Connection) -> dict[str, int]:
    return {r["code"]: r["id"] for r in conn.execute("SELECT id, code FROM categories")}


def _checked_icon(name: str | None) -> str:
    """Имя значка → как хранить: '' — без своего (значок группы)."""
    if name and name not in CATEGORY_ICONS:
        raise common.invalid({"icon": f"нет значка «{name}»"})
    return name or ""


def seed_icons(conn: sqlite3.Connection) -> int:
    """Один раз дать значки своим категориям из personal.json (category_icons: {код: значок}).
    Выбранное в приложении (и убранное) не трогается."""
    return sum(conn.execute("UPDATE categories SET icon=? WHERE code=? AND icon IS NULL", (icon, code)).rowcount
               for code, icon in personal.section("category_icons").items() if icon in CATEGORY_ICONS)


def category_out(c: dict) -> dict:
    return {"id": c["id"], "code": c["code"], "name": c["name"], "hint": c["hint"], "icon": c["icon"] or None,
            "in_avg": bool(c["eff_in_avg"]), "sort": c["sort"], "is_archived": bool(c["is_archived"])}


def tree(conn: sqlite3.Connection) -> list[dict]:
    cats = common.rows(conn, CAT_SQL + " ORDER BY c.sort, c.id")
    out = []
    for g in common.rows(conn, "SELECT * FROM category_groups ORDER BY sort, id"):
        out.append({"id": g["id"], "code": g["code"], "name": g["name"], "kind": g["kind"], "color": g["color"],
                    "icon": g["icon"], "in_avg": bool(g["in_avg"]), "sort": g["sort"],
                    "categories": [category_out(c) for c in cats if c["group_id"] == g["id"]]})
    return out


def create(conn: sqlite3.Connection, data: dict, actor: str) -> dict:
    group = common.require_ref(conn, "category_groups", data["group_id"], "group_id")
    if data["code"].split(".")[0] != group["code"]:
        raise common.invalid({"code": f"должен начинаться с «{group['code']}.»"})
    if cat_by_code(conn, data["code"]):
        raise ApiError(ErrorCode.VALIDATION_ERROR, "Категория с таким кодом уже есть.", {"fields": {"code": "занят"}})
    row = dict(data)
    if row.get("icon") is not None:
        row["icon"] = _checked_icon(row["icon"])
    if row.get("in_avg") is not None:
        row["in_avg"] = int(row["in_avg"])
    ident = common.insert(conn, "categories", row)
    common.audit(conn, actor, "categories", ident, "create")
    return category_out(cat_by_id(conn, ident))


def patch(conn: sqlite3.Connection, ident: int, changes: dict, actor: str) -> dict:
    cur = cat_by_id(conn, ident)
    if not cur:
        raise common.not_found("category", ident)
    changes = {k: v for k, v in changes.items() if v is not None or k in ("hint", "in_avg", "icon")}
    if "icon" in changes:                               # null — убрать свой значок
        changes["icon"] = _checked_icon(changes["icon"])
    for key in ("in_avg", "is_archived"):
        if changes.get(key) is not None:
            changes[key] = int(changes[key])
    common.update(conn, "categories", ident, changes)
    common.audit(conn, actor, "categories", ident, "update", common.diff_of(cur, changes))
    return category_out(cat_by_id(conn, ident))
