"""S4 (2026-12-08): выключенный из прогноза счёт остаётся строкой «Остатков» со снятой галочкой — его можно включить."""
from __future__ import annotations

API = "/api/v1"


def fc(client):
    response = client.get(API + "/forecast?month=2026-12")
    assert response.status_code == 200, response.text
    return response.json()


def test_unchecked_account_stays_in_block(client, db):
    with db.write() as conn:
        acc_id = conn.execute("SELECT id FROM accounts WHERE kind='cash'").fetchone()[0]
        conn.execute("UPDATE accounts SET in_forecast=1 WHERE kind NOT IN ('crypto','savings')")
    on = fc(client)
    line = next(it for it in on["balances"]["items"] if it["ref"] == {"entity": "account", "id": acc_id})
    assert line["included"] is True
    with db.write() as conn:
        conn.execute("UPDATE accounts SET in_forecast=0 WHERE id=?", (acc_id,))
    off = fc(client)
    line_off = next(it for it in off["balances"]["items"] if it["ref"] == {"entity": "account", "id": acc_id})
    assert line_off["included"] is False and line_off["amount_kgs"] == line["amount_kgs"]
    assert off["balances"]["total"] == on["balances"]["total"] - line["amount_kgs"]
    assert off["balances_note"] and "Остатки счетов не учитываются" != off["balances_note"]


def test_all_unchecked_keeps_rows(client, db):
    with db.write() as conn:
        conn.execute("UPDATE accounts SET in_forecast=0")
    f = fc(client)
    rows = [it for it in f["balances"]["items"] if not it["included"]]
    assert rows and f["balances"]["total"] == 0
    assert f["balances_note"] == "Остатки счетов не учитываются"
