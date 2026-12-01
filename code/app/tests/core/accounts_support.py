"""Стенд аккаунтов для тестов изоляции (docs/accounts.md §8.3). Без личных данных: всё выдуманное.

Два бюджета A (владелец Алиса, админ) и B (владелец Боб) с одинаковыми id объектов (people.id=1, operations.id=1 …)
и разными метками; V — viewer в A; X — пользователь без участия; N — верная подпись Telegram, но не пользователь.
Вход — подпись Mini App (initData) выдуманным токеном: так проверяется настоящий путь входа.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import time
import types
from contextlib import closing
from urllib.parse import urlencode

from fastapi.testclient import TestClient

from budget.access import budgets, users
from budget.access.policy import iter_api_routes
from budget.api.app import create_app
from budget.auth import telegram
from corelib import make_config

TOKEN = "123456:TEST-token-for-accounts-tests-only"
ALICE, BOB, VIEWER, STRANGER_USER, NOBODY = 1001, 1002, 1003, 1004, 1005
MARK = {"A": "MARKALICE", "B": "MARKBOB"}
API = "/api/v1"
TG_API = "/tg/api/v1"
SAMPLE = {"month": "2026-12", "name": "budget-2026-12-01T0900.zip", "token": "x" * 43}
QUERY = "month=2026-12&from=2026-12-01&to=2026-12-31&date=2026-12-01"


def init_data(user_id: int, token: str = TOKEN) -> str:
    fields = {"auth_date": str(int(time.time())), "query_id": "AAH",
              "user": json.dumps({"id": user_id, "first_name": f"u{user_id}"}, ensure_ascii=False)}
    fields["hash"] = telegram.sign(fields, token)
    return urlencode(fields)


def headers(user_id: int, budget: str | None = None) -> dict:
    out = {"X-Telegram-Init-Data": init_data(user_id)}
    if budget is not None:
        out["X-Budget-Id"] = budget
    return out


def build_app(tmp_path, **extra):
    config = make_config(tmp_path, tg_bot_token=TOKEN, admin_tg_id=ALICE, **extra)
    return create_app(config)


class Stand:
    """Клиент + id бюджетов + удобные вызовы от имени людей."""

    def __init__(self, client: TestClient):
        self.client = client
        self.hub = client.app.state.access
        with self.hub.core.read() as conn:
            self.alice = users.by_tg(conn, ALICE)
            self.a = budgets.default_for(conn, self.alice).public_id

    def call(self, method: str, url: str, who: int, budget: str | None = None, prefix: str = API, **kw):
        return self.client.request(method, prefix + url, headers={**headers(who, budget), **kw.pop("headers", {})},
                                   **kw)

    def ok(self, method: str, url: str, who: int, budget: str | None = None, body=None, status=(200, 201)):
        response = self.call(method, url, who, budget, json=body)
        assert response.status_code in (status if isinstance(status, tuple) else (status,)), \
            f"{method} {url}: {response.status_code} {response.text}"
        return response.json() if response.content else None

    def db_file(self, public_id: str):
        return self.hub.registry.place(public_id).db_path

    def fingerprint(self, public_id: str) -> str:
        """Содержимое файла бюджета (все строки всех таблиц): «ничего не изменилось» сравнивается по нему."""
        path = self.db_file(public_id)
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
            return hashlib.sha256("\n".join(conn.iterdump()).encode()).hexdigest()


def add_user(hub, tg_user_id: int, name: str, *, admin: bool = False) -> int:
    with hub.core.write() as conn:
        return users.create(conn, name=name, tg_user_id=tg_user_id, is_admin=admin)


def fill(stand: Stand, who: int, budget: str, mark: str) -> dict:
    """Одинаковый набор объектов с разными метками: у обоих бюджетов те же id."""
    ok = stand.ok
    meta = ok("GET", "/meta", who, budget)
    cash = meta["accounts"][0]["id"]
    category = meta["groups"][0]["categories"][0]["id"]
    account = ok("POST", "/accounts", who, budget, {"code": f"acc{mark.lower()}", "name": f"Счёт {mark}",
                                                    "kind": "bank", "currency": "KGS"})
    person = ok("POST", "/people", who, budget, {"client_id": f"person-{mark}-0001", "display_name": f"Человек {mark}",
                                                 "relation": "friend", "aliases": [f"alias{mark}"]})
    op = ok("POST", "/operations", who, budget, {"client_id": f"op-{mark}-00000001", "amount": -12300, "type": "expense",
                                                 "account_id": cash, "category_id": category,
                                                 "merchant": f"Место {mark}", "comment": f"Покупка {mark}",
                                                 "ts": "2026-12-01T08:00:00+06:00"})
    debt = ok("POST", "/debts/events", who, budget, {"client_id": f"debt-{mark}-000001", "person_id": person["id"],
                                                     "kind": "lent", "amount": 500000, "date": "2026-11-20",
                                                     "comment": f"Займ {mark}"})
    ok("POST", "/promises", who, budget, {"client_id": f"prom-{mark}-000001", "person_id": person["id"],
                                          "amount": 100000, "due_from": "2026-11-01", "due_to": "2026-11-05",
                                          "trigger": "date", "text": f"Обещание {mark}"})
    ok("POST", "/templates", who, budget, {"title": f"Шаблон {mark}", "amount": 10000, "account_id": cash,
                                           "category_id": category})
    ok("POST", "/rules", who, budget, {"pattern": f"Правило{mark}", "set_type": "expense",
                                       "set_category_id": category, "direction": "out"})
    return {"cash": cash, "category": category, "account": account["id"], "person": person["id"],
            "operation": op["operation"]["id"], "debt": debt}


def api_routes(app, prefix: str = API) -> list[tuple[str, str, str]]:
    """(метод, адрес с подставленными параметрами, политика) — все маршруты API приложения."""
    out = []
    for full, methods, policies in iter_api_routes(app):
        if full.startswith(prefix + "/") and "{rest" not in full:
            (policy,) = policies
            path = full[len(prefix):]
            for key, value in SAMPLE.items():
                path = path.replace("{" + key + "}", value)
            while "{" in path:
                start = path.index("{")
                path = path[:start] + "1" + path[path.index("}", start) + 1:]
            for method in sorted(methods):
                out.append((method, path, policy))
    return out


def request_any(stand: Stand, method: str, path: str, who: int, budget: str | None, prefix: str = API):
    """Запрос «как попало»: тело {} для записи, общие параметры периода для чтения."""
    url = path + ("?" + QUERY if method == "GET" else "")
    kwargs = {} if method in ("GET", "DELETE") else {"json": {}}
    return stand.call(method, url, who, budget, prefix=prefix, **kwargs)


def make_stand(tmp_path) -> Stand:
    client = TestClient(build_app(tmp_path))
    client.__enter__()
    stand = Stand(client)
    hub = stand.hub
    bob = add_user(hub, BOB, "Боб")
    with hub.core.write() as conn:
        budget_b = hub.create_budget(conn, "Бюджет Боба", bob, stand.alice.id, "web")
    hub.init_budget(budget_b)
    stand.b = budget_b.public_id
    viewer = add_user(hub, VIEWER, "Зритель")
    add_user(hub, STRANGER_USER, "Посторонний")
    with hub.core.write() as conn:
        stand.viewer_membership = budgets.grant_view(conn, stand.alice, budgets.by_public_id(conn, stand.a), viewer,
                                                     "web")
    stand.ids = {"A": fill(stand, ALICE, stand.a, MARK["A"]), "B": fill(stand, BOB, stand.b, MARK["B"])}
    stand.close = lambda: client.__exit__(None, None, None)
    return stand


__all__ = ["ALICE", "BOB", "VIEWER", "STRANGER_USER", "NOBODY", "MARK", "API", "TG_API", "Stand", "add_user",
           "api_routes", "build_app", "fill", "headers", "init_data", "make_stand", "request_any", "types"]
