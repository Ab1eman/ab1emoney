"""Волна 6, п. 1 — цели накоплений (contract.md §4.20). Без личных данных: пустая установка в режиме local."""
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


def send(client, method, url, body=None, status=200):
    r = client.request(method, API + url, json=body)
    assert r.status_code in (status if isinstance(status, tuple) else (status,)), f"{method} {url}: {r.status_code} {r.text}"
    return r.json() if r.content else None


def accounts(client):
    cash = send(client, "GET", "/meta")["accounts"][0]["id"]
    box = send(client, "POST", "/accounts", {"code": "box", "name": "Копилка", "kind": "savings",
                                             "currency": "KGS", "in_forecast": False}, 201)["id"]
    return cash, box


def test_goal_progress_from_savings_and_per_month(client):
    cash, box = accounts(client)
    send(client, "POST", f"/accounts/{cash}/snapshots", {"balance": 10_000_000, "ts": "2026-11-30T09:00:00+06:00"}, (200, 201))
    goal = send(client, "POST", "/goals", {"client_id": "goal-laptop-0001", "title": "Ноутбук", "amount": 6_000_000,
                                           "due_date": "2027-02-28", "start_date": "2026-12-01"}, 201)
    assert (goal["saved"], goal["remaining"], goal["percent"], goal["status"]) == (0, 6_000_000, 0, "active")
    assert goal["per_month"] == 2_000_000 and goal["days_left"] == 90 and goal["per_day"] == 66_667   # дек–фев
    send(client, "POST", "/operations", {"client_id": "save-op-00000001", "amount": -1_500_000, "type": "transfer",
                                         "account_id": cash, "counter_account_id": box,
                                         "ts": "2026-12-01T08:00:00+06:00"}, 201)
    goal = send(client, "GET", "/goals")["items"][0]
    assert (goal["saved"], goal["remaining"], goal["percent"]) == (1_500_000, 4_500_000, 25)
    assert goal["per_month"] == 1_500_000


def test_goal_by_account_balance_and_forecast_switch(client):
    cash, box = accounts(client)
    send(client, "POST", f"/accounts/{box}/snapshots", {"balance": 2_500_000, "ts": "2026-11-30T09:00:00+06:00"}, (200, 201))
    before = send(client, "GET", "/forecast")["spendable"]
    goal = send(client, "POST", "/goals", {"client_id": "goal-trip-00001", "title": "Поездка", "amount": 5_000_000,
                                           "due_date": "2026-12-31", "account_id": box, "source": "balance"}, 201)
    assert (goal["saved"], goal["per_month"]) == (2_500_000, 2_500_000)
    assert send(client, "GET", "/forecast")["spendable"] == before          # не отмечена — прогноз тот же
    goal = send(client, "PATCH", f"/goals/{goal['id']}", {"version": goal["version"], "include_in_forecast": True})
    forecast = send(client, "GET", "/forecast")
    assert forecast["goals"] == 2_500_000 and forecast["spendable"] == before - 2_500_000
    done = send(client, "PATCH", f"/goals/{goal['id']}", {"version": goal["version"], "status": "done"})
    assert done["per_month"] is None and send(client, "GET", "/forecast")["goals"] == 0
    send(client, "DELETE", f"/goals/{goal['id']}", status=204)
    assert send(client, "GET", "/goals")["items"] == []


def test_goal_validation(client):
    send(client, "POST", "/goals", {"client_id": "goal-bad-000001", "title": "x", "amount": 100, "source": "balance"},
         422)
    send(client, "POST", "/goals", {"client_id": "goal-bad-000002", "title": "x", "amount": 0}, 422)
    send(client, "POST", "/goals", {"client_id": "goal-bad-000003", "title": "x", "amount": 1, "account_id": 999},
         422)


def test_goals_are_per_budget_and_read_only_for_viewer(tmp_path):
    stand = make_stand(tmp_path)
    try:
        made = stand.ok("POST", "/goals", ALICE, stand.a, {"client_id": "goal-alice-0001", "title": "Цель Алисы",
                                                          "amount": 100_000})
        assert stand.ok("GET", "/goals", BOB, stand.b)["items"] == []
        assert stand.call("GET", "/goals", BOB, stand.a).status_code == 404
        assert stand.ok("GET", "/goals", VIEWER, stand.a)["items"][0]["title"] == "Цель Алисы"
        assert stand.call("PATCH", f"/goals/{made['id']}", VIEWER, stand.a,
                          json={"version": 1, "title": "чужое"}).status_code == 403
        assert stand.call("DELETE", f"/goals/{made['id']}", BOB, stand.b).status_code == 404   # тот же id у Боба — нет
    finally:
        stand.close()


def test_meta_announces_wave6_features(client):
    """Клиент показывает кнопки волны 6 только при этих признаках (B3)."""
    features = set(send(client, "GET", "/meta")["features"])
    assert {"goals", "split", "group_plans", "repeat_suggestions", "reminders", "backup_password",
            "monthly_report"} <= features
