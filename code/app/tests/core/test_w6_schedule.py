"""Волна 6, п. 5 — расписание напоминаний для бота (contract.md §4.24). Без личных данных. «Сегодня» — 01.12.2026."""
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


def test_today_and_tomorrow_events_by_kind(client):
    meta = send(client, "GET", "/meta")
    category = meta["groups"][0]["categories"][0]["id"]
    person = send(client, "POST", "/people", {"client_id": "sch-person-0001", "display_name": "Должник"})["id"]
    send(client, "POST", "/debts/events", {"client_id": "sch-debt-000001", "person_id": person, "kind": "lent",
                                           "amount": 500_000, "date": "2026-11-01"})
    send(client, "POST", "/promises", {"client_id": "sch-prom-000001", "person_id": person, "amount": 300_000,
                                       "due_from": "2026-11-28", "due_to": "2026-11-30"})        # просрочено
    send(client, "POST", "/incomes", {"client_id": "sch-inc-0000001", "source": "other", "title": "Зарплата",
                                      "amount": 8_000_000, "currency": "KGS", "window_from": "2026-12-02",
                                      "window_to": "2026-12-05"})                               # окно завтра
    send(client, "POST", "/incomes", {"client_id": "sch-inc-0000002", "source": "other", "title": "Проект",
                                      "amount": 100_000, "currency": "KGS", "window_from": "2026-11-25",
                                      "window_to": "2026-12-01"})                               # конец окна сегодня
    send(client, "POST", "/obligations", {"title": "Связь", "kind": "monthly", "amount": 42_000, "currency": "KGS",
                                          "day_of_month": 2, "category_id": category})          # завтра
    card = send(client, "POST", "/accounts", {"code": "card", "name": "Кредитка", "kind": "credit_card",
                                              "currency": "KGS", "credit_limit": 1_000_000})["id"]
    send(client, "POST", f"/accounts/{card}/snapshots", {"balance": -850_000, "ts": "2026-11-30T09:00:00+06:00"})
    out = send(client, "GET", "/reminders/today")
    kinds = [i["kind"] for i in out["items"]]
    assert (out["today"], out["tomorrow"]) == ("2026-12-01", "2026-12-02")
    assert kinds == ["promise", "income_start", "income_end", "obligation", "credit"], kinds
    texts = " | ".join(i["text"] for i in out["items"])
    assert "срок прошёл 30.11" in texts and "окно начинается завтра" in texts and "85%" in texts
    assert out["items"][0]["person_id"] == person and out["items"][0]["amount"] == 300_000
    off = send(client, "PATCH", "/me/reminders", {"credit": False, "promises": False, "time": "08:30"})
    assert (off["credit"], off["promises"], off["time"], off["repeat_hint"]) == (False, False, "08:30", False)
    kinds = [i["kind"] for i in send(client, "GET", "/reminders/today")["items"]]
    assert kinds == ["income_start", "income_end", "obligation"]
    assert len(send(client, "GET", "/reminders/today?all=true")["items"]) == 5
    send(client, "PATCH", "/me/reminders", {"enabled": False})
    assert send(client, "GET", "/reminders/today")["items"] == []
    send(client, "PATCH", "/me/reminders", {"time": "25:00"}, 422)


def test_reminder_targets_are_owned_budgets_only(tmp_path):
    stand = make_stand(tmp_path)
    try:
        targets = {u.tg_user_id: (s, [c.public_id for c in ctxs]) for u, s, ctxs in stand.hub.reminder_targets()}
        assert targets[ALICE][1] == [stand.a] and targets[BOB][1] == [stand.b]
        assert targets[VIEWER][1] == []                                      # viewer чужих напоминаний не получает
        assert targets[ALICE][0]["time"] == "09:00"
        stand.ok("PATCH", "/me/reminders", BOB, None, {"time": "07:15"})
        assert stand.ok("GET", "/me/reminders", ALICE)["time"] == "09:00"    # настройки у каждого свои
        assert stand.call("GET", "/reminders/today", BOB, stand.a).status_code == 404
        assert stand.call("GET", "/reminders/today", VIEWER, stand.a).status_code == 200
    finally:
        stand.close()
