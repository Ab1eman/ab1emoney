"""S1/S2 (2026-12-07): «Отложено» на «На руках» — вся копилка, «из них в месяце», галочка «в общей сумме».

Владелец держит все счета вне прогноза (решение 9). Деньги на копилке — отложены, «на руках» они после вывода
на банк (S2). Поэтому доход на копилку в «Ждём доходы» в (а) не входит (пришёл — он в остатке копилки; ждём —
только с галочкой), а галочка `forecast_include_savings` добавляет в (а) весь остаток копилок вне прогноза.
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


def test_checkbox_adds_whole_piggy_bank(client, db):
    all_out_of_forecast(db)
    before = fc(client)
    send(client, "PATCH", "/settings", {"forecast_include_savings": True})
    assert get(client, "/settings")["forecast_include_savings"] is True
    after = fc(client)
    sv = after["savings"]
    assert sv["included"] is True
    assert sv["added_kgs"] == sum(max(it["balance_kgs"], 0) for it in sv["items"] if not it["in_forecast"])
    to_piggy = sum(it["amount_kgs"] for it in after["incomes"]["items"] if it["to_savings"] and it["included"])
    assert not any(it["included"] for it in before["incomes"]["items"] if it["to_savings"])
    plus = sv["added_kgs"] + to_piggy                    # весь остаток копилки + доходы, что придут на неё
    assert after["on_hand_a"] == before["on_hand_a"] + plus
    assert after["spendable"] == before["spendable"] + plus
    assert after["on_hand_b"] == before["on_hand_b"] + plus
    send(client, "PATCH", "/settings", {"forecast_include_savings": False})
    assert fc(client)["on_hand_a"] == before["on_hand_a"]


def test_money_arriving_on_piggy_bank_is_savings_not_on_hand(client, db):
    all_out_of_forecast(db)
    off_before = fc(client)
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
    assert after["savings"]["added_kgs"] == before["savings"]["added_kgs"] + grown     # с галочкой — весь остаток
    assert after["on_hand_a"] == before["on_hand_a"] + grown
    send(client, "PATCH", "/settings", {"forecast_include_savings": False})
    assert fc(client)["on_hand_a"] == off_before["on_hand_a"]                          # без галочки — не «на руках»


def income_line(f, ident):
    return next(it for it in f["incomes"]["items"] if it["ref"]["id"] == ident)


def new_income(client, account_id, amount=50_000, currency="USD"):
    return send(client, "POST", "/incomes", {"client_id": str(uuid.uuid4()), "title": "Подработка", "amount": amount,
                                             "currency": currency, "window_from": "2026-12-03",
                                             "window_to": "2026-12-06", "account_id": account_id}, 201)


def test_expected_income_to_piggy_counts_only_with_checkbox(client, db):
    all_out_of_forecast(db)
    base = fc(client)
    inc = new_income(client, piggy_id(client))
    off = fc(client)
    line = income_line(off, inc["id"])
    assert line["to_savings"] is True and line["included"] is False
    assert off["on_hand_a"] == base["on_hand_a"] and off["on_hand_a"] == blocks_sum(off)
    send(client, "PATCH", "/settings", {"forecast_include_savings": True})
    on = fc(client)
    line = income_line(on, inc["id"])
    assert line["included"] is True
    assert on["on_hand_a"] == blocks_sum(on) + on["savings"]["added_kgs"]
    # «не учитывать» в карточке дохода выключает его и с галочкой
    send(client, "PATCH", f"/incomes/{inc['id']}", {"version": inc["version"], "include_in_forecast": False})
    assert income_line(fc(client), inc["id"])["included"] is False


def test_received_income_on_piggy_sits_in_savings_once(client, db):
    all_out_of_forecast(db)
    inc = new_income(client, piggy_id(client))
    send(client, "PATCH", "/settings", {"forecast_include_savings": True})
    before = fc(client)
    send(client, "POST", f"/incomes/{inc['id']}/receive", {"client_id": str(uuid.uuid4())})
    on = fc(client)
    line = income_line(on, inc["id"])
    assert (line["status"], line["to_savings"], line["included"]) == ("received", True, False)
    grown = on["savings"]["total_kgs"] - before["savings"]["total_kgs"]
    assert grown == income_line(before, inc["id"])["amount_kgs"]       # те же деньги: были в «ждём», стали в копилке
    assert on["on_hand_a"] == before["on_hand_a"]
    send(client, "PATCH", "/settings", {"forecast_include_savings": False})
    off = fc(client)
    assert income_line(off, inc["id"])["included"] is False
    assert off["on_hand_a"] == blocks_sum(off)                         # без галочки — в «На руках» его нет


def test_received_income_on_unchecked_account_is_not_counted(client, db, ids):
    """S5 (2026-12-08): счёт снят с галочки — владелец смотрит без этих денег; пришедший на него доход не возвращается строкой."""
    all_out_of_forecast(db)
    inc = new_income(client, ids.acc["mbank"], amount=3_000_000, currency="KGS")
    before = fc(client)
    send(client, "POST", f"/incomes/{inc['id']}/receive", {"client_id": str(uuid.uuid4())})
    after = fc(client)
    line = income_line(after, inc["id"])
    assert (line["status"], line["to_savings"], line["included"]) == ("received", False, False)
    assert line["amount_kgs"] == 3_000_000
    assert after["on_hand_a"] == before["on_hand_a"] - 3_000_000          # было «ждём» — стало остатком выключенного счёта


def test_received_income_lands_in_balance_even_if_expectation_was_off(client, db, ids):
    """S2/S5: «учитывать в прогнозе» — про ожидание; пришедшие деньги — в остатке своего счёта (если он включён)."""
    all_out_of_forecast(db)
    with db.write() as conn:
        conn.execute("UPDATE accounts SET in_forecast=1 WHERE id=?", (ids.acc["mbank"],))
    inc = new_income(client, ids.acc["mbank"], amount=3_000_000, currency="KGS")
    inc = send(client, "PATCH", f"/incomes/{inc['id']}", {"version": inc["version"], "include_in_forecast": False})
    before = fc(client)
    assert income_line(before, inc["id"])["included"] is False
    send(client, "POST", f"/incomes/{inc['id']}/receive", {"client_id": str(uuid.uuid4())})
    after = fc(client)
    assert income_line(after, inc["id"])["included"] is False
    assert after["on_hand_a"] == before["on_hand_a"] + 3_000_000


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
