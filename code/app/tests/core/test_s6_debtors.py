"""«На руках»: все, кто должен, — и без обещания; в сумму входят только отмеченные (2026-12-24)."""
from __future__ import annotations

import pytest

from test_s3_credit_own import get, send


@pytest.fixture
def debtor(client):
    p = send(client, "POST", "/people", {"client_id": "s6-person-1", "display_name": "Тестов Тест"}, 201)
    send(client, "POST", "/debts/events", {"client_id": "s6-loan-0001", "person_id": p["id"], "kind": "lent",
                                          "date": "2026-11-20", "amount": 700_000}, 201)
    return p


def line(f, pid):
    return [x for x in f["returns"]["items"] if x["ref"] == {"entity": "person", "id": pid}]


def now(client):
    return get(client, "/forecast")


def test_debtor_without_promise_is_listed_but_not_counted(client, debtor):
    f = now(client)
    row = line(f, debtor["id"])
    assert len(row) == 1 and row[0]["amount_kgs"] == 700_000 and row[0]["included"] is False
    assert f["returns"]["total"] == sum(x["amount_kgs"] for x in f["returns"]["items"] if x["included"])


def test_flag_adds_the_debt_to_on_hand_and_old_version_does_not_conflict(client, debtor):
    before = now(client)["on_hand_a"]
    body = {"version": debtor["version"], "in_forecast": True}
    assert send(client, "PATCH", f"/people/{debtor['id']}", body)["in_forecast"] is True
    assert now(client)["on_hand_a"] == before + 700_000
    send(client, "PATCH", f"/people/{debtor['id']}", {**body, "in_forecast": False})     # та же старая версия
    assert now(client)["on_hand_a"] == before


def test_promise_and_the_rest_never_exceed_the_debt(client, debtor):
    send(client, "POST", "/promises", {"client_id": "s6-promise-1", "person_id": debtor["id"], "trigger": "soon",
                                       "amount": 200_000}, 201)
    f = now(client)
    assert line(f, debtor["id"])[0]["amount_kgs"] == 500_000
    names = [x for x in f["returns"]["items"] if x["title"].startswith("Тестов Тест")]
    assert sum(x["amount_kgs"] for x in names) == 700_000


def test_past_month_has_no_todays_debts(client, debtor):
    assert not line(get(client, "/forecast?month=2026-11"), debtor["id"])


def test_repaid_debt_disappears(client, debtor):
    send(client, "POST", "/debts/events", {"client_id": "s6-back-0001", "person_id": debtor["id"], "kind": "repaid",
                                          "date": "2026-11-25", "amount": 700_000}, 201)
    assert not line(now(client), debtor["id"])
