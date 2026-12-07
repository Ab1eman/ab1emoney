"""S3 (2026-12-07): кредитка «в плюсе» — свои деньги сверх лимита.

Доступно = лимит − использовано + свои сверху; в «На руках» свои деньги на карте — обычный остаток
(по флагу счёта), долг по карте вычитается всегда.
"""
from __future__ import annotations

API = "/api/v1"


def get(client, url):
    response = client.get(API + url)
    assert response.status_code == 200, f"{url}: {response.text}"
    return response.json()


def send(client, method, url, body=None, status=200):
    response = client.request(method, API + url, json=body)
    assert response.status_code == status, f"{method} {url}: {response.status_code} {response.text}"
    return response.json() if response.content else None


def card(client):
    return next(a for a in get(client, "/accounts")["items"] if a["kind"] == "credit_card")


def set_balance(client, acc_id, balance):
    response = client.post(f"{API}/accounts/{acc_id}/snapshots", json={"balance": balance})
    assert response.status_code in (200, 201), response.text


def lines(f, block, acc_id):
    return [it for it in f[block]["items"] if it["ref"] == {"entity": "account", "id": acc_id}]


def test_positive_card_adds_own_money_to_available(client):
    c = card(client)
    set_balance(client, c["id"], 123_456)
    c = card(client)
    assert c["balance"] == 123_456 and c["credit_used"] == 0
    assert c["credit_available"] == c["credit_limit"] + 123_456


def test_own_money_on_card_follows_account_flag(client, db):
    c = card(client)
    set_balance(client, c["id"], 123_456)
    with db.write() as conn:
        conn.execute("UPDATE accounts SET in_forecast=0 WHERE id=?", (c["id"],))
    off = get(client, "/forecast?month=2026-12")
    own_off = lines(off, "balances", c["id"])                # S4: строка есть, галочка снята
    assert len(own_off) == 1 and own_off[0]["included"] is False
    payoff = lines(off, "credit_payoff", c["id"])
    assert payoff and payoff[0]["amount_kgs"] == 0
    with db.write() as conn:
        conn.execute("UPDATE accounts SET in_forecast=1 WHERE id=?", (c["id"],))
    on = get(client, "/forecast?month=2026-12")
    own = lines(on, "balances", c["id"])
    assert len(own) == 1 and own[0]["amount_kgs"] == 123_456 and own[0]["included"] is True
    assert on["on_hand_a"] == off["on_hand_a"] + 123_456


def test_card_in_debt_is_not_a_balance(client, db):
    c = card(client)
    set_balance(client, c["id"], -1_000_000)
    with db.write() as conn:
        conn.execute("UPDATE accounts SET in_forecast=1 WHERE id=?", (c["id"],))
    f = get(client, "/forecast?month=2026-12")
    assert not lines(f, "balances", c["id"])
    assert lines(f, "credit_payoff", c["id"])[0]["amount_kgs"] == 1_000_000
    c = card(client)
    assert c["credit_available"] == c["credit_limit"] - 1_000_000
