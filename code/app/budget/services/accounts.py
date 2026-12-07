"""Счета, снимки остатков, остаток на момент t (contract.md §4.2)."""
from __future__ import annotations

import json
import re
import sqlite3

from budget import money, personal, timeutil
from budget.errors import ApiError, ErrorCode
from budget.services import common, rates


def balance_at(conn: sqlite3.Connection, account_id: int, at: str | None = None) -> tuple[int, str]:
    """(остаток в валюте счёта, на какой момент). Снимок ≤ at + операции после него."""
    at = at or timeutil.now_ts()
    snap = common.row(conn, "SELECT ts, balance FROM account_snapshots WHERE account_id=? AND ts<=? "
                            "ORDER BY ts DESC, id DESC LIMIT 1", (account_id, at))
    if not snap:     # T4-R2: момент раньше первого снимка — от снимка назад, а не сумма операций без начального
        later = common.row(conn, "SELECT ts, balance FROM account_snapshots WHERE account_id=? AND ts>? "
                                 "ORDER BY ts, id LIMIT 1", (account_id, at))
        if later:
            r = conn.execute("SELECT COALESCE(SUM(amount), 0) FROM operations WHERE account_id=? AND deleted_at IS NULL "
                             "AND ts>? AND ts<=?", (account_id, at, later["ts"])).fetchone()
            return later["balance"] - r[0], at
    since = snap["ts"] if snap else ""
    r = conn.execute("SELECT COALESCE(SUM(amount), 0), MAX(ts) FROM operations "
                     "WHERE account_id=? AND deleted_at IS NULL AND ts>? AND ts<=?", (account_id, since, at)).fetchone()
    total = (snap["balance"] if snap else 0) + r[0]
    return total, r[1] or (snap["ts"] if snap else at)


ALIAS_RE = re.compile(r"[^\W_](?:[\w'’-]{0,38}[^\W_])?")


def _word(text: str) -> str:
    return text.strip().lower().replace("ё", "е").lstrip("*")


def read_aliases(acc) -> list[str]:
    """«Как называю в тексте» — слова пользователя для этого счёта."""
    return json.loads(acc["text_aliases"] or "[]")


def _checked_aliases(conn: sqlite3.Connection, words: list[str], account_id: int | None) -> str:
    """→ JSON для базы. Слово — одно (так его пишут в строке ввода) и только у одного действующего счёта."""
    clean = list(dict.fromkeys(w for w in map(_word, words) if w))
    bad = [w for w in clean if not ALIAS_RE.fullmatch(w) or w.isdigit() and len(w) != 4]
    if bad:
        raise common.invalid({"text_aliases": f"нужно по одному слову, а не «{bad[0]}»"})
    for other in common.rows(conn, "SELECT * FROM accounts WHERE is_archived=0 AND id IS NOT ?", (account_id,)):
        taken = set(clean) & set(read_aliases(other))
        if taken:
            raise common.invalid({"text_aliases": f"«{sorted(taken)[0]}» уже у счёта «{other['name']}»"})
    return json.dumps(clean, ensure_ascii=False)


def seed_text_aliases(conn: sqlite3.Connection) -> int:
    """Один раз заполнить слова счетов из personal.json (account_words: {код счёта: [слова]}) — так они
    переезжают из прежней версии. Заданное в приложении (и очищенное тоже) не трогается."""
    filled = 0
    for code, words in personal.section("account_words").items():
        value = json.dumps(list(dict.fromkeys(map(_word, words))), ensure_ascii=False)
        filled += conn.execute("UPDATE accounts SET text_aliases=? WHERE code=? AND text_aliases IS NULL",
                               (value, code)).rowcount
    return filled


def account_out(conn: sqlite3.Connection, acc: dict, at: str | None = None) -> dict:
    at = at or timeutil.now_ts()
    balance, as_of = balance_at(conn, acc["id"], at)
    rate = rates.rate_e4(conn, acc["currency"], at[:10])
    used = available = None
    if acc["kind"] == "credit_card":
        used = max(-balance, 0)
        # S3 (2026-12-07): свои деньги сверх лимита (карта «в плюсе») добавляются к доступному
        available = None if acc["credit_limit"] is None else acc["credit_limit"] - used + max(balance, 0)
    return {
        "id": acc["id"], "code": acc["code"], "name": acc["name"], "kind": acc["kind"], "currency": acc["currency"],
        "credit_limit": acc["credit_limit"], "transfer_fee_bp": acc["transfer_fee_bp"],
        "in_forecast": bool(acc["in_forecast"]), "is_archived": bool(acc["is_archived"]), "sort": acc["sort"],
        "balance": balance, "balance_kgs": money.convert(balance, acc["currency"], rate), "balance_as_of": as_of,
        "credit_used": used, "credit_available": available, "text_aliases": read_aliases(acc),
        "version": acc["version"],
    }


def get(conn: sqlite3.Connection, account_id: int) -> dict:
    return common.get_or_404(conn, "accounts", account_id, "account")


def list_out(conn: sqlite3.Connection, at: str | None = None) -> list[dict]:
    return [account_out(conn, a, at) for a in common.rows(conn, "SELECT * FROM accounts ORDER BY sort, id")]


def create(conn: sqlite3.Connection, data: dict, actor: str) -> dict:
    if common.scalar(conn, "SELECT 1 FROM accounts WHERE code=?", (data["code"],)):
        raise ApiError(ErrorCode.VALIDATION_ERROR, "Счёт с таким кодом уже есть.", {"fields": {"code": "занят"}})
    if data.get("credit_limit") is not None and data["kind"] != "credit_card":
        raise common.invalid({"credit_limit": "только для кредитной карты"})
    now = timeutil.now_ts()
    row = dict(data, in_forecast=int(data["in_forecast"]), kind=str(data["kind"]), currency=str(data["currency"]),
               created_at=now, updated_at=now)
    words = row.pop("text_aliases", None)
    if words is not None:
        row["text_aliases"] = _checked_aliases(conn, words, None)
    ident = common.insert(conn, "accounts", row)
    common.audit(conn, actor, "accounts", ident, "create")
    return account_out(conn, get(conn, ident))


def patch(conn: sqlite3.Connection, account_id: int, changes: dict, actor: str) -> dict:
    acc = get(conn, account_id)
    version = changes.pop("version")
    if changes.get("text_aliases") is not None:
        changes["text_aliases"] = _checked_aliases(conn, changes["text_aliases"], account_id)
    if common.check_version(acc, version, lambda: account_out(conn, acc), changes, ("in_forecast",)):
        return account_out(conn, acc)
    # NULL допустим только у лимита и заметки
    changes = {k: v for k, v in changes.items() if v is not None or k in ("credit_limit", "note")}
    if changes.get("credit_limit") is not None and acc["kind"] != "credit_card":
        raise common.invalid({"credit_limit": "только для кредитной карты"})
    for key in ("in_forecast", "is_archived"):
        if key in changes:
            changes[key] = int(changes[key])
    common.update(conn, "accounts", account_id, changes, bump_version=True, touch=True)
    common.audit(conn, actor, "accounts", account_id, "update", common.diff_of(acc, changes))
    return account_out(conn, get(conn, account_id))


def add_snapshot(conn: sqlite3.Connection, account_id: int, data: dict, actor: str) -> dict:
    get(conn, account_id)
    ts = timeutil.normalize_ts(data["ts"]) if data.get("ts") else timeutil.now_ts()
    if ts > timeutil.now_ts():
        raise common.invalid({"ts": "остаток не может быть из будущего"})
    ident = common.insert(conn, "account_snapshots", {
        "account_id": account_id, "ts": ts, "balance": data["balance"], "source": "manual",
        "note": data.get("note"), "created_at": timeutil.now_ts()})
    common.audit(conn, actor, "account_snapshots", ident, "create", {"balance": [None, data["balance"]]})
    conn.execute("UPDATE accounts SET version = version + 1, updated_at = ? WHERE id = ?",
                 (timeutil.now_ts(), account_id))
    return account_out(conn, get(conn, account_id))
