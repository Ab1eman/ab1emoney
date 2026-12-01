"""Дерево категорий из приложения: создать, переименовать, перенести, скрыть, удалить с переносом.

Ни фикстур, ни данных владельца не нужно: идёт и в чистом клоне репозитория.
"""
from __future__ import annotations

import json
import re
import uuid

import pytest
from fastapi.testclient import TestClient

from budget.api.app import create_app
from budget.services import categories, common
from corelib import make_config

API = "/api/v1"


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(make_config(tmp_path))) as test_client:
        yield test_client


def call(client, method, url, body=None, status=None):
    response = client.request(method, API + url, json=body)
    expected = status or (201 if method == "POST" else 200)
    assert response.status_code == expected, f"{method} {url}: {response.status_code} {response.text}"
    return response.json()


def groups(client) -> dict:
    return {g["code"]: g for g in call(client, "GET", "/categories")["items"]}


def category(client, code_or_id) -> dict:
    return next(c for g in groups(client).values() for c in g["categories"]
                if code_or_id in (c["code"], c["id"]))


def error(client, method, url, body=None, status=422) -> dict:
    return call(client, method, url, body, status)["error"]


def spend(client, category_id, amount=-100, **extra) -> int:
    cash = call(client, "GET", "/accounts")["items"][0]["id"]
    return call(client, "POST", "/operations", {"client_id": str(uuid.uuid4()), "amount": amount, "type": "expense",
                                                "category_id": category_id, "account_id": cash, **extra}
                )["operation"]["id"]


def new_group(client, name="Питомцы", kind="expense", **extra):
    return call(client, "POST", "/category-groups", {"name": name, "kind": kind, **extra})


def new_category(client, group_id, name="Корм", **extra):
    return call(client, "POST", "/categories", {"group_id": group_id, "name": name, **extra})


def test_codes_are_generated_and_never_collide(client):
    first = new_group(client, "Питомцы", color="#aa5500", icon="heart")
    assert re.fullmatch(r"pitomcy_1", first["code"]) and first["is_archived"] is False and first["categories"] == []
    twin = new_group(client, "Pitomcy")
    assert twin["code"] == "pitomcy_2"
    food = new_category(client, first["id"], "Корм и лакомства")
    assert food["code"] == "pitomcy_1.korm_i_lakomstva_1" and food["is_system"] is False
    assert new_category(client, twin["id"], "Корм и лакомства")["code"] == "pitomcy_2.korm_i_lakomstva_1"
    assert new_group(client, "Partner")["code"] == "partner_1"       # служебный код новой группе не достаётся
    assert new_group(client, "🐶")["code"] == "group_1"
    assert new_category(client, first["id"], "!!!")["code"] == "pitomcy_1.cat_1"


@pytest.mark.parametrize("body", [{"name": "  "}, {"name": "x" * 61}, {"name": "еда"}, {"color": "red"},
                                  {"icon": "no-such"}])
def test_group_fields_are_checked(client, body):
    error(client, "POST", "/category-groups", {"name": "Новая", "kind": "expense", **body})


def test_rename_move_and_reorder_keep_everything_linked(client):
    old = category(client, "food.cafe")
    operation = spend(client, old["id"])
    call(client, "POST", "/templates", {"title": "Обед", "amount": -300, "type": "expense", "category_id": old["id"]})
    home = new_group(client, "Дом")
    moved = call(client, "PATCH", f"/categories/{old['id']}",
                 {"name": "Столовые", "group_id": home["id"], "sort": 7, "in_avg": False, "icon": "coffee"})
    assert (moved["code"], moved["name"], moved["sort"], moved["in_avg"], moved["icon"]) == (
        "food.cafe", "Столовые", 7, False, "coffee")
    tree = groups(client)
    assert moved["id"] in [c["id"] for c in tree[home["code"]]["categories"]]
    got = call(client, "GET", f"/operations/{operation}")
    assert (got["category_id"], got["category_name"], got["group_code"]) == (old["id"], "Столовые", home["code"])
    assert call(client, "GET", "/templates")["items"][-1]["category_id"] == old["id"]
    renamed = call(client, "PATCH", f"/category-groups/{home['id']}",
                   {"name": "Мой дом", "color": "#112233", "icon": "home", "sort": 1, "in_avg": False})
    assert (renamed["code"], renamed["name"], renamed["color"], renamed["sort"]) == (home["code"], "Мой дом",
                                                                                      "#112233", 1)
    cleared = call(client, "PATCH", f"/category-groups/{home['id']}", {"color": None, "icon": None})
    assert cleared["color"] is None and cleared["icon"] is None and cleared["name"] == "Мой дом"


def test_expenses_and_incomes_never_mix(client):
    cafe, income_group = category(client, "food.cafe"), groups(client)["income"]
    assert "group_id" in error(client, "PATCH", f"/categories/{cafe['id']}", {"group_id": income_group["id"]})[
        "details"]["fields"]
    other_income = category(client, "income.other")
    assert "move_to" in error(client, "DELETE", f"/categories/{cafe['id']}?move_to={other_income['id']}")[
        "details"]["fields"]


def test_hidden_group_and_category_leave_the_pickers(client):
    group = new_group(client, "Питомцы")
    food = new_category(client, group["id"], "Корм")

    def guess():
        return call(client, "POST", "/quick/parse", {"text": "500 корм"}, 200)["drafts"][0]

    assert guess()["category_id"] == food["id"]
    assert call(client, "PATCH", f"/category-groups/{group['id']}", {"is_archived": True})["is_archived"] is True
    assert guess()["category_id"] != food["id"]
    call(client, "PATCH", f"/category-groups/{group['id']}", {"is_archived": False})
    call(client, "PATCH", f"/categories/{food['id']}", {"is_archived": True})
    assert guess()["category_id"] != food["id"]


def test_empty_category_and_group_are_deleted(client):
    group = new_group(client)
    food = new_category(client, group["id"])
    assert error(client, "DELETE", f"/category-groups/{group['id']}", status=409)["code"] == "group_not_empty"
    assert call(client, "DELETE", f"/categories/{food['id']}") == {"id": food["id"], "moved_to": None, "moved": {}}
    assert call(client, "DELETE", f"/category-groups/{group['id']}")["id"] == group["id"]
    assert group["code"] not in groups(client)


def test_deleted_operations_do_not_keep_a_category_alive(client):
    food = new_category(client, new_group(client)["id"])
    operation = spend(client, food["id"])
    call(client, "DELETE", f"/operations/{operation}")
    call(client, "DELETE", f"/categories/{food['id']}")
    with client.app.state.db.read() as conn:
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    restored = call(client, "POST", f"/operations/{operation}/restore", status=200)
    assert restored["category_id"] is None and restored["status"] == "review"      # вернулась как «непонятная»


@pytest.mark.parametrize("code", sorted(categories.SYSTEM_CODES))
def test_system_categories_can_be_renamed_and_hidden_but_not_deleted(client, code):
    found = category(client, code)
    assert found["is_system"] is True
    assert error(client, "DELETE", f"/categories/{found['id']}", status=409)["code"] == "system_category"
    call(client, "PATCH", f"/categories/{found['id']}", {"name": "По-своему", "is_archived": True})


def test_used_category_needs_a_target_and_everything_moves_in_one_request(client):
    source = new_category(client, new_group(client)["id"], "Старая")
    target = category(client, "other.other")
    live = [spend(client, source["id"]), spend(client, source["id"], -200)]
    gone = spend(client, source["id"], -50)
    call(client, "DELETE", f"/operations/{gone}")
    call(client, "POST", "/templates", {"title": "Шаблон", "amount": -300, "type": "expense",
                                        "category_id": source["id"]})
    call(client, "POST", "/obligations", {"title": "Платёж", "amount": 100, "currency": "KGS", "kind": "monthly",
                                          "day_of_month": 5, "category_id": source["id"]})
    call(client, "POST", "/limits", {"category_id": source["id"], "amount": 5000})
    db = client.app.state.db
    with db.write() as conn:
        rule = common.insert(conn, "rules", {"priority": 10, "field": "any", "pattern": "кое-что",
                                             "direction": "any", "set_category_id": source["id"], "active": 1,
                                             "origin": "manual", "created_at": "2026-12-01T00:00:00+06:00",
                                             "updated_at": "2026-12-01T00:00:00+06:00"})
        draft = common.insert(conn, "bot_drafts", {
            "chat_id": 1, "text": "x", "status": "pending", "created_at": "2026-12-01T00:00:00+06:00",
            "updated_at": "2026-12-01T00:00:00+06:00",
            "parsed": json.dumps({"category_id": source["id"], "category_alternatives": [source["id"], target["id"]]})})
        before = conn.execute("SELECT version FROM operations WHERE id=?", (live[0],)).fetchone()[0]

    refused = error(client, "DELETE", f"/categories/{source['id']}", status=409)
    assert refused["code"] == "category_in_use"
    assert refused["details"]["usage"] == {"operations": 2, "rules": 1, "templates": 1, "income_plans": 0,
                                           "obligations": 1, "purchases": 0, "expected_incomes": 0}

    done = call(client, "DELETE", f"/categories/{source['id']}?move_to={target['id']}")
    assert done["moved_to"] == target["id"]
    assert done["moved"] == {"operations": 2, "rules": 1, "templates": 1, "obligations": 1, "limits": 1, "drafts": 1}
    with db.read() as conn:
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        moved = conn.execute("SELECT category_id, version FROM operations WHERE id IN (?,?,?) ORDER BY id",
                             (*live, gone)).fetchall()
        assert [m[0] for m in moved] == [target["id"]] * 3 and moved[0][1] == before + 1
        assert conn.execute("SELECT set_category_id FROM rules WHERE id=?", (rule,)).fetchone()[0] == target["id"]
        parsed = json.loads(conn.execute("SELECT parsed FROM bot_drafts WHERE id=?", (draft,)).fetchone()[0])
        assert parsed == {"category_id": target["id"], "category_alternatives": [target["id"]]}
        log = conn.execute("SELECT diff FROM audit_log WHERE entity='categories' AND action='delete' "
                           "AND entity_id=?", (source["id"],)).fetchone()[0]
        record = json.loads(log)
        assert record["moved_to"] == [None, target["id"]] and sorted(record["operations"][0]) == sorted([*live, gone])
        # одна запись о переносе: сами операции «правленными руками» не становятся
        assert conn.execute("SELECT COUNT(*) FROM audit_log WHERE entity='operations' AND action='update'"
                            ).fetchone()[0] == 0


def test_targets_own_limit_wins(client):
    group = new_group(client)
    source, target = new_category(client, group["id"], "А"), new_category(client, group["id"], "Б")
    spend(client, source["id"])
    for ident, amount in ((source["id"], 1000), (target["id"], 2000)):
        call(client, "POST", "/limits", {"category_id": ident, "amount": amount})
    moved = call(client, "DELETE", f"/categories/{source['id']}?move_to={target['id']}")["moved"]
    assert moved == {"operations": 1, "limits_removed": 1}
    assert [(x["category_id"], x["amount"]) for x in call(client, "GET", "/limits")["items"]] == [(target["id"], 2000)]


@pytest.mark.parametrize("same_group", [True, False])
def test_expected_income_follows_the_merged_category(client, same_group):
    income = groups(client)["income"]
    source = new_category(client, income["id"], "Заказы")
    place = income if same_group else new_group(client, "Халтура", "income")
    target = new_category(client, place["id"], "Проекты")
    made = call(client, "POST", "/incomes", {"client_id": str(uuid.uuid4()), "title": "Оплата", "amount": 1000,
                                             "currency": "KGS", "source": source["code"].removeprefix("income."),
                                             "window_from": "2026-12-20", "window_to": "2026-12-25"})
    refused = error(client, "DELETE", f"/categories/{source['id']}", status=409)
    assert refused["details"]["usage"]["expected_incomes"] == 1
    call(client, "DELETE", f"/categories/{source['id']}?move_to={target['id']}")
    with client.app.state.db.read() as conn:
        from budget.services import plan
        row = common.row(conn, "SELECT * FROM expected_incomes WHERE id=?", (made["id"],))
        assert plan.income_category(conn, row) == target["id"]


STATEMENT_PAGE = """ВЫПИСКА ПО КАРТЕ
Номер карты клиента: 000000****1234
Дата Детали операции Сумма Плата за кредит Баланс после операции
02-11-2026
02:18:02 Покупка по QR - Незнакомая лавка -600,00 - 400,00
"Дос-Кредобанк" ААК"""


def test_import_preview_survives_the_merge_and_speaks_the_users_names(client, monkeypatch):
    from budget.importer import simbank_pdf

    monkeypatch.setattr(simbank_pdf, "extract_pages", lambda data: [STATEMENT_PAGE])
    call(client, "POST", "/accounts", {"code": "card", "name": "Карта *1234", "kind": "debit_card",
                                       "currency": "KGS"})
    renamed = category(client, "food.groceries")
    call(client, "PATCH", f"/categories/{renamed['id']}", {"name": "Еда домой"})
    response = client.post(API + "/imports", files={"file": ("s.pdf", b"%PDF-1.4 probe", "application/pdf")})
    assert response.status_code in (200, 201), response.text
    preview = response.json()
    labels = {o["label"] for line in preview["lines"] if line["question"] for o in line["question"]["options"]}
    assert "Еда домой" in labels and "Продукты" not in labels

    source = new_category(client, new_group(client)["id"], "Временная")
    target = category(client, "other.other")
    with client.app.state.db.write() as conn:
        line = common.row(conn, "SELECT * FROM statement_lines WHERE import_id=?", (preview["id"],))
        raw = json.loads(line["raw"])
        raw["proposal"]["category_id"] = source["id"]
        question = {"kind": "category", "text": "?", "options": [{"code": f"cat:{source['id']}", "label": "Временная"}]}
        conn.execute("UPDATE statement_lines SET raw=?, question=? WHERE id=?",
                     (json.dumps(raw), json.dumps(question), line["id"]))
    assert call(client, "DELETE", f"/categories/{source['id']}?move_to={target['id']}")["moved"] == {"drafts": 1}
    shown = call(client, "GET", f"/imports/{preview['id']}")["lines"][0]
    assert shown["proposed"]["category_id"] == target["id"]
    assert [(o["code"], o["label"]) for o in shown["question"]["options"]] == [(f"cat:{target['id']}", target["name"])]
    call(client, "POST", f"/imports/{preview['id']}/commit", status=200)
    with client.app.state.db.read() as conn:
        assert [r[0] for r in conn.execute("SELECT category_id FROM operations")] == [target["id"]]


def test_deleting_the_partner_group_drops_its_person_link(client):
    with client.app.state.db.write() as conn:
        ident = common.insert(conn, "category_groups", {"code": "pair", "name": "Вдвоём", "kind": "expense"})
        conn.execute("INSERT INTO settings (key, value, updated_at) VALUES ('group_people', ?, '2026-12-01') "
                     "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (json.dumps({"pair": 5, "other": 7}),))
    call(client, "DELETE", f"/category-groups/{ident}")
    with client.app.state.db.read() as conn:
        assert json.loads(conn.execute("SELECT value FROM settings WHERE key='group_people'").fetchone()[0]) == {
            "other": 7}
