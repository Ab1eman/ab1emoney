"""Волна 6, п. 2 — разделить счёт (contract.md §4.21). Без личных данных: пустая установка в режиме local."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from accounts_support import ALICE, BOB, VIEWER, make_stand
from budget.api.app import create_app
from corelib import make_config

API = "/api/v1"


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(make_config(tmp_path))) as c:
        yield c


def send(client, method, url, body=None, status=(200, 201)):
    r = client.request(method, API + url, json=body)
    assert r.status_code in (status if isinstance(status, tuple) else (status,)), f"{url}: {r.status_code} {r.text}"
    return r.json() if r.content else None


@pytest.fixture
def base(client):
    meta = send(client, "GET", "/meta")
    cash = meta["accounts"][0]["id"]
    category = next(c["id"] for g in meta["groups"] if g["kind"] == "expense" for c in g["categories"])
    people = [send(client, "POST", "/people", {"client_id": f"split-person-{i:04d}", "display_name": f"Друг {i}"})["id"]
              for i in range(2)]
    return {"cash": cash, "category": category, "people": people}


def test_equal_split_makes_my_expense_and_debts_in_one_go(client, base):
    a, b = base["people"]
    body = {"client_id": "split-dinner-0001", "amount": 100_000, "account_id": base["cash"],
            "category_id": base["category"], "merchant": "Кафе", "parts": [{"person_id": a}, {"person_id": b,
                                                                                          "kind": "for_other"}]}
    out = send(client, "POST", "/operations/split", body, 201)
    assert out["my_share"] == 33_334 and [s["amount"] for s in out["shares"]] == [33_334, 33_333, 33_333]
    assert [s["kind"] for s in out["shares"]] == ["me", "loan", "for_other"]
    types = {o["type"]: o["amount"] for o in out["operations"]}
    assert types == {"expense": -33_334, "loan_out": -33_333, "for_other": -33_333}
    assert len(out["debt_events"]) == 1 and out["debt_events"][0]["amount"] == 33_333
    assert sum(o["amount"] for o in out["operations"]) == -100_000            # со счёта ушло ровно 1 000 сом
    owed = {p["person_id"]: p["owed_to_me"] for p in send(client, "GET", "/debts")["people"]}
    assert owed[a] == 33_333 and owed.get(b, 0) == 0
    again = client.post(API + "/operations/split", json=body)
    assert again.status_code == 200 and again.headers.get("Idempotent-Replay") == "true"
    assert len(send(client, "GET", "/operations?limit=50")["items"]) == 3


def test_custom_shares_and_everything_on_others(client, base):
    a, b = base["people"]
    custom = {"client_id": "split-custom-0001", "amount": 90_000, "category_id": base["category"], "mode": "custom",
              "parts": [{"person_id": a, "amount": 50_000}, {"person_id": b, "amount": 10_000}]}
    out = send(client, "POST", "/operations/split", custom, 201)
    assert out["my_share"] == 30_000
    none_mine = {"client_id": "split-others-0001", "amount": 10_001, "include_me": False,
                 "parts": [{"person_id": a}, {"person_id": b}]}
    out = send(client, "POST", "/operations/split", none_mine, 201)
    assert out["my_share"] == 0 and [s["amount"] for s in out["shares"]] == [5_001, 5_000]


@pytest.mark.parametrize("bad", [
    {"mode": "custom", "parts": [{"person_id": 1, "amount": 200_000}]},           # доли больше траты
    {"mode": "custom", "parts": [{"person_id": 1}]},                              # без суммы
    {"parts": [{"person_id": 1}, {"person_id": 1}]},                              # человек дважды
    {"parts": [{"person_id": 999}]},                                              # нет такого
    {"category_id": None, "parts": [{"person_id": 1}]},                           # моя доля без категории
])
def test_bad_split_changes_nothing(client, base, bad):
    body = {"client_id": "split-bad-000001", "amount": 100_000, "category_id": base["category"], **bad}
    send(client, "POST", "/operations/split", body, 422)
    assert send(client, "GET", "/operations?limit=5")["items"] == []


def test_split_is_per_budget_and_not_for_viewer(tmp_path):
    stand = make_stand(tmp_path)
    try:
        ids = stand.ids["A"]
        body = {"client_id": "split-iso-000001", "amount": 2000, "category_id": ids["category"],
                "parts": [{"person_id": ids["person"]}]}
        assert stand.call("POST", "/operations/split", VIEWER, stand.a, json=body).status_code == 403
        assert stand.call("POST", "/operations/split", BOB, stand.a, json=body).status_code == 404
        assert stand.call("POST", "/operations/split", ALICE, stand.a, json=body).status_code == 201
        bob_ops = stand.ok("GET", "/operations?limit=50", BOB, stand.b)["items"]
        assert all("split-iso" not in (o.get("client_id") or "") for o in bob_ops) and len(bob_ops) == 1
    finally:
        stand.close()
