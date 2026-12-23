"""Люди, алиасы (alias_norm, contract.md §4.4), фото в DATA_DIR/photos."""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from pathlib import Path

from budget import timeutil
from budget.errors import ApiError, ErrorCode
from budget.services import common, settings

MAX_PHOTO_BYTES = 5 * 1024 * 1024
PHOTO_TYPES = {"jpg": "image/jpeg", "png": "image/png", "webp": "image/webp"}
_NORM_RE = re.compile(r"[a-zа-яәөүңі0-9]+")


def norm(value: str) -> str:
    """alias_norm: нижний регистр, ё→е, без ударений, только буквы и цифры (§4.4)."""
    s = value.lower().replace("ё", "е").replace("́", "")
    return " ".join(_NORM_RE.findall(s))


def is_anonymous(conn: sqlite3.Connection, alias: str) -> bool:
    """Обезличенный отправитель («ElQR», «Иван И.», CASH IN) — не алиас никому."""
    n = norm(alias)
    if re.search(r"^\d{6}\*{4}\d{4}$", alias.strip()):
        return True
    for item in settings.get(conn, "anonymous_counterparties"):
        a = norm(item)
        if not a:
            continue
        if a == "elqr":
            if n == a:
                return True
        elif n == a or n.startswith(a + " ") or f" {a} " in f" {n} ":
            return True
    return False


def photo_url(p: dict) -> str | None:
    if not p.get("photo_path"):
        return None
    sha = p["photo_path"].rsplit("-", 1)[-1].split(".")[0]
    return f"api/v1/people/{p['id']}/photo?v={sha}"


def get(conn: sqlite3.Connection, person_id: int) -> dict:
    return common.get_or_404(conn, "people", person_id, "person")


def balances(conn: sqlite3.Connection) -> dict[int, tuple[int, int]]:
    """person_id → (мне должны, я должен), тыйыны. Меньше сома по модулю — ноль (§6.3, T4-6)."""
    return {r["person_id"]: (dust_free(r["owed_to_me"]), dust_free(r["i_owe"]))
            for r in conn.execute("SELECT * FROM v_person_debt")}


def dust_free(value: int) -> int:
    """Копейки опечаток (35 000,01 против 35 000) не показываются долгом: |x| < 1 сома = 0."""
    return 0 if abs(value or 0) < 100 else value


def aliases(conn: sqlite3.Connection, person_id: int) -> list[dict]:
    return common.rows(conn, "SELECT id, alias, source, note FROM person_aliases WHERE person_id=? ORDER BY id",
                       (person_id,))


def default_person_for(conn: sqlite3.Connection, category_id: int | None) -> int | None:
    """Группа расходов «про одного человека» (код partner): расход в ней без человека относится к нему.

    Связь группа → человек лежит в настройке group_people ({"partner": id}), её заводит перенос.
    """
    if not category_id:
        return None
    group = common.scalar(conn, "SELECT g.code FROM categories c JOIN category_groups g ON g.id=c.group_id "
                                "WHERE c.id=?", (category_id,))
    raw = common.scalar(conn, "SELECT value FROM settings WHERE key='group_people'")
    person_id = json.loads(raw).get(group) if raw else None
    if person_id and common.scalar(conn, "SELECT 1 FROM people WHERE id=? AND is_archived=0", (person_id,)):
        return person_id
    return None


def person_out(conn: sqlite3.Connection, p: dict, bal: tuple[int, int] | None = None,
               alias_rows: list[dict] | None = None) -> dict:
    if bal is None:
        bal = balances(conn).get(p["id"], (0, 0))
    return {
        "id": p["id"], "display_name": p["display_name"], "full_name": p["full_name"], "relation": p["relation"],
        "phone": p["phone"], "telegram": p["telegram"], "notes": p["notes"], "photo_url": photo_url(p),
        "aliases": aliases(conn, p["id"]) if alias_rows is None else alias_rows,
        "is_archived": bool(p["is_archived"]), "in_forecast": bool(p["in_forecast"]), "owed_to_me": bal[0], "i_owe": bal[1], "version": p["version"],
    }


def list_out(conn: sqlite3.Connection, q: str | None = None, relation: str | None = None,
             include_archived: bool = False) -> list[dict]:
    people = common.rows(conn, "SELECT * FROM people ORDER BY id")
    by_alias: dict[int, list[dict]] = {}
    for r in common.rows(conn, "SELECT id, person_id, alias, source, note FROM person_aliases ORDER BY id"):
        by_alias.setdefault(r.pop("person_id"), []).append(r)
    bal = balances(conn)
    needle = norm(q) if q else ""
    out = []
    for p in people:
        if (p["is_archived"] and not include_archived) or (relation and p["relation"] != relation):
            continue
        als = by_alias.get(p["id"], [])
        if needle:
            hay = [p["display_name"], p["full_name"] or ""] + [a["alias"] for a in als]
            if not any(needle in norm(h) for h in hay):
                continue
        out.append(person_out(conn, p, bal.get(p["id"], (0, 0)), als))
    return out


def short_list(conn: sqlite3.Connection) -> list[dict]:
    bal = balances(conn)
    return [{"id": p["id"], "display_name": p["display_name"], "relation": p["relation"], "photo_url": photo_url(p),
             "owed_to_me": bal.get(p["id"], (0, 0))[0], "i_owe": bal.get(p["id"], (0, 0))[1]}
            for p in common.rows(conn, "SELECT * FROM people WHERE is_archived=0 ORDER BY id")]


def alias_owner(conn: sqlite3.Connection, alias: str, except_person: int | None = None) -> int | None:
    return common.scalar(conn, "SELECT person_id FROM person_aliases WHERE alias_norm=? AND person_id<>? LIMIT 1",
                         (norm(alias), except_person or 0))


def _check_alias(conn: sqlite3.Connection, alias: str, person_id: int | None, field: str) -> None:
    if not norm(alias):
        raise common.invalid({field: "в алиасе нет букв или цифр"})
    if is_anonymous(conn, alias):
        raise common.invalid({field: "это обезличенный отправитель — по нему человека не определить"})
    other = alias_owner(conn, alias, person_id)
    if other:
        raise ApiError(ErrorCode.IN_USE, "Этот алиас уже у другого человека.", {"person_id": other})


def add_alias_row(conn: sqlite3.Connection, person_id: int, alias: str, source: str,
                  note: str | None = None) -> int | None:
    """Добавить без проверок на занятость (проверяет вызывающий). None — уже есть у этого человека."""
    cur = conn.execute("INSERT OR IGNORE INTO person_aliases (person_id, alias, alias_norm, source, created_at) "
                       "VALUES (?,?,?,?,?)", (person_id, alias.strip(), norm(alias), source, timeutil.now_ts()))
    if not cur.rowcount:
        return None
    if note:
        conn.execute("UPDATE person_aliases SET note=? WHERE id=?", (note, cur.lastrowid))
    return cur.lastrowid


def add_alias(conn: sqlite3.Connection, person_id: int, alias: str, actor: str, note: str | None = None) -> dict:
    get(conn, person_id)
    _check_alias(conn, alias, person_id, "alias")
    ident = add_alias_row(conn, person_id, alias, "bot" if actor == "bot" else "manual", note)
    if ident is None:
        ident = common.scalar(conn, "SELECT id FROM person_aliases WHERE person_id=? AND alias_norm=?",
                              (person_id, norm(alias)))
        if note is not None:
            conn.execute("UPDATE person_aliases SET note=? WHERE id=?", (note or None, ident))
    else:
        common.audit(conn, actor, "person_aliases", ident, "create")
    return common.row(conn, "SELECT id, alias, source, note FROM person_aliases WHERE id=?", (ident,))


def delete_alias(conn: sqlite3.Connection, person_id: int, alias_id: int, actor: str) -> None:
    cur = conn.execute("DELETE FROM person_aliases WHERE id=? AND person_id=?", (alias_id, person_id))
    if not cur.rowcount:
        raise common.not_found("alias", alias_id)
    common.audit(conn, actor, "person_aliases", alias_id, "delete")


def create(conn: sqlite3.Connection, data: dict, actor: str) -> tuple[dict, bool]:
    """→ (PersonOut, replay). Повтор с тем же client_id не создаёт дубль."""
    existing = common.row(conn, "SELECT * FROM people WHERE client_id=?", (data["client_id"],))
    if existing:
        return person_out(conn, existing), True
    name = data["display_name"].strip()
    if not name:
        raise common.invalid({"display_name": "нужно имя"})
    wanted = [a.strip() for a in data.get("aliases") or [] if a.strip()]
    for a in wanted:
        _check_alias(conn, a, None, "aliases")
    now = timeutil.now_ts()
    ident = common.insert(conn, "people", {
        "client_id": data["client_id"], "display_name": name, "full_name": data.get("full_name"),
        "relation": str(data.get("relation") or "other"), "phone": data.get("phone"),
        "telegram": data.get("telegram"), "notes": data.get("notes"), "created_at": now, "updated_at": now})
    for a in wanted:
        add_alias_row(conn, ident, a, "bot" if actor == "bot" else "manual")
    common.audit(conn, actor, "people", ident, "create")
    return person_out(conn, get(conn, ident)), False


def patch(conn: sqlite3.Connection, person_id: int, changes: dict, actor: str) -> dict:
    p = get(conn, person_id)
    version = changes.pop("version")
    if common.check_version(p, version, lambda: person_out(conn, p), changes, ("in_forecast",)):
        return person_out(conn, p)
    changes = {k: v for k, v in changes.items()
               if v is not None or k in ("full_name", "phone", "telegram", "notes")}
    if "display_name" in changes and not changes["display_name"].strip():
        raise common.invalid({"display_name": "нужно имя"})
    if "relation" in changes:
        changes["relation"] = str(changes["relation"])
    for key in ("is_archived", "in_forecast"):
        if key in changes:
            changes[key] = int(changes[key])
    common.update(conn, "people", person_id, changes, bump_version=True, touch=True)
    common.audit(conn, actor, "people", person_id, "update", common.diff_of(p, changes))
    if changes.get("display_name") and changes["display_name"] != p["display_name"]:
        rename_in_operations(conn, person_id, p["display_name"], changes["display_name"])
    if changes.get("is_archived") == 1 and not p["is_archived"]:
        from budget.services import shares  # В-3 (FA): ушёл в архив — его ссылки отозвать явно

        shares.revoke_for_person(conn, person_id, actor)
    return person_out(conn, get(conn, person_id))


def rename_in_operations(conn: sqlite3.Connection, person_id: int, old: str, new: str) -> int:
    """T1-3: у записей с человеком название — его имя (так их заводит ядро); переименовал — меняется и
    оно (лента, поиск, топ мест). Своё название записи (не равное старому имени) не трогается."""
    return conn.execute("UPDATE operations SET merchant=?, updated_at=?, version=version+1 "
                        "WHERE merchant=? AND (person_id=? OR (is_fee=1 AND parent_id IN "
                        "(SELECT id FROM operations WHERE person_id=?)))",
                        (new, timeutil.now_ts(), old, person_id, person_id)).rowcount


# ------------------------------------------------------------------ объединение
# Таблицы, где person_id — ссылка на человека: при объединении все строки второго переходят к первому.
MERGE_TABLES = ("operations", "debt_events", "promises", "planned_purchases", "templates", "share_links",
                "shared_spaces", "pay_claims")


def merge_preview(conn: sqlite3.Connection, keep_id: int, from_id: int) -> dict:
    """Что переедет от from_id к keep_id (для экрана подтверждения)."""
    _merge_pair(conn, keep_id, from_id)
    counts = {t: common.scalar(conn, f"SELECT COUNT(*) FROM {t} WHERE person_id=?"  # noqa: S608
                               + (" AND deleted_at IS NULL" if t in ("operations", "debt_events") else ""),
                               (from_id,)) for t in MERGE_TABLES}
    counts["aliases"] = common.scalar(conn, "SELECT COUNT(*) FROM person_aliases WHERE person_id=?", (from_id,))
    counts["rules"] = common.scalar(conn, "SELECT COUNT(*) FROM rules WHERE set_person_id=?", (from_id,))
    return counts


def _merge_pair(conn: sqlite3.Connection, keep_id: int, from_id: int) -> tuple[dict, dict]:
    if keep_id == from_id:
        raise common.invalid({"from_id": "это тот же человек"})
    return get(conn, keep_id), get(conn, from_id)


def merge(conn: sqlite3.Connection, keep_id: int, from_id: int, display_name: str | None, actor: str) -> dict:
    """Объединить двух людей: всё от from_id переходит к keep_id, from_id удаляется.

    Займы, операции, обещания, планы, шаблоны, ссылки должнику, правила импорта и написания в выписках
    переезжают; пустые поля карточки (полное имя, телефон, Telegram, фото) берутся у второго, заметки
    склеиваются. Имя второго остаётся написанием — импорт узнаёт его и дальше. Карточка второго целиком
    лежит в audit_log (action 'delete', merged_into), откат — по этой записи.
    """
    keep, other = _merge_pair(conn, keep_id, from_id)
    now = timeutil.now_ts()
    moved = merge_preview(conn, keep_id, from_id)
    old_name = keep["display_name"]
    name = (display_name or "").strip() or old_name
    # операции второго с его именем в названии получают имя объединённого (как при переименовании, T1-3)
    rename_in_operations(conn, from_id, other["display_name"], name)
    for t in MERGE_TABLES:
        have = {r["name"] for r in conn.execute(f"PRAGMA table_info({t})")}
        sets, args = ["person_id=?"], [keep_id]
        if "updated_at" in have:
            sets.append("updated_at=?")
            args.append(now)
        if "version" in have:
            sets.append("version=version+1")
        conn.execute(f"UPDATE {t} SET {', '.join(sets)} WHERE person_id=?", (*args, from_id))  # noqa: S608
    conn.execute("UPDATE rules SET set_person_id=? WHERE set_person_id=?", (keep_id, from_id))
    # написания: дубли (то же написание у обоих) отпадают, остальные переезжают
    conn.execute("UPDATE OR IGNORE person_aliases SET person_id=? WHERE person_id=?", (keep_id, from_id))
    conn.execute("DELETE FROM person_aliases WHERE person_id=?", (from_id,))
    for alias in {other["display_name"], other["full_name"] or "", old_name if name != old_name else ""}:
        if alias.strip() and norm(alias) and not is_anonymous(conn, alias) and not alias_owner(conn, alias, keep_id):
            add_alias_row(conn, keep_id, alias, "manual", "после объединения")
    # связь «группа про одного человека»
    raw = common.scalar(conn, "SELECT value FROM settings WHERE key='group_people'")
    if raw:
        links = json.loads(raw)
        if from_id in links.values():
            links = {k: keep_id if v == from_id else v for k, v in links.items()}
            conn.execute("UPDATE settings SET value=?, updated_at=? WHERE key='group_people'",
                         (json.dumps(links), now))
    # черновики бота, ещё ждущие ответа
    for d in common.rows(conn, "SELECT id, parsed FROM bot_drafts WHERE status='pending'"):
        parsed = json.loads(d["parsed"])
        cand = parsed.get("person_candidates") or []
        if parsed.get("person_id") == from_id or from_id in cand:
            if parsed.get("person_id") == from_id:
                parsed["person_id"] = keep_id
            parsed["person_candidates"] = list(dict.fromkeys(keep_id if c == from_id else c for c in cand))
            conn.execute("UPDATE bot_drafts SET parsed=?, updated_at=? WHERE id=?",
                         (json.dumps(parsed, ensure_ascii=False), now, d["id"]))
    # карточка: пустое берётся у второго, заметки склеиваются
    changes: dict = {}
    for f in ("full_name", "phone", "telegram", "photo_path"):
        if not keep[f] and other[f]:
            changes[f] = other[f]
    if other["notes"] and other["notes"] != keep["notes"]:
        changes["notes"] = f"{keep['notes']}\n{other['notes']}" if keep["notes"] else other["notes"]
    if name != old_name:
        changes["display_name"] = name
        rename_in_operations(conn, keep_id, old_name, name)
    if keep["is_archived"] and not other["is_archived"]:
        changes["is_archived"] = 0
    common.update(conn, "people", keep_id, changes, bump_version=True, touch=True)
    conn.execute("DELETE FROM people WHERE id=?", (from_id,))
    common.audit(conn, actor, "people", keep_id, "update", {**common.diff_of(keep, changes),
                                                           "merged_from": [None, from_id]})
    common.audit(conn, actor, "people", from_id, "delete", {"merged_into": [None, keep_id], "person": [other, None],
                                                          "moved": [moved, None]})
    return person_out(conn, get(conn, keep_id))


# ------------------------------------------------------------------ фото
def sniff_image(data: bytes) -> str | None:
    """Тип по содержимому, а не по имени или заголовку."""
    if data[:3] == b"\xff\xd8\xff":
        return "jpg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def photo_file(data_dir: Path, rel: str) -> Path | None:
    """Путь фото внутри DATA_DIR/photos; всё, что выходит наружу, отбрасывается."""
    root = (data_dir / "photos").resolve()
    path = (data_dir / rel).resolve()
    return path if path.is_relative_to(root) else None


def set_photo(conn: sqlite3.Connection, data_dir: Path, person_id: int, content: bytes, actor: str) -> dict:
    p = get(conn, person_id)
    if len(content) > MAX_PHOTO_BYTES:
        raise ApiError(ErrorCode.FILE_TOO_LARGE, "Фото больше 5 МБ.", {"max_bytes": MAX_PHOTO_BYTES})
    ext = sniff_image(content)
    if not ext:
        raise ApiError(ErrorCode.UNSUPPORTED_FILE, "Нужна картинка JPEG, PNG или WebP.")
    rel = f"photos/{person_id}-{hashlib.sha256(content).hexdigest()[:8]}.{ext}"
    target = data_dir / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(content)
    common.update(conn, "people", person_id, {"photo_path": rel}, bump_version=True, touch=True)
    common.audit(conn, actor, "people", person_id, "update", {"photo_path": [p["photo_path"], rel]})
    _drop_file(data_dir, p["photo_path"], keep=rel)
    return person_out(conn, get(conn, person_id))


def delete_photo(conn: sqlite3.Connection, data_dir: Path, person_id: int, actor: str) -> dict:
    p = get(conn, person_id)
    if not p["photo_path"]:
        raise common.not_found("photo", person_id)
    common.update(conn, "people", person_id, {"photo_path": None}, bump_version=True, touch=True)
    common.audit(conn, actor, "people", person_id, "update", {"photo_path": [p["photo_path"], None]})
    _drop_file(data_dir, p["photo_path"])
    return person_out(conn, get(conn, person_id))


def _drop_file(data_dir: Path, rel: str | None, keep: str | None = None) -> None:
    if rel and rel != keep:
        path = photo_file(data_dir, rel)
        if path:
            path.unlink(missing_ok=True)


def get_photo(conn: sqlite3.Connection, data_dir: Path, person_id: int) -> tuple[Path, str]:
    p = get(conn, person_id)
    path = photo_file(data_dir, p["photo_path"]) if p["photo_path"] else None
    if not path or not path.is_file():
        raise common.not_found("photo", person_id)
    return path, PHOTO_TYPES.get(path.suffix.lstrip("."), "application/octet-stream")
