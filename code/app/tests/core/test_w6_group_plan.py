"""Волна 6, п. 3 — бюджет по группам «план против факта» (contract.md §4.22). Без личных данных."""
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


def spend(client, category, amount, ts, n):
    return send(client, "POST", "/operations", {"client_id": f"gp-op-{n:010d}", "amount": -amount, "type": "expense",
                                                "category_id": category, "ts": ts})


def test_plan_fact_left_and_soft_warnings(client):
    meta = send(client, "GET", "/meta")
    group = next(g for g in meta["groups"] if g["kind"] == "expense")
    category = group["categories"][0]["id"]
    plan = send(client, "PUT", "/group-plan/2026-12", {"items": [{"group_id": group["id"], "amount": 1_000_000}]})
    item = next(i for i in plan["items"] if i["group_id"] == group["id"])
    assert (item["planned"], item["spent"], item["left"], item["state"]) == (1_000_000, 0, 1_000_000, "ok")
    out = spend(client, category, 850_000, "2026-12-01T08:00:00+06:00", 1)
    assert any(w["code"] == "group_plan" and "85%" in w["text"] for w in out["warnings"])
    out = spend(client, category, 200_000, "2026-12-01T08:30:00+06:00", 2)
    assert any(w["code"] == "group_plan" and "превышен" in w["text"] for w in out["warnings"])   # мягко: записано
    item = next(i for i in send(client, "GET", "/group-plan?month=2026-12")["items"] if i["group_id"] == group["id"])
    assert (item["spent"], item["left"], item["pct"], item["state"]) == (1_050_000, -50_000, 105, "over")
    other = next(g for g in meta["groups"] if g["kind"] == "expense" and g["id"] != group["id"])
    spend(client, other["categories"][0]["id"], 30_000, "2026-12-01T09:00:00+06:00", 3)
    status = send(client, "GET", "/group-plan?month=2026-12")
    assert status["unplanned_spent"] == 30_000 and status["total_planned"] == 1_000_000
    plan = send(client, "PUT", "/group-plan/2026-12", {"items": [{"group_id": group["id"], "amount": None}]})
    assert plan["total_planned"] == 0


def test_copy_previous_takes_plan_else_fact(client):
    meta = send(client, "GET", "/meta")
    groups = [g for g in meta["groups"] if g["kind"] == "expense"][:2]
    spend(client, groups[0]["categories"][0]["id"], 123_456, "2026-11-10T10:00:00+06:00", 10)
    made = send(client, "POST", "/group-plan/2026-12/copy-previous")               # плана нет — факт, округлённый
    assert {i["group_id"]: i["planned"] for i in made["items"] if i["planned"]} == {groups[0]["id"]: 130_000}
    send(client, "PUT", "/group-plan/2027-01", {"items": [{"group_id": groups[1]["id"], "amount": 5_000}]})
    copied = send(client, "POST", "/group-plan/2027-02/copy-previous")
    assert {i["group_id"]: i["planned"] for i in copied["items"] if i["planned"]} == {groups[1]["id"]: 5_000}
    send(client, "PUT", "/group-plan/2026-12", {"items": [{"group_id": 999, "amount": 1}]}, 422)
    income = next(g for g in meta["groups"] if g["kind"] == "income")
    send(client, "PUT", "/group-plan/2026-12", {"items": [{"group_id": income["id"], "amount": 1}]}, 422)
    send(client, "GET", "/group-plan?month=2026-13", status=422)


def test_group_plan_is_per_budget_and_not_for_viewer(tmp_path):
    stand = make_stand(tmp_path)
    try:
        group = stand.ok("GET", "/meta", ALICE, stand.a)["groups"][0]["id"]
        body = {"items": [{"group_id": group, "amount": 777_700}]}
        assert stand.call("PUT", "/group-plan/2026-12", VIEWER, stand.a, json=body).status_code == 403
        assert stand.call("PUT", "/group-plan/2026-12", BOB, stand.a, json=body).status_code == 404
        stand.ok("PUT", "/group-plan/2026-12", ALICE, stand.a, body)
        assert "777700" in stand.call("GET", "/group-plan?month=2026-12", VIEWER, stand.a).text
        assert "777700" not in stand.call("GET", "/group-plan?month=2026-12", BOB, stand.b).text
    finally:
        stand.close()
