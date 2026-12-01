"""Ссылка должнику на его страницу — только просмотр (п. 24, contract.md §4.16).

Токен — 32 случайных байта; в базе только его sha256, поэтому показать ссылку можно один раз, при создании.
Должнику отдаётся строго то, что собирает public_page: всё новое туда добавляется только осознанно.
"""
from __future__ import annotations

import hashlib
import re
import secrets
import sqlite3
from datetime import timedelta

from budget import timeutil
from budget.services import common, debts, people

DEFAULT_DAYS, MAX_DAYS = 30, 90
TOKEN_RE = re.compile(r"[A-Za-z0-9_-]{43}")
# должнику видно только его долг: что брал, что вернул и что ему простили. «Мой долг» (я брал у него) — нет
PUBLIC_KINDS = {"lent": 1, "repaid": -1, "forgiven": -1}


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


# ------------------------------------------------------------------ владелец
def _out(row: dict, token: str | None = None) -> dict:
    return {"id": row["id"], "token": token, "path": f"s/{token}" if token else None, "note": row["note"],
            "created_at": row["created_at"], "expires_at": row["expires_at"],
            "last_viewed_at": row["last_opened_at"], "views": row["views"]}


def new_token() -> str:
    return secrets.token_urlsafe(32)


def create(conn: sqlite3.Connection, person_id: int, days: int, note: str | None, actor: str,
           token: str | None = None) -> dict:
    """token — заранее созданный (маршрут сначала записывает его хэш в core.share_routes, accounts.md §3.5)."""
    person = people.get(conn, person_id)
    if person["is_archived"]:
        raise common.invalid({"person_id": "человек в архиве"})
    token = token or new_token()
    created = timeutil.now()
    ident = common.insert(conn, "share_links", {
        "person_id": person_id, "token_hash": token_hash(token), "note": note,
        "created_at": timeutil.to_ts(created), "expires_at": timeutil.to_ts(created + timedelta(days=days))})
    common.audit(conn, actor, "share_links", ident, "create", {"days": [None, days]})
    return _out(common.get_or_404(conn, "share_links", ident, "share_link"), token)


def active(conn: sqlite3.Connection, person_id: int) -> list[dict]:
    people.get(conn, person_id)
    rows = common.rows(conn, "SELECT * FROM share_links WHERE person_id=? AND revoked_at IS NULL AND expires_at>? "
                             "ORDER BY id DESC", (person_id, timeutil.now_ts()))
    return [_out(r) for r in rows]


def revoke(conn: sqlite3.Connection, ident: int, actor: str) -> None:
    """Повторный отзыв — не ошибка (очередь клиента может прислать его дважды)."""
    row = common.get_or_404(conn, "share_links", ident, "share_link")
    if not row["revoked_at"]:
        common.update(conn, "share_links", ident, {"revoked_at": timeutil.now_ts()})
        common.audit(conn, actor, "share_links", ident, "delete")


# ------------------------------------------------------------------ должник
def find(conn: sqlite3.Connection, token: str) -> dict | None:
    """Действующая ссылка по токену. Неизвестная, отозванная, просроченная, на человека в архиве — None."""
    if not TOKEN_RE.fullmatch(token):
        return None
    return common.row(conn, "SELECT l.* FROM share_links l JOIN people p ON p.id=l.person_id WHERE l.token_hash=? "
                            "AND l.revoked_at IS NULL AND l.expires_at>? AND p.is_archived=0",
                      (token_hash(token), timeutil.now_ts()))


def mark_opened(conn: sqlite3.Connection, ident: int) -> None:
    conn.execute("UPDATE share_links SET views=views+1, last_opened_at=? WHERE id=?", (timeutil.now_ts(), ident))


def _promise(p: dict, owed_now: int) -> dict:
    """Без текста и без привязки к доходам: там слова владельца о его деньгах."""
    return {"amount": p["amount"] if p["amount"] is not None else max(owed_now, 0),
            "date_from": p["due_from"], "date_to": p["due_to"], "status": p["status"]}


def public_page(conn: sqlite3.Connection, link: dict) -> dict:
    """SharedPageOut — всё, что видит должник."""
    person = people.get(conn, link["person_id"])
    stats, rating, promise_rows = debts.person_summary(conn, person["id"])
    owed_now = debts.owed(conn, person["id"])[0]
    if abs(owed_now) < debts.DUST:
        owed_now = 0
    running, events, totals = 0, [], dict.fromkeys(PUBLIC_KINDS, 0)
    for e in debts.events_of(conn, person["id"]):
        if e["kind"] not in PUBLIC_KINDS:
            continue
        running += PUBLIC_KINDS[e["kind"]] * e["amount"]
        totals[e["kind"]] += e["amount"]
        events.append({"date": e["date"], "kind": e["kind"], "amount": e["amount"], "balance_after": running})

    shown = [p for p in promise_rows if p["status"] != "cancelled"]       # отменённые владельцем не показываем
    shown.sort(key=lambda p: (p["due_from"] or p["due_to"] or p["created_at"][:10], p["id"]), reverse=True)
    waiting = sorted((p for p in shown if p["status"] == "open"),
                     key=lambda p: (p["due_from"] or p["due_to"] or "9999", p["id"]))
    reliability = None
    if rating["score"] is not None:
        closed = [p for p in promise_rows if p["status"] in ("kept", "partial", "broken")]
        days = stats["avg_repay_days"]
        reliability = {"score": rating["score"], "label": rating["label"],
                       "on_time_share": round(sum(p["status"] == "kept" for p in closed) / len(closed), 3)
                       if closed else None,
                       "avg_days": None if days is None else round(days)}
    return {"name": person["display_name"], "owed_now": owed_now, "as_of": timeutil.now_ts(),
            "expires_at": link["expires_at"],
            "promise": _promise(waiting[0], owed_now) if waiting else None,
            "promises": [_promise(p, owed_now) for p in shown],
            "reliability": reliability,
            "totals": {"lent": totals["lent"], "repaid": totals["repaid"], "forgiven": totals["forgiven"]},
            "events": events}
