"""Возврат долга по ссылке: QR владельца и «Я перевёл» должника (contract.md §4.28).

Банк частному лицу об оплате не сообщает, поэтому слова должника долг не меняют: бот спрашивает владельца,
и только его «Да» создаёт обычный возврат займа.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import timedelta

from budget import timeutil
from budget.errors import ApiError, ErrorCode
from budget.services import common, debts, elqr, operations, settings

KEY = "pay_qr"                       # не в settings.DEFAULTS: реквизиты не попадают в /settings и /meta
EMPTY = {"enabled": False, "link": None, "account_id": None}
CLAIMS_PER_DAY = 3
REJECTED_DAYS = 7                    # сколько дней должник видит «перевод не нашли»


# ------------------------------------------------------------------ настройка владельца
def _stored(conn: sqlite3.Connection) -> dict:
    raw = common.scalar(conn, "SELECT value FROM settings WHERE key=?", (KEY,))
    return EMPTY | (json.loads(raw) if raw else {})


def state(conn: sqlite3.Connection) -> dict:
    """Самой ссылки здесь нет: в ней номер телефона."""
    s = _stored(conn)
    to = elqr.recipient(s["link"]) if s["link"] else {"name": None, "last4": None}
    return {"enabled": s["enabled"], "qr_set": bool(s["link"]), "recipient": to["name"], "last4": to["last4"],
            "account_id": s["account_id"]}


def save(conn: sqlite3.Connection, changes: dict, actor: str) -> dict:
    s = _stored(conn)
    if "link" in changes:
        if changes["link"]:
            try:
                s["link"] = elqr.check(changes["link"])
            except elqr.BadQr as exc:
                raise common.invalid({"link": str(exc)}) from None
        else:
            s.update(link=None, enabled=False)
    if "account_id" in changes:
        account = common.require_ref(conn, "accounts", changes["account_id"], "account_id")
        if account and (account["is_archived"] or account["currency"] != "KGS"):
            raise common.invalid({"account_id": "нужен действующий счёт в сомах"})
        s["account_id"] = changes["account_id"]
    if changes.get("enabled") is not None:
        s["enabled"] = changes["enabled"]
    if s["enabled"] and not s["link"]:
        raise common.invalid({"enabled": "сначала добавь QR"})
    settings.put(conn, KEY, s)
    common.audit(conn, actor, "settings", 0, "update", {"pay_qr": "изменён" if s["link"] else "удалён"})
    return state(conn)


# ------------------------------------------------------------------ страница должника
def _recorded(conn: sqlite3.Connection, claim: dict) -> dict | None:
    """Возврат на ту же сумму, который владелец уже записал сам (руками или из выписки)."""
    return common.row(
        conn, "SELECT id, day FROM operations o WHERE o.person_id=? AND o.type='loan_back' AND o.deleted_at IS NULL "
              "AND o.is_fee=0 AND o.amount_kgs=? AND o.day>=? AND NOT EXISTS (SELECT 1 FROM pay_claims c "
              "WHERE c.operation_id=o.id AND c.id<>?) ORDER BY o.ts, o.id LIMIT 1",
        (claim["person_id"], claim["amount"], claim["created_at"][:10], claim["id"]))


def _shown(conn: sqlite3.Connection, person_id: int) -> dict | None:
    """Последняя отметка, пока она что-то значит для должника."""
    claim = common.row(conn, "SELECT * FROM pay_claims WHERE person_id=? ORDER BY id DESC LIMIT 1", (person_id,))
    if not claim or claim["status"] == "confirmed":
        return None
    if claim["status"] == "pending":
        return None if _recorded(conn, claim) else claim
    since = timeutil.to_ts(timeutil.now() - timedelta(days=REJECTED_DAYS))
    return claim if claim["decided_at"] > since else None


def for_debtor(conn: sqlite3.Connection, person_id: int, owed_now: int) -> dict | None:
    s = _stored(conn)
    if not s["enabled"] or not s["link"] or owed_now <= 0:
        return None
    claim = _shown(conn, person_id)
    return {"link": elqr.with_amount(s["link"], owed_now),
            "claim": {"amount": claim["amount"], "date": claim["created_at"][:10], "status": claim["status"]}
            if claim else None}


def claim(conn: sqlite3.Connection, link: dict, amount: int) -> None:
    """«Я перевёл». Повторное нажатие, пока владелец не ответил, ничего не добавляет."""
    person_id = link["person_id"]
    owed_now = debts.owed(conn, person_id)[0]
    if link["space_id"] or for_debtor(conn, person_id, owed_now) is None:
        raise ApiError(ErrorCode.SHARE_NOT_FOUND, "Ссылка недействительна.")
    if not 0 < amount <= owed_now:
        raise common.invalid({"amount": "сумма — от 0,01 до остатка долга"})
    shown = _shown(conn, person_id)
    if shown and shown["status"] == "pending":
        return
    day_ago = timeutil.to_ts(timeutil.now() - timedelta(days=1))
    if common.scalar(conn, "SELECT COUNT(*) FROM pay_claims WHERE person_id=? AND created_at>?",
                     (person_id, day_ago)) >= CLAIMS_PER_DAY:
        raise ApiError(ErrorCode.RATE_LIMITED, "Слишком много отметок за день. Напишите отправителю ссылки.")
    common.insert(conn, "pay_claims", {"person_id": person_id, "link_id": link["id"], "amount": amount,
                                       "created_at": timeutil.now_ts()})


# ------------------------------------------------------------------ ответ владельца
def waiting(conn: sqlite3.Connection) -> list[dict]:
    """О чём бот ещё не спросил."""
    found = common.rows(conn, "SELECT c.*, p.display_name FROM pay_claims c JOIN people p ON p.id=c.person_id "
                              "WHERE c.status='pending' AND c.notified_at IS NULL ORDER BY c.id")
    return [c for c in found if not _recorded(conn, c)]


def mark_notified(conn: sqlite3.Connection, ident: int) -> None:
    common.update(conn, "pay_claims", ident, {"notified_at": timeutil.now_ts()})


def _decide(conn: sqlite3.Connection, ident: int, status: str, operation_id: int | None = None) -> None:
    common.update(conn, "pay_claims", ident, {"status": status, "decided_at": timeutil.now_ts(),
                                              "operation_id": operation_id})


def _open(conn: sqlite3.Connection, ident: int) -> dict:
    found = common.get_or_404(conn, "pay_claims", ident, "pay_claim")
    if found["status"] != "pending":
        raise ApiError(ErrorCode.VALIDATION_ERROR, "На этот вопрос ты уже ответил.")
    return found


def reject(conn: sqlite3.Connection, ident: int) -> None:
    _open(conn, ident)
    _decide(conn, ident, "rejected")


def confirm(conn: sqlite3.Connection, ident: int, actor: str) -> tuple[bool, str]:
    """→ (создали ли возврат, название счёта). Уже записанный владельцем возврат второй раз не создаём."""
    found = _open(conn, ident)
    recorded = _recorded(conn, found)
    if recorded:
        _decide(conn, ident, "confirmed", recorded["id"])
        return False, ""
    account_id = _stored(conn)["account_id"] or settings.get(conn, "default_account_id")
    account = common.get_or_404(conn, "accounts", account_id, "account")
    made, _ = operations.create(conn, {
        "client_id": f"pay:claim:{ident}", "ts": found["created_at"], "account_id": account_id,
        "amount": found["amount"], "currency": "KGS", "type": "loan_back", "person_id": found["person_id"],
        "source": "bot"}, actor)
    _decide(conn, ident, "confirmed", made["operation"]["id"])
    return True, account["name"]
