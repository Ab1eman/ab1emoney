"""Возврат долга по ссылке (contract.md §4.28): QR владельца, сумма в нём, «Я перевёл» и ответ владельца.

Реквизиты здесь выдуманные: номер 996000112233, имя «Test T».
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import sys
from pathlib import Path

import pytest
from aiogram.methods import SendMessage

from budget.bot import reminders
from budget.services import elqr
from test_share_links import API, GONE, cid, fast, page, send, share  # noqa: F401 — fast это фикстура

sys.path.append(str(Path(__file__).resolve().parents[1] / "bot"))      # «телеграм с той стороны» — в тестах бота
from bot_support import OWNER, Tg  # noqa: E402

PHONE = "996000112233"


def tlv(*fields) -> str:
    return "".join(f"{tag}{len(value):02d}{value}" for tag, value in fields)


def qr(head="https://pay.payqr.kg#", kind="11", extra=(), name="Test T") -> str:
    inner = tlv(("00", "p2p.example.kg"), ("10", PHONE), ("12", "11"))
    body = tlv(("00", "01"), ("01", kind), ("32", inner), *extra, ("53", "417"), ("59", name))
    return f"{head}{body}6304{hashlib.sha256(body.encode()).hexdigest()[-4:]}"


# ------------------------------------------------------------------ формат
def test_amount_goes_in_order_and_checksum_is_recomputed():
    link = elqr.with_amount(qr(), 123456)
    payload = link.split("#")[1]
    assert "5303417" + "5406123456" + "5906Test%20T" in payload
    body = payload[:-8].replace("%20", " ")
    assert payload[-8:] == "6304" + hashlib.sha256(body.encode()).hexdigest()[-4:]
    assert elqr.with_amount(link, 500).count("5403500") == 1 and "123456" not in elqr.with_amount(link, 500)


def test_cyrillic_lengths_are_counted_in_characters():
    link = elqr.check(qr(extra=(("33", tlv(("00", "Перевод по номеру"))),)))
    assert elqr.recipient(link) == {"name": "Test T", "last4": "2233"}
    assert link.isascii() and elqr.check(link) == link


@pytest.mark.parametrize("head,kept", [
    ("https://pay.payqr.kg#", "https://pay.payqr.kg#"), ("https://pay.payqr.kg/qr/#", "https://pay.payqr.kg/qr/#"),
    ("https://evil.example/#", "https://pay.payqr.kg/#"), ("javascript:alert(1)#", "https://pay.payqr.kg/#"),
    ("https://pay.payqr.kg@evil.example/#", "https://pay.payqr.kg/#"), ("", "https://pay.payqr.kg/#"),
])
def test_button_leads_only_to_the_common_payment_page(head, kept):
    assert elqr.check(qr(head)).startswith(kept + "0002")


@pytest.mark.parametrize("bad", ["", "#", "привет", "https://pay.payqr.kg#", qr()[:-1] + "x", qr()[:-20],
                                 qr(kind="12"), "https://pay.payqr.kg#" + "9" * 2000])
def test_wrong_qr_is_refused(bad):
    with pytest.raises(elqr.BadQr):
        elqr.check(bad)


# ------------------------------------------------------------------ настройка
@pytest.fixture
def debtor(fast, ids):  # noqa: F811
    made = send(fast, "POST", API + "/people", {"client_id": cid(), "display_name": "Бакыт"}, 201)
    send(fast, "POST", API + "/operations", {"client_id": cid(), "amount": -200000, "type": "loan_out", "credit_fee": False,
                                             "account_id": ids.acc["mbank"], "person_id": made["id"]}, 201)
    return made["id"]


@pytest.fixture
def paying(fast, debtor, ids):  # noqa: F811
    send(fast, "PATCH", API + "/settings/pay", {"link": qr(), "enabled": True, "account_id": ids.acc["mbank"]})
    return share(fast, debtor)["token"]


def test_nothing_is_shown_until_the_owner_turns_it_on(fast, debtor):  # noqa: F811
    token = share(fast, debtor)["token"]
    assert page(fast, token)["pay"] is None
    send(fast, "PATCH", API + "/settings/pay", {"enabled": True}, 422)                # без QR не включить
    send(fast, "PATCH", API + "/settings/pay", {"link": qr()})
    assert page(fast, token)["pay"] is None                                            # QR есть, но не включено
    send(fast, "POST", f"/s/{token}/paid", {"amount": 100}, 404)
    send(fast, "PATCH", API + "/settings/pay", {"enabled": True})
    assert page(fast, token)["pay"]["link"] == elqr.with_amount(qr(), 200000)
    out = send(fast, "PATCH", API + "/settings/pay", {"link": ""})
    assert not out["enabled"] and not out["qr_set"] and page(fast, token)["pay"] is None


def test_requisites_stay_out_of_the_owner_api(fast, paying, db):  # noqa: F811
    for url in ("/settings/pay", "/settings", "/meta"):
        assert PHONE not in fast.get(API + url).text, url
    assert send(fast, "GET", API + "/settings/pay")["last4"] == "2233"
    with db.read() as conn:
        for table in ("audit_log", "idempotency_keys"):
            assert PHONE not in json.dumps([[str(v) for v in r] for r in conn.execute(f"SELECT * FROM {table}")])


# ------------------------------------------------------------------ «Я перевёл»
def claims(db) -> list[tuple]:
    with db.read() as conn:
        return [(r["amount"], r["status"]) for r in conn.execute("SELECT * FROM pay_claims ORDER BY id")]


def test_claim_waits_for_the_owner_and_changes_no_debt(fast, paying, db):  # noqa: F811
    out = send(fast, "POST", f"/s/{paying}/paid", {"amount": 150000})
    assert out["pay"]["claim"] == {"amount": 150000, "date": "2026-12-01", "status": "pending"}
    assert out["owed_now"] == 200000 and len(out["events"]) == 1
    send(fast, "POST", f"/s/{paying}/paid", {"amount": 200000})                        # второе нажатие — не вторая отметка
    assert claims(db) == [(150000, "pending")]


@pytest.mark.parametrize("body", [{"amount": 0}, {"amount": -5}, {"amount": 200001}, {"amount": "100"}, {"amount": 1.5},
                                  {}, {"amount": 100, "person_id": 1}, {"amount": 100, "x": "y" * 500}, []])
def test_bad_claims(fast, paying, db, body):  # noqa: F811
    send(fast, "POST", f"/s/{paying}/paid", body, 422)
    assert claims(db) == []


def test_claim_needs_a_live_link(fast, paying, db):  # noqa: F811
    assert send(fast, "POST", f"/s/{'A' * 43}/paid", {"amount": 100}, 404) == GONE
    for method in ("GET", "PUT", "PATCH", "DELETE"):
        assert fast.request(method, f"/s/{paying}/paid").status_code == 404
    ident = send(fast, "GET", API + "/people")["items"]
    for p in ident:
        for s in send(fast, "GET", f"{API}/people/{p['id']}/shares")["items"]:
            fast.delete(f"{API}/shares/{s['id']}")
    assert send(fast, "POST", f"/s/{paying}/paid", {"amount": 100}, 404) == GONE
    assert claims(db) == []


# ------------------------------------------------------------------ бот
@pytest.fixture
def tg(db):
    return Tg(db)


def ask(tg) -> list[SendMessage]:
    before = len(tg.session.calls)
    asyncio.run(reminders.pay_claims(tg.bot, tg.hub))
    return [c for c in tg.session.calls[before:] if isinstance(c, SendMessage)]


def owed(fast, pid) -> int:  # noqa: F811
    return send(fast, "GET", f"{API}/people/{pid}")["person"]["owed_to_me"]


def test_owner_is_asked_once_and_yes_records_the_return(fast, paying, debtor, tg, db, ids):  # noqa: F811
    send(fast, "POST", f"/s/{paying}/paid", {"amount": 150000})
    asked = ask(tg)
    assert [m.chat_id for m in asked] == [OWNER] and "Бакыт" in asked[0].text and "1 500" in asked[0].text.replace("\xa0", " ")
    assert ask(tg) == []
    yes = tg.buttons(asked)["Да, пришли"]
    assert "возврат записан" in tg.texts(tg.press(yes, 5))
    assert owed(fast, debtor) == 50000 and claims(db) == [(150000, "confirmed")]
    with db.read() as conn:
        op = conn.execute("SELECT o.* FROM operations o JOIN pay_claims c ON c.operation_id=o.id").fetchone()
    assert (op["type"], op["amount"], op["account_id"], op["person_id"]) == ("loan_back", 150000, ids.acc["mbank"], debtor)
    assert "уже ответил" in tg.alerts(tg.press(yes, 5))                                # двойное нажатие — один возврат
    assert owed(fast, debtor) == 50000
    assert page(fast, paying)["pay"]["claim"] is None


def test_no_keeps_the_debt_and_tells_the_debtor(fast, paying, debtor, tg, db, set_now):  # noqa: F811
    for _ in range(3):
        send(fast, "POST", f"/s/{paying}/paid", {"amount": 200000})
        tg.press(tg.buttons(ask(tg))["Нет"], 5)
    assert owed(fast, debtor) == 200000 and claims(db) == [(200000, "rejected")] * 3
    assert page(fast, paying)["pay"]["claim"]["status"] == "rejected"
    send(fast, "POST", f"/s/{paying}/paid", {"amount": 200000}, 429)                    # не больше трёх вопросов в день
    set_now("2026-12-10T12:00:00+06:00")
    assert page(fast, paying)["pay"]["claim"] is None


def test_return_already_recorded_by_the_owner_is_not_doubled(fast, paying, debtor, tg, ids):  # noqa: F811
    send(fast, "POST", f"/s/{paying}/paid", {"amount": 150000})
    yes = tg.buttons(ask(tg))["Да, пришли"]
    send(fast, "POST", API + "/operations", {"client_id": cid(), "amount": 150000, "type": "loan_back",
                                             "account_id": ids.acc["mbank"], "person_id": debtor}, 201)
    assert page(fast, paying)["pay"]["claim"] is None                                  # должнику ждать уже нечего
    assert "уже был записан" in tg.texts(tg.press(yes, 5))
    assert owed(fast, debtor) == 50000


def test_strangers_cannot_answer(fast, paying, debtor, tg, db):  # noqa: F811
    send(fast, "POST", f"/s/{paying}/paid", {"amount": 150000})
    yes = tg.buttons(ask(tg))["Да, пришли"]
    tg.press(yes, 5, user=999)
    assert owed(fast, debtor) == 200000 and claims(db) == [(150000, "pending")]


def test_claim_follows_a_merged_person(fast, paying, debtor, db):  # noqa: F811
    send(fast, "POST", f"/s/{paying}/paid", {"amount": 150000})
    other = send(fast, "POST", API + "/people", {"client_id": cid(), "display_name": "Асанов Бакыт"}, 201)["id"]
    send(fast, "POST", f"{API}/people/{other}/merge", {"from_id": debtor})
    assert claims(db) == [(150000, "pending")]
    assert page(fast, paying)["pay"]["claim"]["amount"] == 150000
