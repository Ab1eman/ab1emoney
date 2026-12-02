"""Волна 6, п. 4 — «как вчера» (contract.md §4.23). Без личных данных."""
from __future__ import annotations

from datetime import date, timedelta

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


def add(client, n, day, time, merchant, amount, category):
    send(client, "POST", "/operations", {"client_id": f"rep-op-{n:08d}", "amount": -amount, "type": "expense",
                                         "category_id": category, "merchant": merchant, "ts": f"{day}T{time}:00+06:00"})


def test_habit_at_this_time_is_suggested_and_hidden_once_done(client):
    category = send(client, "GET", "/meta")["groups"][0]["categories"][0]["id"]
    weekdays = [d for d in (date(2026, 11, 30) - timedelta(days=i) for i in range(1, 25)) if d.isoweekday() <= 5]
    for i, d in enumerate(weekdays[:4]):                                  # кофе в будни около 9:00
        add(client, i, d.isoformat(), "08:50", "Кофейня", 15000 if i else 16000, category)
    for i, d in enumerate(weekdays[:2]):                                  # только 2 раза — не привычка
        add(client, 100 + i, d.isoformat(), "09:10", "Пекарня", 9000, category)
    add(client, 200, weekdays[4].isoformat(), "19:00", "Кофейня", 15000, category)   # вечером — не то время
    at = "2026-12-01T09:00:00+06:00"                                       # вторник
    items = send(client, "GET", f"/suggestions/repeat?at={at.replace('+', '%2B')}")["items"]
    assert [(i["merchant"], i["amount"], i["times"], i["usual_time"]) for i in items] == [("Кофейня", 15000, 4,
                                                                                         "08:50")]
    assert items[0]["operation"] == {"type": "expense", "amount": -15000, "account_id": items[0]["account_id"],
                                     "category_id": category, "merchant": "Кофейня"}
    saturday = "2026-12-05T09:00:00+06:00"
    assert send(client, "GET", f"/suggestions/repeat?at={saturday.replace('+', '%2B')}")["items"] == []
    add(client, 300, "2026-12-01", "08:40", "кофейня", 15000, category)    # сегодня уже было
    assert send(client, "GET", f"/suggestions/repeat?at={at.replace('+', '%2B')}")["items"] == []
    send(client, "GET", "/suggestions/repeat?at=вчера", status=422)


def test_suggestions_are_per_budget(tmp_path):
    stand = make_stand(tmp_path)
    try:
        assert stand.call("GET", "/suggestions/repeat", BOB, stand.a).status_code == 404
        assert stand.call("GET", "/suggestions/repeat", VIEWER, stand.a).status_code == 403   # подсказка для ввода — write
        assert stand.call("GET", "/suggestions/repeat", ALICE, stand.a).status_code == 200
    finally:
        stand.close()
