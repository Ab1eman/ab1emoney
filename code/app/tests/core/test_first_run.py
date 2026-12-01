"""Первый запуск на пустой базе (п. 26): без личных данных и без переноса приложение уже работает.

Этому тесту не нужны ни фикстуры, ни данные владельца — он идёт и в чистом клоне репозитория.
"""
from __future__ import annotations

import re
import uuid

import pytest
from fastapi.testclient import TestClient

from budget.api.app import create_app
from budget.db import Database
from budget.services import bootstrap
from corelib import make_config

API = "/api/v1"


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(make_config(tmp_path))) as test_client:
        yield test_client


def get(client, url):
    response = client.get(API + url)
    assert response.status_code == 200, f"{url}: {response.status_code} {response.text}"
    return response.json()


def post(client, url, body, status=201):
    response = client.post(API + url, json=body)
    assert response.status_code == status, f"{url}: {response.status_code} {response.text}"
    return response.json()


def test_empty_database_gets_categories_and_cash(client):
    meta = get(client, "/meta")
    assert [(a["code"], a["currency"], a["in_forecast"]) for a in meta["accounts"]] == [("cash", "KGS", True)]
    codes = {c["code"] for g in meta["groups"] for c in g["categories"]}
    assert {"food.coffee", "bank.fee3", "other.unsorted", "income.salary", "income.other"} <= codes
    assert meta["people"] == [] and meta["setup"] == {"needed": True, "accounts": False, "bot": False,
                                                      "rate": False}
    assert get(client, "/merchants")["items"]                      # общие правила мест тоже заведены


@pytest.mark.parametrize("url", [
    "/health", "/me", "/settings", "/settings/telegram", "/accounts", "/categories", "/templates", "/people",
    "/debts", "/promises", "/operations", "/obligations", "/incomes", "/income-plans", "/purchases", "/limits",
    "/limits/status", "/reports/month", "/reports/months", "/reports/breakdown", "/forecast", "/calendar", "/hints",
    "/rates", "/rules", "/merchants", "/imports", "/backups",
])
def test_every_screen_opens_with_no_data(client, url):
    get(client, url)


def test_one_can_start_from_scratch(client):
    cash = get(client, "/accounts")["items"][0]
    card = post(client, "/accounts", {"code": "card", "name": "Моя карта", "kind": "debit_card", "currency": "KGS"})
    post(client, f"/accounts/{card['id']}/snapshots", {"balance": 1_000_000}, 200)
    assert get(client, "/meta")["setup"]["needed"] is False
    for text, category in (("500 кофе", "food.coffee"), ("зп 50000", "income.salary"), ("такси 200", "transport.taxi")):
        draft = post(client, "/quick/parse", {"text": text}, 200)["drafts"][0]
        found = next(c for g in get(client, "/categories")["items"] for c in g["categories"]
                     if c["id"] == draft["category_id"])
        assert found["code"] == category, text
        post(client, "/operations", {"client_id": str(uuid.uuid4()), "amount": draft["amount"], "type": draft["type"],
                                     "category_id": draft["category_id"],
                                     "account_id": draft["account_id"] or cash["id"]})
    assert get(client, "/forecast")["balances"]["total"] != 0
    assert get(client, "/reports/breakdown")["total"] == 70000


@pytest.mark.parametrize("relation", ["friend", "family", "partner"])
def test_quick_input_with_a_new_person(client, relation):
    post(client, "/people", {"client_id": str(uuid.uuid4()), "display_name": "Пробный Человек",
                             "relation": relation})
    draft = post(client, "/quick/parse", {"text": "Пробному 300"}, 200)["drafts"][0]
    assert draft["person_id"] and draft["type"] == "expense"
    assert draft["category_id"] or "category_id" in draft["missing"]


STATEMENT_PAGE = """ВЫПИСКА ПО КАРТЕ
Номер карты клиента: 000000****1234
Дата Детали операции Сумма Плата за кредит Баланс после операции
02-11-2026
02:18:02 Гипермаркет -600,00 - 400,00
"Дос-Кредобанк" ААК"""


def test_new_user_links_a_statement_to_his_own_account(client, monkeypatch):
    """Готовых счетов в коде нет: выписка находит счёт пользователя по «*1234» или по его выбору."""
    from budget.importer import simbank_pdf

    monkeypatch.setattr(simbank_pdf, "extract_pages", lambda data: [STATEMENT_PAGE])

    def upload(**form):
        return client.post(API + "/imports", files={"file": ("s.pdf", b"%PDF-1.4 probe", "application/pdf")},
                           data=form)

    response = upload()
    assert response.status_code == 422 and "1234" in response.json()["error"]["details"]["fields"]["account_code"]
    card = post(client, "/accounts", {"code": "my_card", "name": "Банк А, карта *1234", "kind": "debit_card",
                                      "currency": "KGS"})
    response = upload()
    assert response.status_code in (200, 201), response.text
    assert response.json()["account_id"] == card["id"] and response.json()["parser"] == "simbank_pdf"
    assert upload(account_code="cash").status_code == 422        # выписка с другой карты, чем выбранный счёт


def parsed_account(client, text):
    draft = post(client, "/quick/parse", {"text": text}, 200)["drafts"][0]
    return next((a["code"] for a in get(client, "/accounts")["items"] if a["id"] == draft["account_id"]), None), draft


def test_accounts_are_recognised_only_by_the_users_own_words(client):
    cash = get(client, "/accounts")["items"][0]
    assert "нал" in cash["text_aliases"]
    card = post(client, "/accounts", {"code": "my_card", "name": "Первый банк *1234", "kind": "debit_card",
                                      "currency": "KGS"})
    assert card["text_aliases"] == []
    client.patch(API + "/settings", json={"default_account_id": cash["id"]})
    assert parsed_account(client, "500 кофе картой")[0] == "cash"           # в коде такого слова нет
    assert parsed_account(client, "500 кофе 1234")[0] == "my_card"          # хвост карты из названия
    patched = client.patch(f"{API}/accounts/{card['id']}",
                           json={"version": card["version"], "text_aliases": ["Карта", "карта", " зелёная "]})
    assert patched.status_code == 200, patched.text
    assert patched.json()["text_aliases"] == ["карта", "зеленая"]
    for text in ("500 кофе карта", "500 кофе картой", "кофе 500 с карты", "500 с зеленой такси"):
        code, draft = parsed_account(client, text)
        assert (code, draft["amount"]) == ("my_card", -50000), text
    assert parsed_account(client, "500 кофе наличкой")[0] == "cash"


@pytest.mark.parametrize("words", [["две карты"], ["нал"], ["500"], ["x" * 60]])
def test_bad_or_taken_account_words_are_refused(client, words):
    response = client.post(API + "/accounts", json={"code": "two", "name": "Второй", "kind": "bank",
                                                    "currency": "KGS", "text_aliases": words})
    assert response.status_code == 422 and "text_aliases" in response.json()["error"]["details"]["fields"]


def test_words_move_from_the_personal_file_only_once(tmp_path, monkeypatch):
    from budget import personal
    from budget.services import accounts

    db = Database(tmp_path / "budget.sqlite")
    db.init()
    bootstrap.ensure_defaults(db)
    with db.write() as conn:
        conn.execute("INSERT INTO accounts (code,name,kind,currency,sort,created_at,updated_at) "
                     "VALUES ('wallet','Кошелёк','crypto','USD',2,'2026-01-01','2026-01-01')")
    monkeypatch.setattr(personal, "load", lambda: {"account_words": {"wallet": ["Копилка"], "cash": ["чужое"]}})
    with db.write() as conn:
        assert accounts.seed_text_aliases(conn) == 1                        # у «Наличные» слова уже есть
        assert accounts.read_aliases(conn.execute("SELECT * FROM accounts WHERE code='wallet'").fetchone()) == ["копилка"]
        conn.execute("UPDATE accounts SET text_aliases='[]' WHERE code='wallet'")
        assert accounts.seed_text_aliases(conn) == 0                        # очищенное владельцем не возвращается


def test_category_icon_is_optional_and_checked(client):
    meta = get(client, "/meta")
    category = next(c for g in meta["groups"] for c in g["categories"] if c["code"] == "subs.other")
    assert category["icon"] is None and "gamepad" in meta["category_icons"]

    def change(body):
        return client.patch(f"{API}/categories/{category['id']}", json=body)

    assert change({"icon": "gamepad"}).json()["icon"] == "gamepad"
    assert change({"name": "Другое имя"}).json()["icon"] == "gamepad"          # не названный значок не трогается
    assert change({"icon": "нет-такого"}).status_code == 422
    assert change({"icon": None}).json()["icon"] is None                      # снова значок группы


def test_category_icons_move_from_the_personal_file_only_once(tmp_path, monkeypatch):
    from budget import personal
    from budget.services import categories

    db = Database(tmp_path / "budget.sqlite")
    db.init()
    bootstrap.ensure_defaults(db)
    monkeypatch.setattr(personal, "load", lambda: {"category_icons": {"subs.other": "bot", "food.cafe": "чужой",
                                                                      "нет.такой": "bot"}})
    with db.write() as conn:
        assert categories.seed_icons(conn) == 1
        conn.execute("UPDATE categories SET icon='' WHERE code='subs.other'")      # владелец убрал значок
        assert categories.seed_icons(conn) == 0


def test_every_category_icon_exists_in_the_web_set(client):
    from budget.enums import CATEGORY_ICONS

    source = (client.app.state.config.web_dir / "js" / "icons.js").read_text("utf-8")
    missing = [name for name in CATEGORY_ICONS if not re.search(rf"(?m)^\s*{name}\s*:", source)]
    assert missing == [] and len(set(CATEGORY_ICONS)) == len(CATEGORY_ICONS)


@pytest.mark.parametrize("text, amounts", [
    ("350 кофе, 17 автобус", [35000, 1700]),
    ("350 кофе, дал Пробному 3000", [35000, 300000]),
    ("350 кофе,17 автобус", [35000, 1700]),
    ("кофе 350, такси, 200", [35000, 20000]),
    ("кофе, 350", [35000]),
    ("кофе 12,5", [1250]),
    ("такси 200, домой", [20000]),
    ("дал Пробному 3000, вернёт 5 числа", [300000]),
    ("дал Пробному 3000, вернёт 25 декабря", [300000]),
    ("дал Пробному 3000, на 2 недели", [300000]),
    ("такси 200, в 18:30", [20000]),
    ("кофе 100, 15.12.2026", [10000]),
    ("350 кофе, 2 круассана", [35000]),
    ("продукты 1 200,50, такси 300; кофе 90", [120050, 30000, 9000]),
    ("кофе 100, 5000 часы", [10000, 500000]),
    ("кофе 100, 500 мартини", [10000, 50000]),
    ("обед 300, $5 подписка, 3к ноутбук", [30000, 500, 300000]),
])
def test_a_comma_before_another_sum_makes_a_second_record(client, text, amounts):
    post(client, "/people", {"client_id": str(uuid.uuid4()), "display_name": "Пробный Человек", "relation": "friend"})
    parsed = post(client, "/quick/parse", {"text": text}, 200)
    assert [abs(d["amount"]) for d in parsed["drafts"]] == amounts, parsed


def test_the_second_record_keeps_its_own_meaning(client):
    post(client, "/people", {"client_id": str(uuid.uuid4()), "display_name": "Пробный Человек", "relation": "friend"})
    first, second = post(client, "/quick/parse", {"text": "350 кофе, дал Пробному 3000"}, 200)["drafts"]
    assert (first["type"], first["person_id"], second["type"]) == ("expense", None, "loan_out")
    assert second["person_id"]


def test_defaults_are_added_only_to_a_blank_database(tmp_path):
    db = Database(tmp_path / "budget.sqlite")
    db.init()
    assert bootstrap.ensure_defaults(db) is True
    with db.write() as conn:
        conn.execute("UPDATE categories SET name='Своё' WHERE code='food.cafe'")
        before = conn.execute("SELECT COUNT(*) FROM categories").fetchone()[0]
    assert bootstrap.ensure_defaults(db) is False
    with db.read() as conn:
        assert conn.execute("SELECT COUNT(*) FROM categories").fetchone()[0] == before


def test_default_tree_names_nobody_and_no_employer():
    codes = [code for group in bootstrap.TREE for code, *_ in [group, *group[5]]]
    assert len(codes) == len(set(codes))
    allowed_income = {"income.salary", "income.micro", "income.family", "income.interest", "income.other"}
    assert {c for c in codes if c.startswith("income.")} == allowed_income
    assert {c.split(".")[0] for c in codes} == {"food", "transport", "family", "subs", "fun", "shop", "health",
                                                "comm", "gov", "bank", "edu", "travel", "other", "income"}
