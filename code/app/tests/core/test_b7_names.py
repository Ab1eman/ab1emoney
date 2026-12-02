"""B7: одно имя на человека (users.name) и переименование бюджета. Без личных данных, всё выдуманное.

Имя аккаунта живёт только в core.users. Здесь проверяется, что любая смена имени видна сразу на всех выходах API
(/me, /access, журнал, список бюджетов зрителя), а переименование бюджета ограничено ролями: владелец и админ — можно,
зритель — 403, чужой бюджет — 404.
"""
from __future__ import annotations

import sqlite3
from contextlib import closing

import pytest

from accounts_support import ALICE, BOB, NOBODY, VIEWER, make_stand


@pytest.fixture
def stand(tmp_path):
    made = make_stand(tmp_path)
    yield made
    made.close()


def access(stand):
    return stand.ok("GET", "/access", ALICE)


def person_names(data) -> dict[str, str]:
    return {u["id"]: u["name"] for u in data["users"]}


def test_rename_in_settings_is_visible_in_me_access_and_to_the_viewer(stand):
    me = stand.ok("GET", "/me", BOB)
    bob_id = me["user"]["id"]
    # 1. Боб меняет своё имя («Настройки → Моё имя» = PATCH /me)
    answer = stand.ok("PATCH", "/me", BOB, body={"name": "  Роберт   Новый  "})
    assert answer["user"]["name"] == "Роберт Новый"                       # лишние пробелы убраны
    # 2. /me самого Боба
    assert stand.ok("GET", "/me", BOB)["user"]["name"] == "Роберт Новый"
    # 3. /access у админа: «Люди», владелец бюджета, журнал
    data = access(stand)
    assert person_names(data)[bob_id] == "Роберт Новый"
    budget_b = next(b for b in data["budgets"] if b["id"] == stand.b)
    assert budget_b["owner"]["name"] == "Роберт Новый"
    audit = stand.ok("GET", "/access/audit", ALICE)["items"]
    assert any(a["action"] == "user.rename" and a["user"]["id"] == bob_id and a["user"]["name"] == "Роберт Новый"
               for a in audit)
    # 4. никакой копии имени в «Моём бюджете» Боба или в /me админа
    assert all(b["owner_name"] != "Боб" for b in stand.ok("GET", "/me", ALICE)["budgets"])
    after = access(stand)
    assert all(u["name"] != "Боб" for u in after["users"])
    assert all((b["owner"] or {}).get("name") != "Боб" for b in after["budgets"])


def test_admin_renames_a_person_in_access_and_it_shows_in_that_persons_me(stand):
    data = access(stand)
    viewer_id = next(u["id"] for u in data["users"] if u["name"] == "Зритель")
    stand.ok("PATCH", f"/access/users/{viewer_id}", ALICE, body={"name": "Зоя"})
    assert stand.ok("GET", "/me", VIEWER)["user"]["name"] == "Зоя"
    after = access(stand)
    assert person_names(after)[viewer_id] == "Зоя"
    budget_a = next(b for b in after["budgets"] if b["id"] == stand.a)
    assert [v["user"]["name"] for v in budget_a["viewers"]] == ["Зоя"]     # «кто смотрит» — то же имя


def test_viewer_of_a_foreign_budget_sees_the_new_owner_name(stand):
    before = next(b for b in stand.ok("GET", "/me", VIEWER)["budgets"] if b["id"] == stand.a)
    assert before["role"] == "viewer" and before["owner_name"] == "Владелец"
    stand.ok("PATCH", "/me", ALICE, body={"name": "Алиса Новая"})
    seen = next(b for b in stand.ok("GET", "/me", VIEWER)["budgets"] if b["id"] == stand.a)
    assert seen["owner_name"] == "Алиса Новая"
    # то же у самого владельца и у админа в чужом бюджете
    assert next(b for b in stand.ok("GET", "/me", ALICE)["budgets"] if b["id"] == stand.a)["owner_name"] == "Алиса Новая"
    mine_b = next(b for b in stand.ok("GET", "/me", ALICE)["budgets"] if b["id"] == stand.b)
    assert mine_b["role"] == "admin_view" and mine_b["owner_name"] == "Боб"
    stand.ok("PATCH", "/me", BOB, body={"name": "Боб Второй"})
    assert next(b for b in stand.ok("GET", "/me", ALICE)["budgets"] if b["id"] == stand.b)["owner_name"] == "Боб Второй"


@pytest.mark.parametrize("bad", ["   ", "\n\t", "х" * 61])
def test_bad_names_are_refused_and_the_old_one_stays(stand, bad):
    r = stand.call("PATCH", "/me", BOB, json={"name": bad})
    assert r.status_code == 422, r.text
    assert stand.ok("GET", "/me", BOB)["user"]["name"] == "Боб"
    bob_id = stand.ok("GET", "/me", BOB)["user"]["id"]
    r = stand.call("PATCH", f"/access/users/{bob_id}", ALICE, json={"name": bad})
    assert r.status_code == 422, r.text
    assert person_names(access(stand))[bob_id] == "Боб"


def test_the_name_is_never_copied_into_the_budget_file(stand):
    """Источник один: в файле бюджета нет ни имени аккаунта, ни его следов (только user_id в журнале)."""
    stand.ok("PATCH", "/me", ALICE, body={"name": "УникальноеИмяАлисы"})
    path = stand.db_file(stand.a)
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
        dump = "\n".join(conn.iterdump())
    assert "УникальноеИмяАлисы" not in dump


# ------------------------------------------------------------------ переименование бюджета
def rename(stand, who, budget, name, expect=200):
    r = stand.call("PATCH", f"/access/budgets/{budget}", who, json={"name": name})
    assert r.status_code == expect, f"{who} {budget}: {r.status_code} {r.text}"
    return r


def budget_name(stand, who, budget):
    return next(b["name"] for b in stand.ok("GET", "/me", who)["budgets"] if b["id"] == budget)


def test_owner_renames_his_budget_and_everybody_sees_it(stand):
    rename(stand, BOB, stand.b, "  Бюджет   Боба Нового ")
    assert budget_name(stand, BOB, stand.b) == "Бюджет Боба Нового"
    assert budget_name(stand, ALICE, stand.b) == "Бюджет Боба Нового"            # админ в переключателе
    data = access(stand)
    assert next(b for b in data["budgets"] if b["id"] == stand.b)["name"] == "Бюджет Боба Нового"
    assert next(u for u in data["users"] if u["name"] == "Боб")["budget"]["name"] == "Бюджет Боба Нового"
    assert any(a["action"] == "budget.rename" for a in stand.ok("GET", "/access/audit", ALICE)["items"])
    # данные бюджета (контекст запроса) тоже знают новое имя: бот и «Доступ» читают его из core, не из файла
    with stand.hub.core.read() as conn:
        from budget.access import budgets
        assert budgets.by_public_id(conn, stand.b).name == "Бюджет Боба Нового"


def test_viewer_cannot_rename_the_budget_he_only_views(stand):
    r = rename(stand, VIEWER, stand.a, "Взлом", expect=403)
    assert r.json()["error"]["details"]["reason"] == "owner_only"
    assert budget_name(stand, VIEWER, stand.a) == "Мой бюджет"


def test_a_foreign_budget_is_404_for_a_non_admin(stand):
    rename(stand, BOB, stand.a, "Чужой", expect=404)
    rename(stand, VIEWER, stand.b, "Чужой", expect=404)
    rename(stand, NOBODY, stand.a, "Чужой", expect=403)                        # не пользователь вовсе — «не приглашён»
    assert budget_name(stand, ALICE, stand.a) == "Мой бюджет"
    assert budget_name(stand, ALICE, stand.b) == "Бюджет Боба"


def test_admin_may_rename_any_budget(stand):
    rename(stand, ALICE, stand.b, "Бюджет по решению админа")
    assert budget_name(stand, BOB, stand.b) == "Бюджет по решению админа"


@pytest.mark.parametrize("bad", ["", "   ", "б" * 61])
def test_budget_name_must_be_1_to_60_characters(stand, bad):
    rename(stand, BOB, stand.b, bad, expect=422)
    assert budget_name(stand, BOB, stand.b) == "Бюджет Боба"
    rename(stand, BOB, stand.b, "б" * 60)
    assert budget_name(stand, BOB, stand.b) == "б" * 60
