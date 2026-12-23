"""Общие траты с соседом — раздел «Квартира» (contract.md §4.27). Имена и суммы выдуманы."""
from __future__ import annotations

import json
import uuid
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from budget import timeutil
from budget.api.app import create_app
from corelib import make_config

API = "/api/v1"
TS = "2026-12-10T19:30:00+06:00"


def cid() -> str:
    return str(uuid.uuid4())


@pytest.fixture
def client(tmp_path):
    timeutil.set_clock(lambda: datetime.fromisoformat("2026-12-20T12:00:00+06:00"))   # часы вернёт corelib
    with TestClient(create_app(make_config(tmp_path))) as c:
        c.app.state.share_delay = 0
        yield c


def send(client, method, url, body=None, status=200, base=API):
    r = client.request(method, base + url, json=body)
    assert r.status_code in (status if isinstance(status, tuple) else (status,)), f"{method} {url}: {r.status_code} {r.text}"
    return r.json() if r.content else None


class Flat:
    def __init__(self, client):
        self.c = client
        meta = send(client, "GET", "/meta")
        self.cat = {c["code"]: c["id"] for g in meta["groups"] for c in g["categories"]}["food.groceries"]
        self.cash = meta["accounts"][0]["id"]
        self.card = send(client, "POST", "/accounts", {"code": "card1", "name": "Карта", "kind": "credit_card",
                                                       "currency": "KGS", "in_forecast": True}, 201)["id"]
        for acc in (self.cash, self.card):                       # без снимка остаток не считается
            send(client, "POST", f"/accounts/{acc}/snapshots", {"balance": 1_000_000,
                                                                "ts": "2026-12-01T09:00:00+06:00"}, (200, 201))
        self.pid = send(client, "POST", "/people", {"client_id": cid(), "display_name": "Бакыт"}, 201)["id"]
        self.sid = send(client, "POST", "/shared", {"client_id": cid(), "person_id": self.pid}, 201)["id"]

    def add(self, status=201, **kw):
        return send(self.c, "POST", f"/shared/{self.sid}/expenses",
                    {"client_id": cid(), "kind": "groceries", "ts": TS, "account_id": self.card,
                     "category_id": self.cat, **kw}, status)

    def detail(self, month="2026-12"):
        return send(self.c, "GET", f"/shared/{self.sid}?month={month}")

    def balance(self):
        return self.detail()["space"]["balance"]

    def account(self, ident):
        return next(a for a in send(self.c, "GET", "/accounts")["items"] if a["id"] == ident)["balance"]

    def debt(self):
        p = send(self.c, "GET", f"/people/{self.pid}")["person"]
        return p["owed_to_me"], p["i_owe"]

    def spent(self):
        ops = send(self.c, "GET", "/operations?month=2026-12&limit=200")["items"]
        return -sum(o["amount"] for o in ops if o["type"] == "expense")


@pytest.fixture
def flat(client):
    return Flat(client)


def test_i_paid_only_my_share_is_my_expense(flat):
    before = flat.account(flat.card)
    e = flat.add(total=100_001, title="Магазин")
    assert (e["total"], e["my_share"], e["their_share"], e["personal"]) == (100_001, 50_001, 50_000, 0)
    assert flat.account(flat.card) == before - 100_001           # без комиссии: это покупка, не перевод
    assert flat.spent() == 50_001 and flat.balance() == 50_000


def test_they_paid_my_share_is_expense_and_debt_and_accounts_stay(flat):
    cash, card = flat.account(flat.cash), flat.account(flat.card)
    e = flat.add(total=300_000, paid_by="them", kind="utilities", title="Коммуналка")
    assert (e["my_share"], e["their_share"]) == (150_000, 150_000)
    assert (flat.account(flat.cash), flat.account(flat.card)) == (cash, card)
    assert flat.spent() == 150_000 and flat.balance() == -150_000


def test_debts_are_netted_only_for_the_neighbour(flat):
    flat.add(total=100_000)
    flat.add(total=300_000, paid_by="them")
    assert flat.debt() == (0, 100_000)
    other = send(flat.c, "POST", "/people", {"client_id": cid(), "display_name": "Чынара"}, 201)["id"]
    for kind, amount in (("lent", 70_000), ("borrowed", 20_000)):
        send(flat.c, "POST", "/debts/events", {"client_id": cid(), "person_id": other, "kind": kind,
                                               "amount": amount}, 201)
    p = send(flat.c, "GET", f"/people/{other}")["person"]
    assert (p["owed_to_me"], p["i_owe"]) == (70_000, 20_000)     # без раздела — как раньше, две суммы


def test_receipt_with_personal_part_and_items(flat):
    e = flat.add(total=90_000, personal=30_000, items=[
        {"name": "Порошок", "amount": 60_000}, {"name": "Шоколад", "amount": 30_000, "shared": False}])
    assert (e["total"], e["my_share"], e["their_share"], e["personal"]) == (60_000, 30_000, 30_000, 30_000)
    assert flat.spent() == 60_000 and [i["shared"] for i in e["items"]] == [True, False]


def test_custom_share_and_bad_shares(flat):
    assert flat.add(total=100_000, their_share=30_000)["my_share"] == 70_000
    flat.add(422, total=100_000, their_share=100_001)
    flat.add(422, total=100_000, personal=100_000)
    flat.add(422, total=100_000, paid_by="them", personal=5)
    flat.add(422, total=100_000, their_share=0)                  # делить нечего — обычная трата
    flat.add(422)                                                # без суммы


def test_from_feed_and_back(flat):
    op = send(flat.c, "POST", "/operations", {"client_id": cid(), "amount": -80_000, "type": "expense", "ts": TS,
                                              "account_id": flat.card, "category_id": flat.cat}, 201)["operation"]
    before = flat.account(flat.card)
    e = flat.add(operation_id=op["id"], personal=20_000)
    assert (e["my_share"], e["their_share"], e["my_operation_id"]) == (30_000, 30_000, op["id"])
    assert flat.account(flat.card) == before and flat.spent() == 50_000
    flat.add(422, operation_id=op["id"])                         # второй раз нельзя
    send(flat.c, "DELETE", f"/shared/expenses/{e['id']}?keep_mine=true", status=204)
    assert flat.account(flat.card) == before and flat.spent() == 80_000 and flat.balance() == 0
    assert flat.detail()["expenses"] == []


def test_link_already_split_operations(flat):
    split = send(flat.c, "POST", "/operations/split", {
        "client_id": cid(), "ts": TS, "account_id": flat.card, "amount": 40_000, "category_id": flat.cat,
        "mode": "equal", "parts": [{"person_id": flat.pid}]}, 201)
    mine = next(s for s in split["shares"] if s["kind"] == "me")["operation_id"]
    theirs = next(s for s in split["shares"] if s["kind"] == "loan")["operation_id"]
    before = flat.account(flat.card), flat.balance()
    e = flat.add(operation_id=mine, their_operation_id=theirs)
    assert (e["total"], e["their_share"]) == (40_000, 20_000)
    assert (flat.account(flat.card), flat.balance()) == before   # деньги не тронуты, только связь


def test_patch_and_delete(flat):
    e = flat.add(total=100_000)
    e = send(flat.c, "PATCH", f"/shared/expenses/{e['id']}", {"version": e["version"], "total": 60_000,
                                                               "kind": "household"})
    assert (e["my_share"], e["their_share"], e["kind"]) == (30_000, 30_000, "household")
    t = flat.add(total=100_000, paid_by="them")
    t = send(flat.c, "PATCH", f"/shared/expenses/{t['id']}", {"version": t["version"], "total": 200_000})
    assert (t["my_share"], t["their_share"]) == (100_000, 100_000) and flat.balance() == 30_000 - 100_000
    send(flat.c, "PATCH", f"/shared/expenses/{t['id']}", {"version": 1, "total": 5}, 409)
    for x in (e, t):
        send(flat.c, "DELETE", f"/shared/expenses/{x['id']}", status=204)
    assert flat.balance() == 0 and flat.spent() == 0


def test_deleted_in_feed_disappears_here(flat):
    e = flat.add(total=100_000)
    send(flat.c, "DELETE", f"/operations/{e['their_operation_id']}")
    d = flat.detail()
    assert d["expenses"] == [] and d["space"]["balance"] == 0


def test_settle_both_ways(flat):
    flat.add(total=300_000, paid_by="them")
    cash = flat.account(flat.cash)
    key = cid()
    for status in (201, 200):                                    # повтор с тем же ключом не платит дважды
        s = send(flat.c, "POST", f"/shared/{flat.sid}/settle", {"client_id": key, "account_id": flat.cash, "ts": TS},
                 status)
    assert s["balance"] == 0 and flat.account(flat.cash) == cash - 150_000
    flat.add(total=100_000)
    s = send(flat.c, "POST", f"/shared/{flat.sid}/settle", {"client_id": cid(), "account_id": flat.cash,
                                                            "amount": 20_000, "ts": TS}, 201)
    assert s["balance"] == 30_000 and flat.account(flat.cash) == cash - 130_000
    assert [(m["from_me"], m["amount"]) for m in flat.detail()["settlements"]] == [(False, 20_000), (True, 150_000)]
    assert flat.spent() == 200_000                               # расчёт — не расход


def test_month_table_and_deposit_apart(flat):
    flat.add(total=100_000, kind="rent")
    flat.add(total=40_000, kind="rent", paid_by="them")
    flat.add(total=500_000, kind="deposit")
    d = flat.detail()
    assert d["by_kind"] == [{"kind": "rent", "count": 2, "total": 140_000, "i_paid": 100_000, "they_paid": 40_000}]
    assert d["total"] == 140_000 and d["my_total"] == 70_000 and len(d["deposits"]) == 1


def test_one_space_per_person_and_merge_moves_it(flat):
    send(flat.c, "POST", "/shared", {"client_id": cid(), "person_id": flat.pid}, 422)
    flat.add(total=100_000)
    other = send(flat.c, "POST", "/people", {"client_id": cid(), "display_name": "Асанов Бакыт"}, 201)["id"]
    send(flat.c, "POST", f"/people/{other}/merge", {"from_id": flat.pid})
    space = send(flat.c, "GET", "/shared")["items"][0]
    assert (space["person_id"], space["balance"]) == (other, 50_000)


def test_public_page_shows_only_shared(flat):
    flat.add(total=90_000, personal=30_000, title="Магазин", note="ЗАМЕТКА-СЕКРЕТ", items=[
        {"name": "Порошок", "amount": 60_000}, {"name": "ЛИЧНОЕ-СЕКРЕТ", "amount": 30_000, "shared": False}])
    link = send(flat.c, "POST", f"/shared/{flat.sid}/shares", {"days": 30, "note": "ПОМЕТКА-СЕКРЕТ"}, 201)
    root = flat.c.app.state.config.base_path if hasattr(flat.c.app.state, "config") else ""
    page = send(flat.c, "GET", f"/{link['path']}/data", base=root)
    assert page["view"] == "shared" and page["you_owe"] == 30_000
    assert page["expenses"][0]["total"] == 60_000 and page["expenses"][0]["your_share"] == 30_000
    text = json.dumps(page, ensure_ascii=False)
    assert "СЕКРЕТ" not in text and "Карта" not in text and "90000" not in text
    assert send(flat.c, "GET", f"/people/{flat.pid}/shares")["items"] == []      # не среди страниц должника
    assert len(send(flat.c, "GET", f"/shared/{flat.sid}/shares")["items"]) == 1
    send(flat.c, "DELETE", f"/shares/{link['id']}", status=204)
    send(flat.c, "GET", f"/{link['path']}/data", status=404, base=root)


def test_untitled_expense_is_not_named_after_the_neighbour(flat):
    assert flat.add(total=100_000, paid_by="them", kind="utilities")["title"] is None
    assert flat.add(total=100_000)["title"] is None


def test_bank_fee_stays_whole_when_a_transfer_becomes_shared(flat):
    """Банк взял комиссию со всего перевода: доли делят сумму, а комиссия и остаток карты не меняются."""
    acc = next(a for a in send(flat.c, "GET", "/accounts")["items"] if a["id"] == flat.card)
    send(flat.c, "PATCH", f"/accounts/{flat.card}", {"version": acc["version"], "transfer_fee_bp": 300})
    op = send(flat.c, "POST", "/operations", {"client_id": cid(), "ts": TS, "account_id": flat.card, "amount": -80_000,
                                              "type": "expense", "category_id": flat.cat, "credit_fee": True}, 201)["operation"]
    fee = lambda: send(flat.c, "GET", f"/operations/{op['fee_operation_id']}")["amount"]
    before = flat.account(flat.card)
    assert (fee(), before) == (-2_400, 1_000_000 - 82_400)
    e = flat.add(kind="utilities", operation_id=op["id"])
    assert (e["my_share"], e["their_share"], fee(), flat.account(flat.card)) == (40_000, 40_000, -2_400, before)
    e = send(flat.c, "PATCH", f"/shared/expenses/{e['id']}", {"version": e["version"], "their_share": 10_000})
    assert (e["my_share"], fee(), flat.account(flat.card)) == (70_000, -2_400, before)
    send(flat.c, "DELETE", f"/shared/expenses/{e['id']}?keep_mine=true", status=(200, 204))
    assert (fee(), flat.account(flat.card), flat.balance()) == (-2_400, before, 0)
