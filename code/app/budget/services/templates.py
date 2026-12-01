"""Шаблоны быстрого ввода (contract.md §4.8): кнопка «Куликовский 290»."""
from __future__ import annotations

import sqlite3

from budget import timeutil
from budget.services import common, operations

PLUS_TYPES = ("income", "loan_back", "inflow")
KEYS = ("id", "title", "type", "amount", "currency", "account_id", "category_id", "person_id", "merchant", "comment",
        "sort", "use_count", "last_used_at")


def template_out(t: dict) -> dict:
    return {k: t[k] for k in KEYS}


def list_out(conn: sqlite3.Connection) -> list[dict]:
    return [template_out(t) for t in common.rows(
        conn, "SELECT * FROM templates WHERE is_archived=0 ORDER BY sort, use_count DESC, id")]


def _get(conn: sqlite3.Connection, ident: int) -> dict:
    t = common.get_or_404(conn, "templates", ident, "template")
    if t["is_archived"]:
        raise common.not_found("template", ident)
    return t


def _prepare(conn: sqlite3.Connection, data: dict) -> dict:
    data = dict(data, type=str(data["type"]), currency=str(data["currency"]))
    if not data["title"].strip():
        raise common.invalid({"title": "нужно название"})
    if data["type"] == "found":
        raise common.invalid({"type": "для «Найдено» кнопки-шаблоны не нужны"})
    if data.get("amount") == 0:
        raise common.invalid({"amount": "не может быть 0"})
    if data.get("amount") is not None:
        data["amount"] = abs(data["amount"])      # знак даёт тип операции
    common.require_ref(conn, "accounts", data.get("account_id"), "account_id")
    common.require_ref(conn, "categories", data.get("category_id"), "category_id")
    common.require_ref(conn, "people", data.get("person_id"), "person_id")
    return data


def create(conn: sqlite3.Connection, data: dict, actor: str) -> dict:
    data = _prepare(conn, data)
    now = timeutil.now_ts()
    ident = common.insert(conn, "templates", dict(data, created_at=now, updated_at=now))
    common.audit(conn, actor, "templates", ident, "create")
    return template_out(_get(conn, ident))


def replace(conn: sqlite3.Connection, ident: int, data: dict, actor: str) -> dict:
    old = _get(conn, ident)
    data = _prepare(conn, data)
    common.update(conn, "templates", ident, data, touch=True)
    common.audit(conn, actor, "templates", ident, "update", common.diff_of(old, data))
    return template_out(_get(conn, ident))


def archive(conn: sqlite3.Connection, ident: int, actor: str) -> None:
    _get(conn, ident)
    common.update(conn, "templates", ident, {"is_archived": 1}, touch=True)
    common.audit(conn, actor, "templates", ident, "delete")


def use(conn: sqlite3.Connection, ident: int, data: dict, actor: str) -> tuple[dict, bool]:
    t = _get(conn, ident)
    amount = data.get("amount") if data.get("amount") is not None else t["amount"]
    if not amount:
        raise common.invalid({"amount": "в шаблоне нет суммы — напиши её"})
    signed = abs(amount) if t["type"] in PLUS_TYPES else -abs(amount)
    account_id = data.get("account_id") or t["account_id"]
    result, replayed = operations.create(conn, {
        "client_id": data["client_id"], "ts": data.get("ts"), "account_id": account_id, "amount": signed,
        "currency": t["currency"],      # счёт в другой валюте — ядро пересчитает по курсу дня
        "type": t["type"], "category_id": t["category_id"], "person_id": t["person_id"], "merchant": t["merchant"],
        "comment": data.get("comment") if data.get("comment") is not None else t["comment"], "one_off": False,
        "fee": None, "fee_to_debt": None, "counter_account_id": None, "counter_amount": None,
        "source": "bot" if actor == "bot" else "template"}, actor)
    if not replayed:
        conn.execute("UPDATE templates SET use_count=use_count+1, last_used_at=? WHERE id=?", (timeutil.now_ts(), ident))
    return result, replayed
