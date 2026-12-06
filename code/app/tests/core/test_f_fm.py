"""Поток T, волна 2, FM — деньги и долги (ядро): T1-1…T1-16, T4-1…T4-13, T5-1, T5-13, T5-15, T5-23."""
from __future__ import annotations

import uuid

import pytest

from budget.services import operations, plan, reliability, schedule

API = "/api/v1"


def cid() -> str:
    return str(uuid.uuid4())


def get(client, url):
    response = client.get(API + url)
    assert response.status_code == 200, f"{url}: {response.text}"
    return response.json()


def send(client, method, url, body=None, status=200):
    response = client.request(method, API + url, json=body)
    assert response.status_code == status, f"{method} {url}: {response.status_code} {response.text}"
    return response.json() if response.content else None


def person(client, name="Тестов Фм"):
    return send(client, "POST", "/people", {"client_id": cid(), "display_name": name}, 201)


def owed(client, pid):
    return get(client, f"/people/{pid}")["person"]["owed_to_me"]


def i_owe(client, pid):
    return get(client, f"/people/{pid}")["person"]["i_owe"]


def op(client, status=201, **body):
    return send(client, "POST", "/operations", {"client_id": cid(), **body}, status)


def balance(client, code):
    return next(a for a in get(client, "/accounts")["items"] if a["code"] == code)["balance"]


def credit(client) -> int:
    """Кредитка сида — по виду счёта, без его кода (публичный репозиторий: ни банков, ни цифр карт)."""
    return next(a["id"] for a in get(client, "/accounts")["items"] if a["kind"] == "credit_card")


def card_of(accounts: dict) -> dict:
    return next(a for a in accounts.values() if a["kind"] == "credit_card")


def lent_in_month(client):
    return get(client, "/reports/month?month=2026-12")


# ------------------------------------------------------------------ T1-1: удаление и отмена займа
@pytest.mark.parametrize("kind", ["loan_out", "loan_back", "borrowed", "repaid_by_me"])
def test_deleting_debt_operation_removes_its_debt_and_restore_brings_it_back(client, ids, kind):
    p = person(client)
    if kind in ("loan_back", "repaid_by_me"):       # сначала есть долг
        first = "loan_out" if kind == "loan_back" else "my_debt"
        op(client, amount=-500000 if first == "loan_out" else 500000, type=first, person_id=p["id"],
           account_id=ids.acc["mbank"])
    start = (owed(client, p["id"]), i_owe(client, p["id"]), balance(client, "mbank"))
    body = {"loan_out": dict(amount=-70000, type="loan_out"), "loan_back": dict(amount=70000, type="loan_back"),
            "borrowed": dict(amount=70000, type="my_debt"), "repaid_by_me": dict(amount=-70000, type="my_debt")}[kind]
    made = op(client, person_id=p["id"], account_id=ids.acc["mbank"], **body)
    assert made["debt_event"] is not None
    assert (owed(client, p["id"]), i_owe(client, p["id"])) != start[:2]
    send(client, "DELETE", f"/operations/{made['operation']['id']}")
    assert (owed(client, p["id"]), i_owe(client, p["id"]), balance(client, "mbank")) == start
    events = get(client, f"/people/{p['id']}")["events"]
    assert made["debt_event"]["id"] not in [e["id"] for e in events]
    send(client, "POST", f"/operations/{made['operation']['id']}/restore")
    assert made["debt_event"]["id"] in [e["id"] for e in get(client, f"/people/{p['id']}")["events"]]
    assert (owed(client, p["id"]), i_owe(client, p["id"])) != start[:2]


def test_deleting_loan_with_fee_in_debt_and_report(client, ids):
    p = person(client)
    before = lent_in_month(client)
    made = op(client, amount=-100000, type="loan_out", person_id=p["id"], account_id=credit(client))
    assert owed(client, p["id"]) == 103000
    send(client, "DELETE", f"/operations/{made['operation']['id']}")
    assert owed(client, p["id"]) == 0
    assert lent_in_month(client) == before


def test_undoing_split_removes_the_shares_debt(client, ids):
    p = person(client)
    out = send(client, "POST", "/operations/split", {
        "client_id": cid(), "account_id": ids.acc["mbank"], "amount": 300000, "category_id": ids.cat["food.cafe"],
        "parts": [{"person_id": p["id"]}]}, 201)
    assert owed(client, p["id"]) == 150000
    for o in out["operations"]:
        send(client, "DELETE", f"/operations/{o['id']}")
    assert owed(client, p["id"]) == 0


def test_repaid_undo_reopens_promise_and_restore_closes_it(client, ids):
    p = person(client)
    op(client, amount=-100000, type="loan_out", person_id=p["id"], account_id=ids.acc["mbank"])
    promise = send(client, "POST", "/promises", {"client_id": cid(), "person_id": p["id"], "amount": None,
                                                 "due_to": "2026-12-10", "trigger": "date",
                                                 "include_in_forecast": True}, 201)
    back = op(client, amount=100000, type="loan_back", person_id=p["id"], account_id=ids.acc["mbank"])
    status = lambda: next(x for x in get(client, "/promises")["items"] if x["id"] == promise["id"])["status"]  # noqa: E731
    assert status() == "kept"
    send(client, "DELETE", f"/operations/{back['operation']['id']}")
    assert status() == "open" and owed(client, p["id"]) == 100000
    send(client, "POST", f"/operations/{back['operation']['id']}/restore")
    assert status() == "kept" and owed(client, p["id"]) == 0


def test_operation_linked_to_journal_record_keeps_the_record(client, ids):
    """Запись долга без денег (лист / досье), к которой потом привязали операцию, — не её: остаётся."""
    p = person(client)
    event = send(client, "POST", "/debts/events", {"client_id": cid(), "person_id": p["id"], "kind": "lent",
                                                   "amount": 50000}, 201)["debt_event"]
    o = op(client, amount=-50000, type="expense", category_id=ids.cat["food.cafe"],
           account_id=ids.acc["mbank"])["operation"]
    o = send(client, "PATCH", f"/operations/{o['id']}", {"version": o["version"], "type": "loan_out",
                                                        "person_id": p["id"]})["operation"]
    assert o["debt_event_id"] == event["id"]                        # нашлась запись без денег
    send(client, "DELETE", f"/operations/{o['id']}")
    assert owed(client, p["id"]) == 50000


# ------------------------------------------------------------------ T1-4: удаление записи долга
def test_deleting_debt_event_deletes_its_operation(client, ids):
    p = person(client)
    money = balance(client, "mbank")
    made = op(client, amount=-40000, type="loan_out", person_id=p["id"], account_id=ids.acc["mbank"])
    send(client, "DELETE", f"/debts/events/{made['debt_event']['id']}", status=204)
    assert owed(client, p["id"]) == 0 and balance(client, "mbank") == money
    assert get(client, f"/operations/{made['operation']['id']}")["deleted_at"]


def test_deleting_debt_event_can_keep_the_operation(client, ids):
    p = person(client)
    made = op(client, amount=-40000, type="loan_out", person_id=p["id"], account_id=ids.acc["mbank"])
    response = client.delete(f"{API}/debts/events/{made['debt_event']['id']}?keep_operations=true")
    assert response.status_code == 204
    assert get(client, f"/operations/{made['operation']['id']}")["deleted_at"] is None


# ------------------------------------------------------------------ T1-2, T1-10, T1-11: правка займа
def test_loan_with_fee_in_debt_keeps_fee_when_person_changes(client, ids):
    a, b = person(client, "Тестов А"), person(client, "Тестов Б")
    made = op(client, amount=-100000, type="loan_out", person_id=a["id"], account_id=credit(client))
    o = made["operation"]
    out = send(client, "PATCH", f"/operations/{o['id']}", {"version": o["version"], "person_id": b["id"]})
    assert out["operation"]["credit_fee"] is True
    assert (owed(client, a["id"]), owed(client, b["id"])) == (0, 103000)
    again = send(client, "PATCH", f"/operations/{o['id']}", {"version": out["operation"]["version"],
                                                              "credit_fee": True})
    assert again["operation"]["amount"] == -103000 and owed(client, b["id"]) == 103000   # не 1 060,90


def test_loan_with_fee_moved_to_account_without_fee_drops_the_fee(client, ids):
    p = person(client)
    o = op(client, amount=-100000, type="loan_out", person_id=p["id"], account_id=credit(client))["operation"]
    out = send(client, "PATCH", f"/operations/{o['id']}", {"version": o["version"], "account_id": ids.acc["mbank"]})
    assert out["operation"]["amount"] == -100000 and out["operation"]["credit_fee"] is False
    assert owed(client, p["id"]) == 100000
    debt = get(client, f"/people/{p['id']}")["events"][0]
    assert debt["includes_fee"] is False


def test_treat_back_on_credit_card_gets_fee_again(client, ids):
    p = person(client)
    o = op(client, amount=-100000, type="expense", category_id=ids.cat["food.treats"], person_id=p["id"],
           account_id=credit(client))["operation"]
    assert o["credit_fee"] is True
    o = send(client, "PATCH", f"/operations/{o['id']}", {"version": o["version"], "account_id": ids.acc["mbank"]})
    assert o["operation"]["credit_fee"] is False
    o = o["operation"]
    back = send(client, "PATCH", f"/operations/{o['id']}", {"version": o["version"], "account_id": credit(client)})
    assert back["operation"]["credit_fee"] is True
    assert [x["amount"] for x in back["extra"] if x["is_fee"]] == [-3000]


# ------------------------------------------------------------------ T1-3: переименование человека
def test_renaming_person_renames_their_records(client, ids):
    p = person(client, "Старое Имя")
    o = op(client, amount=-100000, type="expense", category_id=ids.cat["food.treats"], person_id=p["id"],
           account_id=credit(client))["operation"]
    own = op(client, amount=-20000, type="expense", category_id=ids.cat["food.treats"], person_id=p["id"],
             merchant="Кафе у дома", account_id=ids.acc["mbank"])["operation"]
    send(client, "PATCH", f"/people/{p['id']}", {"version": p["version"], "display_name": "Новое Имя"})
    assert get(client, f"/operations/{o['id']}")["merchant"] == "Новое Имя"
    assert get(client, f"/operations/{o['fee_operation_id']}")["merchant"] == "Новое Имя"
    assert get(client, f"/operations/{own['id']}")["merchant"] == "Кафе у дома"
    assert get(client, "/operations?q=Старое")["total"] == 0


# ------------------------------------------------------------------ T1-8, T1-9: время
def test_time_in_other_zone_is_converted(client, ids):
    made = op(client, amount=-10000, type="expense", category_id=ids.cat["food.cafe"], ts="2026-11-30T18:30:00Z")
    assert made["operation"]["ts"] == "2026-12-01T00:30:00+06:00" and made["operation"]["month"] == "2026-12"
    o = made["operation"]
    out = send(client, "PATCH", f"/operations/{o['id']}", {"version": o["version"], "ts": "2026-11-30T23:00:00+05:00"})
    assert out["operation"]["ts"] == "2026-12-01T00:00:00+06:00"
    bad = client.post(f"{API}/operations", json={"client_id": cid(), "amount": -1, "type": "expense",
                                                 "category_id": ids.cat["food.cafe"], "ts": "2026-13-40T00:00:00Z"})
    assert bad.status_code == 422


def test_record_at_snapshot_moment_is_inside_the_snapshot(client, ids, db):
    """Решение 5: запись ровно в момент снимка входит в снимок (после него — только ts > снимка)."""
    from budget.services import accounts

    acc = ids.acc["mbank"]
    moment = "2026-11-30T12:00:00+06:00"
    send(client, "POST", f"/accounts/{acc}/snapshots", {"ts": moment, "balance": 1000000})
    op(client, amount=-10000, type="expense", category_id=ids.cat["food.cafe"], account_id=acc, ts=moment)
    op(client, amount=-5000, type="expense", category_id=ids.cat["food.cafe"], account_id=acc,
       ts="2026-11-30T12:00:01+06:00")
    with db.read() as conn:
        assert accounts.balance_at(conn, acc, moment)[0] == 1000000
        assert accounts.balance_at(conn, acc, "2026-11-30T12:00:01+06:00")[0] == 995000


# ------------------------------------------------------------------ T1-12: правка суммы записи долга
def test_debt_event_amount_change_updates_its_operation(client, ids):
    p = person(client)
    made = op(client, amount=-100000, type="loan_out", person_id=p["id"], account_id=ids.acc["mbank"])
    e = made["debt_event"]
    send(client, "PATCH", f"/debts/events/{e['id']}", {"version": e["version"], "amount": 120000,
                                                       "date": "2026-11-28"})
    o = get(client, f"/operations/{made['operation']['id']}")
    assert (o["amount"], o["day"]) == (-120000, "2026-11-28") and owed(client, p["id"]) == 120000


def test_debt_event_amount_change_without_operation_when_asked(client, ids):
    p = person(client)
    made = op(client, amount=-100000, type="loan_out", person_id=p["id"], account_id=ids.acc["mbank"])
    e = made["debt_event"]
    send(client, "PATCH", f"/debts/events/{e['id']}", {"version": e["version"], "amount": 120000,
                                                       "sync_operation": False})
    assert get(client, f"/operations/{made['operation']['id']}")["amount"] == -100000
    assert owed(client, p["id"]) == 120000


# ------------------------------------------------------------------ T1-16: архивный человек
def test_archived_person_gets_no_new_loan_but_can_repay(client, ids):
    p = person(client)
    op(client, amount=-100000, type="loan_out", person_id=p["id"], account_id=ids.acc["mbank"])
    send(client, "PATCH", f"/people/{p['id']}", {"version": p["version"], "is_archived": True})
    op(client, 422, amount=-1000, type="loan_out", person_id=p["id"], account_id=ids.acc["mbank"])
    send(client, "POST", "/debts/events", {"client_id": cid(), "person_id": p["id"], "kind": "lent",
                                           "amount": 1000}, 422)
    op(client, amount=100000, type="loan_back", person_id=p["id"], account_id=ids.acc["mbank"])
    assert owed(client, p["id"]) == 0


# ------------------------------------------------------------------ T5-1, T5-23: повтор ключа удалённой записи
def test_same_client_id_after_delete_makes_a_new_operation(client, ids, db):
    body = {"client_id": "bot:rep:2026-12-01:0:abc", "amount": -30000, "type": "expense",
            "category_id": ids.cat["food.cafe"], "account_id": ids.acc["mbank"]}
    with db.write() as conn:
        first, replay = operations.create(conn, dict(body), "bot")
        assert not replay
        operations.delete(conn, first["operation"]["id"], "web")
        second, replay = operations.create(conn, dict(body), "bot")
    assert not replay and second["operation"]["id"] != first["operation"]["id"]
    assert second["operation"]["deleted_at"] is None
    with db.write() as conn:
        again, replay = operations.create(conn, dict(body), "bot")      # живая — по-прежнему повтор
    assert replay and again["operation"]["id"] == second["operation"]["id"]


def test_received_income_after_delete_puts_money_again(client, ids, db):
    inc = send(client, "POST", "/incomes", {"client_id": cid(), "title": "Тест доход", "amount": 5000000,
                                            "window_from": "2026-12-01", "window_to": "2026-12-06",
                                            "account_id": ids.acc["mbank"]}, 201)
    money = balance(client, "mbank")
    with db.write() as conn:
        plan.receive_income(conn, inc["id"], {"client_id": f"bot:rem:in:{inc['id']}"}, "bot")
    assert balance(client, "mbank") == money + 5000000
    got = next(x for x in get(client, "/incomes?month=2026-12")["items"] if x["id"] == inc["id"])
    send(client, "DELETE", f"/operations/{got['operation_id']}")
    got = next(x for x in get(client, "/incomes?month=2026-12")["items"] if x["id"] == inc["id"])
    assert (got["status"], got["operation_id"]) == ("expected", None)       # T4-4: связь снята
    with db.write() as conn:
        plan.receive_income(conn, inc["id"], {"client_id": f"bot:rem:in:{inc['id']}"}, "bot")
    assert balance(client, "mbank") == money + 5000000
    got = next(x for x in get(client, "/incomes?month=2026-12")["items"] if x["id"] == inc["id"])
    assert got["status"] == "received" and get(client, f"/operations/{got['operation_id']}")["deleted_at"] is None


def test_restoring_deleted_income_operation_marks_received_again(client, ids):
    inc = send(client, "POST", "/incomes", {"client_id": cid(), "title": "Тест доход 2", "amount": 100000,
                                            "window_from": "2026-12-01", "window_to": "2026-12-06",
                                            "account_id": ids.acc["mbank"]}, 201)
    got = send(client, "POST", f"/incomes/{inc['id']}/receive", {"client_id": cid()})
    send(client, "DELETE", f"/operations/{got['operation_id']}")
    send(client, "POST", f"/operations/{got['operation_id']}/restore")
    again = next(x for x in get(client, "/incomes?month=2026-12")["items"] if x["id"] == inc["id"])
    assert (again["status"], again["operation_id"]) == ("received", got["operation_id"])


def test_debt_event_key_of_deleted_record_makes_a_new_one(client, ids, db):
    from budget.services import debts

    p = person(client)
    body = {"client_id": "bot:debt:test:1", "person_id": p["id"], "kind": "lent", "amount": 10000,
            "currency": None, "rate_e4": None, "includes_fee": False, "comment": None, "date": None,
            "operation_ids": [], "operation": {"account_id": ids.acc["mbank"], "ts": None, "fee": None,
                                               "credit_fee": None}}
    with db.write() as conn:
        first, _ = debts.create_event(conn, dict(body), "bot")
        debts.delete_event(conn, first["debt_event"]["id"], "web")
        second, replay = debts.create_event(conn, dict(body), "bot")
    assert not replay and second["debt_event"]["id"] != first["debt_event"]["id"]
    assert second["operation"]["deleted_at"] is None
    assert owed(client, p["id"]) == 10000


# ------------------------------------------------------------------ T4-1, T4-2: «можно тратить»
def test_saved_is_not_subtracted_when_savings_account_is_off(client, ids):
    for a in get(client, "/accounts")["items"]:
        if a["in_forecast"]:
            send(client, "PATCH", f"/accounts/{a['id']}", {"version": a["version"], "in_forecast": False})
    f = get(client, "/forecast")
    assert f["saved_source"] == "savings_balance" and f["saved"] == 0
    assert f["spendable"] == f["on_hand_a"] - f["goals"]
    assert f["balances_excluded"] >= 1 and f["balances_note"] == "Остатки счетов не учитываются"
    box = next(a for a in get(client, "/accounts")["items"]
               if a["kind"] in operations.SAVINGS_KINDS and a["balance_kgs"] > 0)     # копилка сида — по виду
    send(client, "PATCH", f"/accounts/{box['id']}", {"version": box["version"], "in_forecast": True})
    f = get(client, "/forecast")
    assert f["saved"] == box["balance_kgs"] > 0
    assert f["balances_note"].startswith("Не учитываются остатки: ")


# ------------------------------------------------------------------ T4-4: доход записан, «пришло» не отмечено
def test_forecast_warns_when_expected_income_is_already_recorded(client, ids):
    income = send(client, "POST", "/incomes", {"client_id": cid(), "title": "Подработка", "amount": 1000000,
                                               "source": "other", "window_from": "2026-12-04",
                                               "window_to": "2026-12-06", "account_id": ids.acc["mbank"]}, 201)
    made = op(client, amount=1000000, type="income", category_id=ids.cat["income.other"],
              account_id=ids.acc["mbank"], ts="2026-12-01T08:00:00+06:00")["operation"]
    warning = next(w for w in get(client, "/forecast")["warnings"] if w["code"] == "income_maybe_received")
    # заявка FU: в ref — найденная операция, чтобы «отметить пришло» привязало её, а не создало вторую
    assert warning["ref"] == {"entity": "expected_income", "id": income["id"], "operation_id": made["id"],
                              "day": "2026-12-01"}
    before = len(get(client, "/operations?month=2026-12&limit=500")["items"])
    send(client, "POST", f"/incomes/{income['id']}/receive", {"operation_id": made["id"]})
    assert len(get(client, "/operations?month=2026-12&limit=500")["items"]) == before
    assert "income_maybe_received" not in [w["code"] for w in get(client, "/forecast")["warnings"]]


# ------------------------------------------------------------------ T4-13: прошедший месяц
def test_past_month_forecast_uses_month_end_balances(client):
    f = get(client, "/forecast?month=2026-11")
    assert f["as_of"] == "2026-11-30T23:59:59+06:00" and f["days_left"] == 0
    assert "past_month" in [w["code"] for w in f["warnings"]]


# ------------------------------------------------------------------ T4-5, T4-7: FIFO и надёжность
def ev(kind, day, amount):
    return {"kind": kind, "date": day, "amount": amount}


def test_forgiven_ahead_closes_the_next_loan():
    events = [ev("lent", "2026-09-01", 50000), ev("repaid", "2026-09-20", 30000),
              ev("forgiven", "2026-09-30", 32000),        # простил больше остатка: 12 000 «вперёд»
              ev("lent", "2026-10-01", 12000), ev("lent", "2026-11-22", 29870)]
    assert reliability.fifo(events)[2].isoformat() == "2026-11-22"


def test_score_uses_unrounded_average():
    events = [ev("lent", "2026-01-01", 10000), ev("repaid", "2026-01-10", 10000),
              ev("lent", "2026-02-01", 20000), ev("repaid", "2026-02-21", 20000)]
    avg = reliability._fifo(events)[0]
    assert avg == pytest.approx(49 / 3)               # (9 × 100 + 20 × 200) / 300, без округления
    speed = (90 - avg) / 76
    assert reliability.score(events, [], False)["score"] == round(100 * (0.4 + 0.3 * speed + 0.1 + 0.1))


# ------------------------------------------------------------------ T4-6: копейки опечаток
def test_dust_balance_is_zero(client, ids):
    p = person(client)
    send(client, "POST", "/debts/events", {"client_id": cid(), "person_id": p["id"], "kind": "borrowed",
                                           "amount": 3500001}, 201)
    send(client, "POST", "/debts/events", {"client_id": cid(), "person_id": p["id"], "kind": "repaid_by_me",
                                           "amount": 3500000}, 201)
    assert i_owe(client, p["id"]) == 0 and owed(client, p["id"]) == 0


# ------------------------------------------------------------------ T5-13: обещание при переплате
def test_promise_reminder_not_more_than_debt(client, ids, db):
    p = person(client)
    op(client, amount=-100000, type="loan_out", person_id=p["id"], account_id=ids.acc["mbank"])
    send(client, "POST", "/promises", {"client_id": cid(), "person_id": p["id"], "amount": 200000,
                                       "due_to": "2026-12-01", "trigger": "date", "include_in_forecast": True}, 201)
    with db.read() as conn:
        items = [i for i in schedule.events(conn)["items"] if i["person_id"] == p["id"]]
    assert [i["amount"] for i in items] == [100000]
    op(client, amount=150000, type="loan_back", person_id=p["id"], account_id=ids.acc["mbank"])
    with db.read() as conn:
        assert not [i for i in schedule.events(conn)["items"] if i["person_id"] == p["id"]]


# ------------------------------------------------------------------ T5-15: верхний предел суммы
def test_absurd_amount_is_rejected(client, ids):
    op(client, 422, amount=-9999999999900, type="expense", category_id=ids.cat["food.cafe"])


# ------------------------------------------------------------------ T4-9: ноги переводов из выписок
def test_statement_transfer_legs_get_paired(client, ids, db):
    with db.write() as conn:
        acc = {a["code"]: dict(a) for a in conn.execute("SELECT * FROM accounts")}
        out = operations.insert_op(conn, client_id="imp:test:out", ts="2026-11-30T19:19:37+06:00",
                                   account=card_of(acc), amount=-32992, op_type="transfer", source="import",
                                   actor="import")
        into = operations.insert_op(conn, client_id="imp:test:in", ts="2026-11-30T19:19:40+06:00",
                                    account=acc["mbank"], amount=32992, op_type="transfer", source="import",
                                    actor="import")
        far = operations.insert_op(conn, client_id="imp:test:far", ts="2026-11-30T21:00:00+06:00",
                                   account=acc["mbank"], amount=32992, op_type="transfer", source="import",
                                   actor="import")
        assert (out, into) in operations.pair_transfer_legs(conn, [out, into, far])
    send(client, "DELETE", f"/operations/{out}")
    assert get(client, f"/operations/{into}")["deleted_at"] and not get(client, f"/operations/{far}")["deleted_at"]


def test_leg_left_alone_by_import_rollback_pairs_again(client, ids, db):
    with db.write() as conn:
        acc = {a["code"]: dict(a) for a in conn.execute("SELECT * FROM accounts")}
        leg = dict(account=acc["mbank"], op_type="transfer", source="import", actor="import")
        out = operations.insert_op(conn, client_id="imp:r:out", ts="2026-11-30T19:19:37+06:00",
                                   **{**leg, "account": card_of(acc)}, amount=-50000)
        into = operations.insert_op(conn, client_id="imp:r:in", ts="2026-11-30T19:19:40+06:00", amount=50000, **leg)
        assert operations.pair_transfer_legs(conn, [out, into]) == [(out, into)]
        conn.execute("UPDATE operations SET deleted_at='2026-12-01T09:00:00+06:00' WHERE id=?", (into,))  # откат
        again = operations.insert_op(conn, client_id="imp:r:in2", ts="2026-11-30T19:19:41+06:00", amount=50000, **leg)
        assert operations.pair_transfer_legs(conn, [again]) == [(out, again)]
        groups = {r[0]: r[1] for r in conn.execute("SELECT id, transfer_group FROM operations WHERE id IN (?,?,?)",
                                                    (out, into, again))}
    assert groups[out] == groups[again] == f"pair:{out}-{again}" and groups[into] == f"pair:{out}"


# ------------------------------------------------------------------ T5-10 (заявка FB): тексты напоминаний
def test_reminder_texts_use_whole_som_and_comma_dollars(client, ids, db):
    assert schedule._som(3626726) == "36 267 сом" and schedule._som(3626750) == "36 268 сом"
    assert schedule._usd(499) == "$4,99" and schedule._usd(10000) == "$100"
    p = person(client)
    op(client, amount=-2987050, type="loan_out", person_id=p["id"], account_id=ids.acc["mbank"])
    send(client, "POST", "/promises", {"client_id": cid(), "person_id": p["id"], "amount": 2987050,
                                       "due_to": "2026-12-01", "trigger": "date", "include_in_forecast": True}, 201)
    with db.read() as conn:
        text = next(i["text"] for i in schedule.events(conn)["items"] if i["person_id"] == p["id"])
    assert "обещал вернуть 29 871 сом — сегодня" in text


# ------------------------------------------------------------------ В-3 (заявка FA): архив отзывает ссылки
def test_archiving_person_revokes_their_links(client, ids, db):
    p = person(client)
    send(client, "POST", f"/people/{p['id']}/shares", {"days": 30}, 201)
    send(client, "PATCH", f"/people/{p['id']}", {"version": p["version"], "is_archived": True})
    with db.read() as conn:
        left = conn.execute("SELECT count(*) FROM share_links WHERE person_id=? AND revoked_at IS NULL",
                            (p["id"],)).fetchone()[0]
        reason = conn.execute("SELECT count(*) FROM audit_log WHERE entity='share_links' AND diff LIKE '%archived%'"
                              ).fetchone()[0]
    assert left == 0 and reason == 1


# ------------------------------------------------------------------ T5-R1: ожидание и записанный руками доход
def _rerun_013(db):
    from budget import db as dbmod

    conn = dbmod.connect(db.path)
    try:
        conn.execute("DELETE FROM schema_migrations WHERE version=13")
        conn.commit()
        assert dbmod.migrate_schema(conn) == [13]
    finally:
        conn.close()


def _income_case(client, ids, title="Подработка"):
    """Как на проде: «Пришло» из бота, потом его запись удалили (ожидание снова «ждём», связи нет),
    а доход записан руками отдельно."""
    income = send(client, "POST", "/incomes", {"client_id": cid(), "title": title, "amount": 1000000,
                                               "source": "other", "window_from": "2026-12-04",
                                               "window_to": "2026-12-06", "account_id": ids.acc["mbank"]}, 201)
    bot = send(client, "POST", f"/incomes/{income['id']}/receive", {"client_id": cid()})
    send(client, "DELETE", f"/operations/{bot['operation_id']}")
    hand = op(client, amount=1000000, type="income", category_id=ids.cat["income.other"],
              account_id=ids.acc["mbank"], ts="2026-12-01T08:00:00+06:00")["operation"]
    return income, hand


def test_expected_income_gets_linked_to_income_recorded_by_hand(client, ids, db):
    for a in get(client, "/accounts")["items"]:          # как у владельца: остатки счетов вне прогноза
        if a["kind"] != "credit_card" and a["in_forecast"]:
            send(client, "PATCH", f"/accounts/{a['id']}", {"version": a["version"], "in_forecast": False})
    income, hand = _income_case(client, ids)
    with db.read() as conn:
        e = dict(conn.execute("SELECT * FROM expected_incomes WHERE id=?", (income["id"],)).fetchone())
        assert (e["status"], e["operation_id"]) == ("expected", None)
        assert plan.recorded_income_for(conn, e)["id"] == hand["id"]          # ядро знает: уже записан
    before = get(client, "/forecast")
    _rerun_013(db)
    after = get(client, "/forecast")
    got = next(i for i in get(client, "/incomes?month=2026-12")["items"] if i["id"] == income["id"])
    assert (got["status"], got["operation_id"]) == ("received", hand["id"])
    keys = ("on_hand_a", "on_hand_b", "spendable", "after_regular", "saved")
    assert {k: after[k] for k in keys} == {k: before[k] for k in keys}       # «можно тратить» не сдвинулось
    assert "income_maybe_received" in [w["code"] for w in before["warnings"]]
    assert "income_maybe_received" not in [w["code"] for w in after["warnings"]]
    total = get(client, "/operations?month=2026-12&limit=500")["total"]
    send(client, "POST", f"/incomes/{income['id']}/receive", {"client_id": cid()}, 409)   # второй раз не создать
    assert get(client, "/operations?month=2026-12&limit=500")["total"] == total


def test_ambiguous_recorded_income_stays_expected_and_is_logged(client, ids, db):
    income, hand = _income_case(client, ids)
    op(client, amount=990000, type="income", category_id=ids.cat["income.other"], account_id=ids.acc["mbank"],
       ts="2026-12-02T08:00:00+06:00")
    _rerun_013(db)
    with db.read() as conn:
        e = dict(conn.execute("SELECT * FROM expected_incomes WHERE id=?", (income["id"],)).fetchone())
        log = conn.execute("SELECT diff FROM audit_log WHERE entity='expected_incomes' AND entity_id=? "
                           "AND json_extract(diff,'$.m013_ambiguous') IS NOT NULL", (income["id"],)).fetchall()
        assert plan.recorded_income_for(conn, e)["id"] == hand["id"]          # самый похожий — точная сумма
    assert e["status"] == "expected" and len(log) == 1


# ------------------------------------------------------------------ T1-R1: смена человека у записи
def test_changing_person_moves_the_title_to_the_new_person(client, ids):
    a, b = person(client, "Первый Тест"), person(client, "Второй Тест")
    o = op(client, amount=-100000, type="expense", category_id=ids.cat["food.treats"], person_id=a["id"],
           account_id=credit(client))["operation"]
    own = op(client, amount=-20000, type="expense", category_id=ids.cat["food.treats"], person_id=a["id"],
             merchant="Кафе у дома", account_id=ids.acc["mbank"])["operation"]
    assert o["merchant"] == "Первый Тест"
    send(client, "PATCH", f"/operations/{o['id']}", {"version": o["version"], "person_id": b["id"]})
    send(client, "PATCH", f"/operations/{own['id']}", {"version": own["version"], "person_id": b["id"]})
    assert get(client, f"/operations/{o['id']}")["merchant"] == "Второй Тест"
    assert get(client, f"/operations/{o['fee_operation_id']}")["merchant"] == "Второй Тест"
    assert get(client, f"/operations/{own['id']}")["merchant"] == "Кафе у дома"
    assert get(client, "/operations?q=Первый")["total"] == 0


# ------------------------------------------------------------------ T4-R2: остаток до первого снимка
def test_balance_before_first_snapshot_is_counted_back_from_it(client, ids, db):
    from budget.services import accounts

    acc = send(client, "POST", "/accounts", {"code": "fm_box", "name": "Коробка", "kind": "cash",
                                             "currency": "KGS"}, 201)["id"]
    op(client, amount=-30000, type="expense", category_id=ids.cat["food.cafe"], account_id=acc,
       ts="2026-11-20T12:00:00+06:00")
    op(client, amount=-20000, type="expense", category_id=ids.cat["food.cafe"], account_id=acc,
       ts="2026-11-28T12:00:00+06:00")
    send(client, "POST", f"/accounts/{acc}/snapshots", {"ts": "2026-12-01T00:00:00+06:00", "balance": 500000})
    with db.read() as conn:
        assert accounts.balance_at(conn, acc, "2026-11-30T23:59:59+06:00")[0] == 500000
        assert accounts.balance_at(conn, acc, "2026-11-25T00:00:00+06:00")[0] == 520000
        assert accounts.balance_at(conn, acc, "2026-11-10T00:00:00+06:00")[0] == 550000
    nov = next(b for b in get(client, "/forecast?month=2026-11")["balances"]["items"] if b["ref"]["id"] == acc)
    assert nov["amount"] == 500000
