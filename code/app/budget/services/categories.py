"""Дерево категорий: группа → категории; in_avg наследуется от группы (contract.md §4.3).

Всё дерево — данные пользователя и управляется из приложения (§4.3). Записи, правила, шаблоны и планы
ссылаются на категорию по id, а код после создания не меняется: переименование и переезд ничего не ломают.
"""
from __future__ import annotations

import json
import re
import sqlite3

from budget import personal, timeutil
from budget.enums import CATEGORY_ICONS
from budget.errors import ApiError, ErrorCode
from budget.services import common

CAT_SQL = """
SELECT c.*, g.code AS group_code, g.name AS group_name, g.kind AS group_kind,
       g.is_archived AS group_archived, COALESCE(c.in_avg, g.in_avg, 1) AS eff_in_avg
FROM categories c JOIN category_groups g ON g.id = c.group_id
"""

# на этих категориях держится сама программа: комиссии, вопросы по непонятным тратам, доход без своей категории
SYSTEM_CODES = frozenset({"bank.fee3", "other.unsorted", "income.other"})

NAME_MAX = 60
_TRANSLIT = dict(zip("абвгдежзийклмнопрстуфхцчшщъыьэюяөүңәһі",
                     ("a", "b", "v", "g", "d", "e", "zh", "z", "i", "y", "k", "l", "m", "n", "o", "p", "r", "s", "t",
                      "u", "f", "h", "c", "ch", "sh", "sch", "", "y", "", "e", "yu", "ya", "o", "u", "ng", "a", "h",
                      "i")))


def cat_by_id(conn: sqlite3.Connection, ident: int) -> dict | None:
    return common.row(conn, CAT_SQL + " WHERE c.id = ?", (ident,))


def cat_by_code(conn: sqlite3.Connection, code: str) -> dict | None:
    return common.row(conn, CAT_SQL + " WHERE c.code = ?", (code,))


def id_by_code(conn: sqlite3.Connection, code: str) -> int | None:
    return common.scalar(conn, "SELECT id FROM categories WHERE code = ?", (code,))


def income_by_source(conn: sqlite3.Connection, source: str) -> int | None:
    """Источник ожидаемого дохода → категория: хвост кода из группы income или код целиком (с точкой)."""
    return id_by_code(conn, source if "." in source else f"income.{source}")


def code_map(conn: sqlite3.Connection) -> dict[str, int]:
    return {r["code"]: r["id"] for r in conn.execute("SELECT id, code FROM categories")}


def _checked_icon(name: str | None) -> str:
    """Имя значка → как хранить: '' — без своего (значок группы)."""
    if name and name not in CATEGORY_ICONS:
        raise common.invalid({"icon": f"нет значка «{name}»"})
    return name or ""


def _group_icon(value: str | None) -> str | None:
    """Значок группы: имя из набора или эмодзи (так было в прежних базах)."""
    if value and value not in CATEGORY_ICONS and (value.isascii() or len(value) > 8):
        raise common.invalid({"icon": f"нет значка «{value}»"})
    return value or None


def seed_icons(conn: sqlite3.Connection) -> int:
    """Один раз дать значки своим категориям из personal.json (category_icons: {код: значок}).
    Выбранное в приложении (и убранное) не трогается."""
    return sum(conn.execute("UPDATE categories SET icon=? WHERE code=? AND icon IS NULL", (icon, code)).rowcount
               for code, icon in personal.section("category_icons").items() if icon in CATEGORY_ICONS)


def category_out(c: dict) -> dict:
    return {"id": c["id"], "code": c["code"], "name": c["name"], "hint": c["hint"], "icon": c["icon"] or None,
            "in_avg": bool(c["eff_in_avg"]), "sort": c["sort"], "is_archived": bool(c["is_archived"]),
            "is_system": c["code"] in SYSTEM_CODES}


def _group_out(g: dict, cats: list[dict]) -> dict:
    return {"id": g["id"], "code": g["code"], "name": g["name"], "kind": g["kind"], "color": g["color"],
            "icon": g["icon"], "in_avg": bool(g["in_avg"]), "sort": g["sort"], "is_archived": bool(g["is_archived"]),
            "categories": [category_out(c) for c in cats if c["group_id"] == g["id"]]}


def tree(conn: sqlite3.Connection) -> list[dict]:
    cats = common.rows(conn, CAT_SQL + " ORDER BY c.sort, c.id")
    return [_group_out(g, cats) for g in common.rows(conn, "SELECT * FROM category_groups ORDER BY sort, id")]


def group_out(conn: sqlite3.Connection, ident: int) -> dict:
    group = common.get_or_404(conn, "category_groups", ident, "category_group")
    return _group_out(group, common.rows(conn, CAT_SQL + " WHERE c.group_id=? ORDER BY c.sort, c.id", (ident,)))


# ------------------------------------------------------------------ имена и коды
def _checked_name(conn: sqlite3.Connection, name: str, sql: str, params: tuple) -> str:
    """Непустое имя, не занятое соседом (sql выбирает имена действующих соседей)."""
    name = " ".join(name.split())
    if not name or len(name) > NAME_MAX:
        raise common.invalid({"name": f"от 1 до {NAME_MAX} знаков"})
    if any(r[0].casefold() == name.casefold() for r in conn.execute(sql, params)):
        raise common.invalid({"name": "такое название уже есть"})
    return name


def _slug(name: str, fallback: str) -> str:
    latin = "".join(_TRANSLIT.get(ch, ch) for ch in name.lower().replace("ё", "е"))
    return re.sub(r"[^a-z0-9]+", "_", latin).strip("_")[:24].strip("_") or fallback


def _free_code(conn: sqlite3.Connection, table: str, stem: str) -> str:
    """«slug_номер»: номер есть всегда, поэтому новый код не совпадёт со служебным."""
    number = 1
    while common.scalar(conn, f"SELECT 1 FROM {table} WHERE code=?", (f"{stem}_{number}",)):  # noqa: S608
        number += 1
    return f"{stem}_{number}"


def _next_sort(conn: sqlite3.Connection, table: str) -> int:
    return common.scalar(conn, f"SELECT COALESCE(MAX(sort), 0) + 1 FROM {table}")  # noqa: S608


# ------------------------------------------------------------------ группы
def create_group(conn: sqlite3.Connection, data: dict, actor: str) -> dict:
    row = {"kind": str(data["kind"]), "color": data.get("color"), "icon": _group_icon(data.get("icon")),
           "in_avg": int(data.get("in_avg", True)),
           "sort": data["sort"] if data.get("sort") is not None else _next_sort(conn, "category_groups")}
    row["name"] = _checked_name(conn, data["name"], "SELECT name FROM category_groups WHERE is_archived=0 AND kind=?",
                                (row["kind"],))
    row["code"] = _free_code(conn, "category_groups", _slug(row["name"], "group"))
    ident = common.insert(conn, "category_groups", row)
    common.audit(conn, actor, "category_groups", ident, "create")
    return group_out(conn, ident)


def patch_group(conn: sqlite3.Connection, ident: int, changes: dict, actor: str) -> dict:
    cur = common.get_or_404(conn, "category_groups", ident, "category_group")
    changes = {k: v for k, v in changes.items() if v is not None or k in ("color", "icon")}
    if "name" in changes:
        changes["name"] = _checked_name(conn, changes["name"], "SELECT name FROM category_groups WHERE is_archived=0 "
                                                              "AND kind=? AND id<>?", (cur["kind"], ident))
    if "icon" in changes:
        changes["icon"] = _group_icon(changes["icon"])
    for key in ("in_avg", "is_archived"):
        if key in changes:
            changes[key] = int(changes[key])
    common.update(conn, "category_groups", ident, changes)
    common.audit(conn, actor, "category_groups", ident, "update", common.diff_of(cur, changes))
    return group_out(conn, ident)


def delete_group(conn: sqlite3.Connection, ident: int, actor: str) -> dict:
    cur = common.get_or_404(conn, "category_groups", ident, "category_group")
    inside = common.scalar(conn, "SELECT COUNT(*) FROM categories WHERE group_id=?", (ident,))
    if inside:
        raise ApiError(ErrorCode.GROUP_NOT_EMPTY, "В группе есть категории: сначала перенеси их в другую группу "
                                                  "или удали.", {"categories": inside})
    limits = conn.execute("DELETE FROM limits WHERE group_id=?", (ident,)).rowcount
    found = common.row(conn, "SELECT value FROM settings WHERE key='group_people'")
    if found:                                   # связь «группа про одного человека» уходит вместе с группой
        links = json.loads(found["value"])
        if links.pop(cur["code"], None) is not None:
            conn.execute("UPDATE settings SET value=?, updated_at=? WHERE key='group_people'",
                         (json.dumps(links), timeutil.now_ts()))
    conn.execute("DELETE FROM category_groups WHERE id=?", (ident,))
    common.audit(conn, actor, "category_groups", ident, "delete",
                 {"code": [cur["code"], None], "name": [cur["name"], None], "limits_removed": [limits, None]})
    return {"id": ident, "moved_to": None, "moved": {}}


# ------------------------------------------------------------------ категории
def _siblings(conn: sqlite3.Connection, name: str, group_id: int, except_id: int | None) -> str:
    return _checked_name(conn, name, "SELECT name FROM categories WHERE is_archived=0 AND group_id=? AND id IS NOT ?",
                         (group_id, except_id))


def create(conn: sqlite3.Connection, data: dict, actor: str) -> dict:
    group = common.require_ref(conn, "category_groups", data["group_id"], "group_id")
    row = {k: v for k, v in data.items() if v is not None}
    row["name"] = _siblings(conn, data["name"], group["id"], None)
    if row.get("code"):
        if row["code"].split(".")[0] != group["code"]:
            raise common.invalid({"code": f"должен начинаться с «{group['code']}.»"})
        if cat_by_code(conn, row["code"]):
            raise ApiError(ErrorCode.VALIDATION_ERROR, "Категория с таким кодом уже есть.",
                           {"fields": {"code": "занят"}})
    else:
        row["code"] = _free_code(conn, "categories", f"{group['code']}.{_slug(row['name'], 'cat')}")
    if "icon" in row:
        row["icon"] = _checked_icon(row["icon"])
    if "in_avg" in row:
        row["in_avg"] = int(row["in_avg"])
    if not row.get("sort"):
        row["sort"] = _next_sort(conn, "categories")
    ident = common.insert(conn, "categories", row)
    common.audit(conn, actor, "categories", ident, "create")
    return category_out(cat_by_id(conn, ident))


def patch(conn: sqlite3.Connection, ident: int, changes: dict, actor: str) -> dict:
    cur = cat_by_id(conn, ident)
    if not cur:
        raise common.not_found("category", ident)
    changes = {k: v for k, v in changes.items() if v is not None or k in ("hint", "in_avg", "icon")}
    group_id = changes.get("group_id", cur["group_id"])
    if group_id != cur["group_id"]:
        group = common.require_ref(conn, "category_groups", group_id, "group_id")
        if group["kind"] != cur["group_kind"]:
            raise common.invalid({"group_id": "расходы и доходы не смешиваются: выбери группу того же вида"})
    if "name" in changes or group_id != cur["group_id"]:
        name = changes.get("name", cur["name"])
        if name != cur["name"] or group_id != cur["group_id"]:
            changes["name"] = _siblings(conn, name, group_id, ident)
    if "icon" in changes:                               # null — убрать свой значок
        changes["icon"] = _checked_icon(changes["icon"])
    for key in ("in_avg", "is_archived"):
        if changes.get(key) is not None:
            changes[key] = int(changes[key])
    common.update(conn, "categories", ident, changes)
    common.audit(conn, actor, "categories", ident, "update", common.diff_of(cur, changes))
    return category_out(cat_by_id(conn, ident))


# ------------------------------------------------------------------ удаление и перенос
# что ссылается на категорию: ключ ответа → (таблица, колонка, условие «это ещё живое»)
_LINKS = {
    "operations": ("operations", "category_id", "deleted_at IS NULL"),
    "rules": ("rules", "set_category_id", "1"),
    "templates": ("templates", "category_id", "is_archived=0"),
    "income_plans": ("income_plans", "category_id", "1"),
    "obligations": ("obligations", "category_id", "1"),
    "purchases": ("planned_purchases", "category_id", "1"),
}


def usage(conn: sqlite3.Connection, ident: int) -> dict[str, int]:
    """Сколько живых записей держится за категорию (удалённые операции и убранные шаблоны не мешают)."""
    out = {key: common.scalar(conn, f"SELECT COUNT(*) FROM {table} WHERE {column}=? AND {alive}",  # noqa: S608
                              (ident,))
           for key, (table, column, alive) in _LINKS.items()}
    out["expected_incomes"] = len(_expected_by_source(conn, ident))
    return out


def _expected_by_source(conn: sqlite3.Connection, ident: int) -> list[tuple[str, int]]:
    """Ожидания и планы без своей категории, которые находят эту по источнику."""
    found = []
    for table in ("income_plans", "expected_incomes"):
        extra = " AND category_id IS NULL" if table == "income_plans" else (
            " AND (plan_id IS NULL OR plan_id IN (SELECT id FROM income_plans WHERE category_id IS NULL))")
        for r in conn.execute(f"SELECT id, source FROM {table} WHERE 1{extra}"):  # noqa: S608
            if income_by_source(conn, r["source"]) == ident:
                found.append((table, r["id"]))
    return found


def _swap_in_drafts(conn: sqlite3.Connection, ident: int, target: int | None) -> int:
    """Категория внутри ещё не записанных черновиков: импорт (предпросмотр) и бот (кнопки)."""
    changed = 0

    def swap(box: dict | None) -> bool:
        hit = False
        if box and box.get("category_id") == ident:
            box["category_id"], hit = target, True
        if box and ident in (box.get("category_alternatives") or []):
            box["category_alternatives"] = list(dict.fromkeys(
                target if x == ident else x for x in box["category_alternatives"] if x != ident or target))
            hit = True
        return hit

    for line in common.rows(conn, "SELECT s.id, s.raw, s.question FROM statement_lines s "
                                  "JOIN imports i ON i.id=s.import_id WHERE i.status='parsed'"):
        extra = json.loads(line["raw"] or "{}")
        hit = any([swap(extra.get("proposal")), swap(extra.get("original"))])
        question = json.loads(line["question"]) if line["question"] else None
        if question:
            options = []
            for option in question.get("options", []):
                if option.get("code") == f"cat:{ident}":
                    hit = True
                    if target is None or any(o.get("code") == f"cat:{target}" for o in question["options"]):
                        continue
                    option = dict(option, code=f"cat:{target}", label=cat_by_id(conn, target)["name"])
                options.append(option)
            question["options"] = options
        if hit:
            changed += 1
            conn.execute("UPDATE statement_lines SET raw=?, question=? WHERE id=?",
                         (json.dumps(extra, ensure_ascii=False),
                          json.dumps(question, ensure_ascii=False) if question else None, line["id"]))
    for draft in common.rows(conn, "SELECT id, parsed FROM bot_drafts WHERE status='pending'"):
        parsed = json.loads(draft["parsed"])
        if swap(parsed):
            changed += 1
            conn.execute("UPDATE bot_drafts SET parsed=? WHERE id=?", (json.dumps(parsed, ensure_ascii=False),
                                                                       draft["id"]))
    return changed


def delete(conn: sqlite3.Connection, ident: int, move_to: int | None, actor: str) -> dict:
    """Пустую категорию — удалить; занятую — только с переносом всего в move_to (тот же вид: расход или доход)."""
    cur = cat_by_id(conn, ident)
    if not cur:
        raise common.not_found("category", ident)
    if cur["code"] in SYSTEM_CODES:
        raise ApiError(ErrorCode.SYSTEM_CATEGORY, "На этой категории держится само приложение: её можно "
                                                  "переименовать или скрыть, но не удалить.", {"code": cur["code"]})
    target = None
    if move_to is not None:
        target = cat_by_id(conn, move_to)
        if not target or target["id"] == ident or target["is_archived"]:
            raise common.invalid({"move_to": "выбери другую действующую категорию"})
        if target["group_kind"] != cur["group_kind"]:
            raise common.invalid({"move_to": "расходы переносятся в расходную категорию, доходы — в доходную"})
    used = usage(conn, ident)
    if target is None and any(used.values()):
        raise ApiError(ErrorCode.CATEGORY_IN_USE, "В категории есть записи. Выбери, куда их перенести.",
                       {"usage": used})

    now = timeutil.now_ts()
    trail: dict[str, list] = {"code": [cur["code"], None], "name": [cur["name"], None], "moved_to": [None, move_to]}
    by_source = _expected_by_source(conn, ident)        # до переноса: потом старую по источнику не найти
    for key, (table, column, _) in _LINKS.items():
        ids = [r[0] for r in conn.execute(f"SELECT id FROM {table} WHERE {column}=?", (ident,))]  # noqa: S608
        if not ids:
            continue
        extra = ""
        columns = [r[1] for r in conn.execute(f"PRAGMA table_info({table})")]
        if "updated_at" in columns:                     # чтобы приложение на телефоне подтянуло изменение
            extra += f", updated_at='{now}'"
        if "version" in columns:
            extra += ", version = version + 1"
        if table == "operations" and move_to is None:   # здесь только удалённые: расход без категории база
            extra += ", status = CASE WHEN type IN ('expense','income') THEN 'review' ELSE status END"  # терпит лишь так
        conn.execute(f"UPDATE {table} SET {column}=?{extra} WHERE {column}=?", (move_to, ident))  # noqa: S608
        trail[key] = [ids, None]                        # какие именно — чтобы перенос можно было разобрать
    if target:
        source = target["code"].removeprefix("income.")  # в другой группе доходов — код целиком
        for table, row_id in by_source:
            conn.execute(f"UPDATE {table} SET source=? WHERE id=?", (source, row_id))  # noqa: S608
            if table == "income_plans":
                conn.execute("UPDATE income_plans SET category_id=? WHERE id=?", (move_to, row_id))

    moved_limits = dropped_limits = 0
    for lim in common.rows(conn, "SELECT * FROM limits WHERE category_id=?", (ident,)):
        taken = target and common.scalar(conn, "SELECT 1 FROM limits WHERE category_id=? AND month IS ?",
                                         (move_to, lim["month"]))
        if target and not taken:
            conn.execute("UPDATE limits SET category_id=? WHERE id=?", (move_to, lim["id"]))
            moved_limits += 1
        else:                                           # у получателя свой лимит — он и остаётся
            conn.execute("DELETE FROM limits WHERE id=?", (lim["id"],))
            dropped_limits += 1
    drafts = _swap_in_drafts(conn, ident, move_to)
    conn.execute("DELETE FROM categories WHERE id=?", (ident,))
    common.audit(conn, actor, "categories", ident, "delete", trail)
    moved = dict(used, limits=moved_limits, limits_removed=dropped_limits, drafts=drafts)
    return {"id": ident, "moved_to": move_to, "moved": {k: v for k, v in moved.items() if v} if target else
            {k: v for k, v in (("limits_removed", dropped_limits),) if v}}
