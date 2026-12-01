"""Места: разные написания одного заведения («КД Куликовский ФМ…», «KD Kulikovskiy») → одно место.

Место есть у расхода без человека (переводы людям — это «люди», а не «места») и не у строки комиссии.
Операции не переписываются: место определяется по правилам при чтении (contract.md §4.15).
"""
from __future__ import annotations

import hashlib
import re
import sqlite3

from budget import timeutil
from budget.errors import ApiError, ErrorCode
from budget.services import common, people, settings

MARKER = "merchants_seeded"
NO_NAME_KEY, NO_NAME = "none", "Без названия"

# Начальные правила — только очевидные. Остальное владелец объединяет сам. 'word' — с начала любого слова.
SEED = (
    ("Куликовский", (("куликов", "word"), ("kulikov", "word"))),
    ("Тулпар (автобус)", (("tulpar", "word"), ("тулпар", "word"))),
    ("Гипермаркет", (("гипермаркет", "word"),)),
    ("Азия", (("азия", "exact"), ("азия 85", "exact"), ("азия mini", "exact"), ("asia 20", "word"),
              ("aziya", "word"))),
    ("SPAR", (("spar", "word"),)),
    ("Globus", (("globus", "word"), ("глобус", "word"))),
    ("WB Taxi", (("wb taxi", "word"),)),
    ("Yandex Go", (("yandex go", "word"), ("яндекс go", "word"))),
    ("Яндекс Еда", (("яндекс еда", "word"), ("yandex eda", "word"))),
    ("Capito", (("capito", "word"),)),
    ("MCafe", (("mcafe", "word"), ("mсafe", "word"))),
    ("Оазис", (("оазис", "word"), ("oasis", "word"))),
    ("Мубарак", (("мубарак", "word"), ("mubarak", "word"))),
    ("Вок-лагман", (("вок лагман", "word"),)),
    ("Столовая «Жети Даам»", (("жети даам", "word"),)),
    ("Аптека ФМ", (("фм аптека", "word"),)),
    ("Claude (Anthropic)", (("anthropic", "word"), ("claude", "word"))),
    ("Google", (("google", "word"),)),
    ("Steam", (("steam", "word"),)),
    ("ESC Arena", (("esc arena", "word"),)),
    ("Medcenter.kg", (("medcenter", "word"),)),
    ("Beeline", (("beeline", "word"),)),
    ("Вендинг", (("vending", "word"),)),
)


# служебные приставки банка: «VTS ZIELINSKI & ROZEN» и «ZIELINSKI & ROZEN» — одно место
BANK_PREFIX_NORM = re.compile(r"^(?:vts(?: recr)?|wl|pos) ")
BANK_PREFIX_RAW = re.compile(r"^(?:VTS(?:\s+RECR)?|WL|POS)\b[\s*]*", re.IGNORECASE)
# переводы людям без привязки к человеку — не места: имя с инициалом, скрытые имя или карта, перевод
PERSON_LIKE = re.compile(r"^[^\W\d_]{2,}(?:[ '-][^\W\d_]{2,})?\s+[^\W\d_]\.(?:\s?[^\W\d_]\.)?$"   # «Эрлан М.»
                         r"|\*{3}"                                                              # «А***Т А***В»
                         r"|^[A-Z][a-z]+\.[A-Z][a-z]+(?:\.|$)")                                 # «Asanov.Bakyt»
TRANSFER_NORM = re.compile(r"^(?:перевод|qr перевод|cash in|кэшин|oct )|(?:^| )elqr$")


def place_norm(raw: str | None) -> str:
    return BANK_PREFIX_NORM.sub("", people.norm(raw or ""))


def shown_name(raw: str) -> str:
    """Название несведённого места без банковской приставки."""
    return BANK_PREFIX_RAW.sub("", raw.strip()) or raw.strip()


def is_transfer_to_person(raw: str) -> bool:
    return bool(PERSON_LIKE.search(raw.strip()) or TRANSFER_NORM.search(people.norm(raw)))


class Resolver:
    """Правила один раз из базы → быстрое определение места для тысяч операций."""

    def __init__(self, conn: sqlite3.Connection | None, rows: list[dict] | None = None):
        if rows is None:
            rows = common.rows(conn, "SELECT a.merchant_id, a.pattern_norm, a.match, m.name FROM merchant_aliases a "
                                     "JOIN merchants m ON m.id=a.merchant_id ORDER BY a.merchant_id, a.id")
        rows = [{**r, "pattern_norm": BANK_PREFIX_NORM.sub("", r["pattern_norm"])} for r in rows]
        self.exact = {r["pattern_norm"]: (r["merchant_id"], r["name"]) for r in rows if r["match"] == "exact"}
        # из нескольких «word» побеждает самое длинное: «куликовский … азия молл» — Куликовский, а не Азия
        self.words = sorted(((r["pattern_norm"], (r["merchant_id"], r["name"])) for r in rows if r["match"] == "word"),
                            key=lambda x: (-len(x[0]), x[1][0]))
        self._cache: dict[str, tuple[int, str] | None] = {}

    def merchant(self, raw_norm: str) -> tuple[int, str] | None:
        if raw_norm not in self._cache:
            found = self.exact.get(raw_norm)
            if not found:
                padded = f" {raw_norm}"
                found = next((m for pattern, m in self.words if f" {pattern}" in padded), None)
            self._cache[raw_norm] = found
        return self._cache[raw_norm]

    def place(self, raw: str | None) -> tuple[str, str]:
        """→ (ключ, как показывать). Ключ не содержит названия — его можно класть в адрес запроса."""
        norm = place_norm(raw)
        if not norm:
            return NO_NAME_KEY, NO_NAME
        found = self.merchant(norm)
        if found:
            return f"m{found[0]}", found[1]
        return "r" + hashlib.sha1(norm.encode()).hexdigest()[:12], shown_name(raw)    # noqa: S324 — не секрет

    def of_operation(self, op: dict) -> tuple[str | None, str | None]:
        if op["type"] != "expense" or op["person_id"] or op["is_fee"]:
            return None, None
        raw = op["merchant"] or ""
        # правило владельца главнее догадки: «Сетниязов С.» можно объединить в место
        if raw and not self.merchant(place_norm(raw)) and is_transfer_to_person(raw):
            return None, None
        return self.place(op["merchant"])


def seed_resolver() -> Resolver:
    """Начальные правила без базы — для эталонных моков (docs/fixtures)."""
    return Resolver(None, [{"merchant_id": i, "name": name, "match": match, "pattern_norm": people.norm(pattern)}
                           for i, (name, aliases) in enumerate(SEED, 1) for pattern, match in aliases])


# ------------------------------------------------------------------ чтение и правка владельцем
def _alias_rows(conn: sqlite3.Connection, merchant_id: int) -> list[dict]:
    return common.rows(conn, "SELECT id, pattern, match, source FROM merchant_aliases WHERE merchant_id=? ORDER BY id",
                       (merchant_id,))


def usage(conn: sqlite3.Connection) -> dict[str, dict]:
    """ключ места → {count, total, spellings} по всей истории расходов."""
    resolver = Resolver(conn)
    out: dict[str, dict] = {}
    for op in common.rows(conn, "SELECT type, person_id, is_fee, merchant, amount_kgs FROM operations "
                                "WHERE deleted_at IS NULL AND type='expense' AND person_id IS NULL AND is_fee=0"):
        key, _ = resolver.of_operation(op)
        if key is None:
            continue
        item = out.setdefault(key, {"count": 0, "total": 0, "spellings": {}})
        item["count"] += op["amount_kgs"] < 0
        item["total"] -= op["amount_kgs"]
        if op["merchant"]:
            item["spellings"][op["merchant"]] = item["spellings"].get(op["merchant"], 0) + 1
    return out


def merchant_out(conn: sqlite3.Connection, m: dict, used: dict | None = None) -> dict:
    used = usage(conn) if used is None else used
    item = used.get(f"m{m['id']}", {"count": 0, "total": 0, "spellings": {}})
    return {"id": m["id"], "key": f"m{m['id']}", "name": m["name"], "note": m["note"],
            "aliases": _alias_rows(conn, m["id"]), "count": item["count"], "total": item["total"],
            "spellings": sorted(item["spellings"], key=lambda s: (-item["spellings"][s], s)), "version": m["version"]}


def list_out(conn: sqlite3.Connection, q: str | None = None) -> list[dict]:
    used = usage(conn)
    found = [merchant_out(conn, m, used) for m in common.rows(conn, "SELECT * FROM merchants ORDER BY id")]
    if q:
        needle = people.norm(q)
        found = [m for m in found if any(needle in people.norm(s) for s in
                                         [m["name"], *m["spellings"], *(a["pattern"] for a in m["aliases"])])]
    return sorted(found, key=lambda m: (-m["total"], m["name"]))


def _get(conn: sqlite3.Connection, ident: int) -> dict:
    return common.get_or_404(conn, "merchants", ident, "merchant")


def _check_name(conn: sqlite3.Connection, name: str, own: int = 0) -> str:
    name = name.strip()
    if not people.norm(name):
        raise common.invalid({"name": "нужно название"})
    other = common.scalar(conn, "SELECT id FROM merchants WHERE lower_u(name)=lower_u(?) AND id<>?", (name, own))
    if other:
        raise ApiError(ErrorCode.IN_USE, "Место с таким названием уже есть.", {"merchant_id": other})
    return name


def _insert_alias(conn: sqlite3.Connection, merchant_id: int, pattern: str, match: str, source: str) -> int:
    """Тот же образец у этого же места — не ошибка (повтор из очереди), у другого — 409."""
    norm = place_norm(pattern)
    if len(norm) < (3 if match == "word" else 1):
        raise common.invalid({"pattern": "слишком коротко: для «с начала слова» нужно хотя бы 3 знака"
                                         if match == "word" else "нужны буквы или цифры"})
    row = common.row(conn, "SELECT id, merchant_id FROM merchant_aliases WHERE pattern_norm=? AND match=?",
                     (norm, match))
    if row:
        if row["merchant_id"] != merchant_id:
            raise ApiError(ErrorCode.IN_USE, "Это написание уже у другого места.", {"merchant_id": row["merchant_id"]})
        return row["id"]
    return common.insert(conn, "merchant_aliases", {
        "merchant_id": merchant_id, "pattern": pattern.strip(), "pattern_norm": norm, "match": match,
        "source": source, "created_at": timeutil.now_ts()})


def create(conn: sqlite3.Connection, data: dict, actor: str, source: str = "manual") -> dict:
    """Без образцов место собирает расходы, записанные ровно его названием."""
    name = _check_name(conn, data["name"])
    now = timeutil.now_ts()
    ident = common.insert(conn, "merchants", {"name": name, "note": data.get("note"), "created_at": now,
                                              "updated_at": now})
    for alias in data.get("aliases") or [{"pattern": name, "match": "exact"}]:
        _insert_alias(conn, ident, alias["pattern"], str(alias.get("match") or "exact"), source)
    common.audit(conn, actor, "merchants", ident, "create")
    return merchant_out(conn, _get(conn, ident))


def patch(conn: sqlite3.Connection, ident: int, changes: dict, actor: str) -> dict:
    m = _get(conn, ident)
    version = changes.pop("version")
    if common.check_version(m, version, lambda: merchant_out(conn, m), changes):
        return merchant_out(conn, m)
    changes = {k: v for k, v in changes.items() if v is not None or k == "note"}
    if "name" in changes:
        changes["name"] = _check_name(conn, changes["name"], ident)
    common.update(conn, "merchants", ident, changes, bump_version=True, touch=True)
    common.audit(conn, actor, "merchants", ident, "update", common.diff_of(m, changes))
    return merchant_out(conn, _get(conn, ident))


def delete(conn: sqlite3.Connection, ident: int, actor: str) -> None:
    """Убирает только объединение: траты остаются и снова видны под своими написаниями."""
    m = _get(conn, ident)
    conn.execute("DELETE FROM merchants WHERE id=?", (ident,))
    common.audit(conn, actor, "merchants", ident, "delete", {"name": [m["name"], None]})


def add_alias(conn: sqlite3.Connection, ident: int, pattern: str, match: str, actor: str) -> dict:
    _get(conn, ident)
    alias_id = _insert_alias(conn, ident, pattern, match, "manual")
    common.audit(conn, actor, "merchant_aliases", alias_id, "create")
    return common.row(conn, "SELECT id, pattern, match, source FROM merchant_aliases WHERE id=?", (alias_id,))


def delete_alias(conn: sqlite3.Connection, ident: int, alias_id: int, actor: str) -> None:
    cur = conn.execute("DELETE FROM merchant_aliases WHERE id=? AND merchant_id=?", (alias_id, ident))
    if not cur.rowcount:
        raise common.not_found("merchant_alias", alias_id)
    common.audit(conn, actor, "merchant_aliases", alias_id, "delete")


def seed(conn: sqlite3.Connection) -> list[str]:
    """Начальные правила — один раз: удалённое владельцем не возвращается."""
    if common.scalar(conn, "SELECT 1 FROM settings WHERE key=?", (MARKER,)):
        return []
    added = 0
    for name, aliases in SEED:
        norms = [(people.norm(p), m) for p, m in aliases]
        taken = any(common.scalar(conn, "SELECT 1 FROM merchant_aliases WHERE pattern_norm=? AND match=?", pair)
                    for pair in norms)
        if taken or common.scalar(conn, "SELECT 1 FROM merchants WHERE lower_u(name)=lower_u(?)", (name,)):
            continue
        create(conn, {"name": name, "aliases": [{"pattern": p, "match": m} for p, m in aliases]}, "migration", "seed")
        added += 1
    settings.put(conn, MARKER, timeutil.now_ts())
    return [f"Мест с правилами объединения заведено: {added}."] if added else []
