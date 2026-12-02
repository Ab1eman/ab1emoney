"""Разделить счёт (волна 6, п. 2; contract.md §4.21).

Одна трата (заплатил я) делится на участников — людей бюджета. Доли равные или свои. Моя доля — расход
(с категорией), доля человека — «Займ выдан» (появляется долг человека) или «За другого». Всё — обычные
операции через operations.create в одной транзакции (её открывает api.write), у каждой свой audit_log.
client_id частей — `<client_id>:me` и `<client_id>:p<n>`: повтор запроса ничего не задвоит.
Комиссии нет: это оплата покупки, а не перевод человеку.
"""
from __future__ import annotations

import sqlite3

from budget.services import common, operations

MAX_PARTS = 20
KIND_TYPE = {"loan": "loan_out", "for_other": "for_other"}


def shares(total: int, parts: list[dict], mode: str, include_me: bool) -> tuple[int, list[int]]:
    """→ (моя доля, доли участников) в минорных единицах. Остаток от деления — мне (иначе первому)."""
    if mode == "equal":
        n = len(parts) + (1 if include_me else 0)
        each = total // n
        rest = total - each * n
        amounts = [each] * len(parts)
        mine = each + rest if include_me else 0
        if not include_me:
            amounts[0] += rest
        return mine, amounts
    if any(p.get("amount") is None for p in parts):
        raise common.invalid({"parts": "для своих долей нужна сумма у каждого участника"})
    amounts = [int(p["amount"]) for p in parts]
    mine = total - sum(amounts)
    if mine < 0 or (not include_me and mine != 0):
        raise common.invalid({"parts": "сумма долей не сходится с суммой траты"})
    return mine, amounts


def split(conn: sqlite3.Connection, data: dict, actor: str) -> tuple[dict, bool]:
    key = data["client_id"]
    parts = data["parts"]
    if not 1 <= len(parts) <= MAX_PARTS:
        raise common.invalid({"parts": f"от 1 до {MAX_PARTS} участников"})
    people = [p["person_id"] for p in parts]
    if len(set(people)) != len(people):
        raise common.invalid({"parts": "человек повторяется"})
    for i, pid in enumerate(people):
        person = common.require_ref(conn, "people", pid, f"parts.{i}.person_id")
        if person["is_archived"]:
            raise common.invalid({f"parts.{i}.person_id": "человек в архиве"})
    if data["amount"] <= 0:
        raise common.invalid({"amount": "сумма траты больше нуля"})
    mine, amounts = shares(int(data["amount"]), parts, data.get("mode", "equal"), data.get("include_me", True))
    if any(a <= 0 for a in amounts):
        raise common.invalid({"parts": "у каждого участника доля больше нуля"})
    if mine > 0 and data.get("category_id") is None:
        raise common.invalid({"category_id": "категория моей доли"})

    base = {"ts": data.get("ts"), "account_id": data.get("account_id"), "merchant": data.get("merchant"),
            "fee": 0, "source": "manual"}
    note = data.get("comment")
    made, replay = [], False
    if mine > 0:
        out, again = operations.create(conn, {**base, "client_id": f"{key}:me", "amount": -mine, "type": "expense",
                                              "category_id": data["category_id"], "comment": note}, actor)
        made.append(("me", None, mine, out))
        replay = replay or again
    for i, (part, amount) in enumerate(zip(parts, amounts)):
        kind = part.get("kind", "loan")
        body = {**base, "client_id": f"{key}:p{i}", "amount": -amount, "type": KIND_TYPE[kind],
                "person_id": part["person_id"], "comment": note}
        if kind == "loan":
            body["fee_to_debt"] = False
        out, again = operations.create(conn, body, actor)
        made.append((kind, part["person_id"], amount, out))
        replay = replay or again
    result = {"total": int(data["amount"]), "my_share": mine,
              "shares": [{"kind": kind, "person_id": pid, "amount": amount, "operation_id": out["operation"]["id"],
                          "debt_event_id": out["debt_event"]["id"] if out.get("debt_event") else None}
                         for kind, pid, amount, out in made],
              "operations": [out["operation"] for *_, out in made],
              "debt_events": [out["debt_event"] for *_, out in made if out.get("debt_event")]}
    return result, replay
