"""S1 (2026-12-07): «Отложено» на «На руках» — вся копилка, «из них в месяце», галочка «в общей сумме».

Владелец держит все счета вне прогноза (решение 9). Галочка `forecast_include_savings` добавляет в (а) остаток
копилок вне прогноза на начало месяца; деньги, пришедшие в месяце, уже сидят в доходах — второй раз не входят.
"""
from __future__ import annotations

import uuid

API = "/api/v1"


def get(client, url):
    response = client.get(API + url)
    assert response.status_code == 200, f"{url}: {response.text}"
    return response.json()


def send(client, method, url, body=None, status=200):
    response = client.request(method, API + url, json=body)
    assert response.status_code == status, f"{method} {url}: {response.status_code} {response.text}"
    return response.json() if response.content else None


def fc(client, month="2026-12"):
    return get(client, f"/forecast?month={month}")


def blocks_sum(f):
    return (f["balances"]["total"] + f["incomes"]["total"] + f["returns"]["total"] - f["obligations"]["total"]
            - f["credit_payoff"]["total"] - f["purchases"]["total"])


def all_out_of_forecast(db):
    """Как у владельца: все счета выключены из прогноза."""
    with db.write() as conn:
        conn.execute("UPDATE accounts SET in_forecast=0")


def piggy(f):
    """Единственная копилка seed (вид crypto, в $)."""
    return f["savings"]["items"][0]


def income_category(client) -> int:
    meta = get(client, "/meta")
    return next(g for g in meta["groups"] if g["code"] == "income")["categories"][0]["id"]


def piggy_id(client) -> int:
    return next(a["id"] for a in get(client, "/accounts")["items"] if a["kind"] == "crypto")


def test_savings_block_shows_whole_piggy_bank_even_out_of_forecast(client, db):
    all_out_of_forecast(db)
    f = fc(client)
    sv = f["savings"]
    assert sv["items"], "копилка должна быть видна"
    assert sv["total_kgs"] == sum(it["balance_kgs"] for it in sv["items"])
    assert sv["month_start_kgs"] == sum(it["month_start_kgs"] for it in sv["items"])
    assert sv["this_month_kgs"] == sv["total_kgs"] - sv["month_start_kgs"]
    assert len(sv["items"]) == 1 and piggy(f)["currency"] == "USD" and piggy(f)["in_forecast"] is False
    assert sv["included"] is False
    assert f["on_hand_a"] == blocks_sum(f)               # галочка выключена — (а) прежнее


def test_checkbox_adds_savings_before_the_month_only(client, db):
    all_out_of_forecast(db)
    before = fc(client)
    send(client, "PATCH", "/settings", {"forecast_include_savings": True})
    assert get(client, "/settings")["forecast_include_savings"] is True
    after = fc(client)
    sv = after["savings"]
    assert sv["included"] is True
    assert sv["added_kgs"] == sum(max(it["month_start_kgs"], 0) for it in sv["items"] if not it["in_forecast"])
    assert after["on_hand_a"] == before["on_hand_a"] + sv["added_kgs"]
    assert after["spendable"] == before["spendable"] + sv["added_kgs"]
    assert after["on_hand_b"] == before["on_hand_b"] + sv["added_kgs"]
    send(client, "PATCH", "/settings", {"forecast_include_savings": False})
    assert fc(client)["on_hand_a"] == before["on_hand_a"]


def test_money_arriving_this_month_is_shown_but_not_added_twice(client, db):
    all_out_of_forecast(db)
    send(client, "PATCH", "/settings", {"forecast_include_savings": True})
    before = fc(client)
    send(client, "POST", "/operations", {
        "client_id": str(uuid.uuid4()), "ts": "2026-12-01T08:00:00+06:00", "account_id": piggy_id(client),
        "amount": 69_100, "currency": "USD", "type": "income", "category_id": income_category(client)}, 201)
    after = fc(client)
    grown = after["savings"]["total_kgs"] - before["savings"]["total_kgs"]
    assert grown > 0
    assert after["savings"]["this_month_kgs"] == before["savings"]["this_month_kgs"] + grown
    assert after["savings"]["month_start_kgs"] == before["savings"]["month_start_kgs"]
    assert after["savings"]["added_kgs"] == before["savings"]["added_kgs"]    # декабрьская часть не добавляется


def test_piggy_bank_in_forecast_is_not_added_again(client, db):
    all_out_of_forecast(db)
    with db.write() as conn:
        conn.execute("UPDATE accounts SET in_forecast=1 WHERE kind='crypto'")
    send(client, "PATCH", "/settings", {"forecast_include_savings": True})
    f = fc(client)
    assert piggy(f)["in_forecast"] is True
    assert f["savings"]["added_kgs"] == 0                # её остаток уже в «остатках»
    assert f["on_hand_a"] == blocks_sum(f)


def test_past_month_is_not_changed_by_the_checkbox(client, db):
    all_out_of_forecast(db)
    before = fc(client, "2026-11")
    send(client, "PATCH", "/settings", {"forecast_include_savings": True})
    after = fc(client, "2026-11")
    assert after["savings"]["included"] is False
    assert after["on_hand_a"] == before["on_hand_a"]


def test_setting_is_strict_bool(client):
    for bad in ("yes", 1, "true", "false"):
        send(client, "PATCH", "/settings", {"forecast_include_savings": bad}, 422)
    assert get(client, "/settings")["forecast_include_savings"] is False
