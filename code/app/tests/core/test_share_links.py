"""Ссылка должнику (п. 24): что видно, чего не видно, и что без входа открыт только /s/.

Настоящих имён здесь нет: человек берётся из базы по порядку, «секреты» — выдуманные метки.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import uuid

import types

import pytest
from fastapi.testclient import TestClient

from budget.api import routes_share
from budget.api.app import create_app
from budget.errors import ApiError, ErrorCode
from corelib import load_json, make_config

API = "/api/v1"
SECRETS = ("ЗАМЕТКА-СЕКРЕТ", "ПСЕВДОНИМ-СЕКРЕТ", "КОММЕНТАРИЙ-СЕКРЕТ", "ОБЕЩАНИЕ-СЕКРЕТ", "ПОЛНОЕ-ИМЯ-СЕКРЕТ",
           "+996 000 111 222", "telegram_secret", "ПОМЕТКА-ССЫЛКИ-СЕКРЕТ")


def cid() -> str:
    return str(uuid.uuid4())


def send(client, method, url, body=None, status=200, **kw):
    response = client.request(method, url, json=body, **kw)
    assert response.status_code == status, f"{method} {url}: {response.status_code} {response.text}"
    return response.json() if response.content and "json" in response.headers.get("content-type", "") else None


@pytest.fixture
def fast(client):
    """Без паузы перед отказом — иначе тесты ждут зря."""
    client.app.state.share_delay = 0
    return client


@pytest.fixture
def debtor(fast):
    """Крупнейший должник из базы, набитый всем, чего должнику видеть нельзя."""
    row = send(fast, "GET", API + "/debts")["people"][0]
    pid = row["person_id"]
    person = send(fast, "GET", f"{API}/people/{pid}")["person"]
    send(fast, "PATCH", f"{API}/people/{pid}", {"version": person["version"], "notes": "ЗАМЕТКА-СЕКРЕТ",
                                                "full_name": "ПОЛНОЕ-ИМЯ-СЕКРЕТ", "phone": "+996 000 111 222",
                                                "telegram": "telegram_secret"})
    send(fast, "POST", f"{API}/people/{pid}/aliases", {"alias": "ПСЕВДОНИМ-СЕКРЕТ", "note": "ЗАМЕТКА-СЕКРЕТ"}, 201)
    send(fast, "POST", API + "/debts/events", {"client_id": cid(), "person_id": pid, "kind": "lent", "amount": 100000,
                                               "comment": "КОММЕНТАРИЙ-СЕКРЕТ", "operation": {}}, 201)
    send(fast, "POST", API + "/debts/events", {"client_id": cid(), "person_id": pid, "kind": "borrowed",
                                               "amount": 777700, "comment": "КОММЕНТАРИЙ-СЕКРЕТ"}, 201)
    send(fast, "POST", API + "/promises", {"client_id": cid(), "person_id": pid, "amount": 50000,
                                           "due_from": "2027-01-10", "text": "ОБЕЩАНИЕ-СЕКРЕТ"}, 201)
    return pid


def share(client, pid, **body):
    return send(client, "POST", f"{API}/people/{pid}/shares", body, 201)


def page(client, token, status=200):
    return send(client, "GET", f"/s/{token}/data", status=status)


# ------------------------------------------------------------------ владелец
def test_token_is_long_random_and_never_stored(fast, debtor, db):
    first, second = share(fast, debtor, note="ПОМЕТКА-ССЫЛКИ-СЕКРЕТ"), share(fast, debtor)
    assert re.fullmatch(r"[A-Za-z0-9_-]{43}", first["token"]) and first["token"] != second["token"]
    assert first["path"] == f"s/{first['token']}" and first["views"] == 0
    with db.read() as conn:
        dump = "\n".join(conn.iterdump())
    assert first["token"] not in dump and second["token"] not in dump      # и в ключах повторов, и в журнале


def test_idempotency_key_does_not_save_the_token(fast, debtor, db):
    answer = fast.post(f"{API}/people/{debtor}/shares", json={}, headers={"Idempotency-Key": cid()})
    with db.read() as conn:
        assert answer.json()["token"] not in "\n".join(conn.iterdump())


def test_list_shows_active_links_without_tokens(fast, debtor):
    made = share(fast, debtor, days=7, note="для себя")
    items = send(fast, "GET", f"{API}/people/{debtor}/shares")["items"]
    assert [(x["id"], x["token"], x["path"], x["note"]) for x in items] == [(made["id"], None, None, "для себя")]
    assert items[0]["expires_at"].startswith("2026-12-08")


@pytest.mark.parametrize("days", [0, 91, -1])
def test_lifetime_is_from_one_to_ninety_days(fast, debtor, days):
    send(fast, "POST", f"{API}/people/{debtor}/shares", {"days": days}, 422)


def test_default_lifetime_is_thirty_days(fast, debtor):
    assert share(fast, debtor)["expires_at"].startswith("2026-12-31")


def test_unknown_person_or_link(fast):
    send(fast, "POST", f"{API}/people/999999/shares", {}, 404)
    send(fast, "DELETE", f"{API}/shares/999999", status=404)


def test_meta_announces_sharing(fast):
    assert "share" in send(fast, "GET", API + "/meta")["features"]


# ------------------------------------------------------------------ что видит должник
def test_page_shows_the_debt_and_history(fast, debtor):
    data = page(fast, share(fast, debtor)["token"])
    dossier = send(fast, "GET", f"{API}/people/{debtor}")
    assert data["name"] == dossier["person"]["display_name"]
    assert data["owed_now"] == dossier["person"]["owed_to_me"]
    seen = [e for e in dossier["events"] if e["kind"] in ("lent", "repaid", "forgiven")][::-1]
    assert [(e["date"], e["kind"], e["amount"]) for e in data["events"]] == \
           [(e["date"], e["kind"], e["amount"]) for e in seen]
    totals = data["totals"]
    assert totals["lent"] - totals["repaid"] - totals["forgiven"] == data["owed_now"]
    assert data["events"][-1]["balance_after"] == data["owed_now"]       # «мой долг» остаток не искажает
    assert data["promise"] and data["reliability"]["score"] == dossier["reliability"]["score"]
    assert all(p["status"] != "cancelled" for p in data["promises"])


def test_page_has_only_allowed_fields_and_no_secrets(fast, debtor):
    data = page(fast, share(fast, debtor, note="ПОМЕТКА-ССЫЛКИ-СЕКРЕТ")["token"])
    assert set(data) == {"name", "owed_now", "as_of", "expires_at", "promise", "promises", "reliability", "totals",
                         "events", "pay"}
    assert data["pay"] is None                       # реквизиты — только если владелец включил (§4.28)
    assert all(set(e) == {"date", "kind", "amount", "balance_after"} for e in data["events"])
    assert all(set(p) == {"amount", "date_from", "date_to", "status"} for p in [data["promise"], *data["promises"]])
    assert set(data["reliability"]) == {"score", "label", "on_time_share", "avg_days"}
    assert not any(e["kind"] in ("borrowed", "repaid_by_me") for e in data["events"])
    text = json.dumps(data, ensure_ascii=False)
    for secret in SECRETS:
        assert secret not in text, secret
    assert 777700 not in [e["amount"] for e in data["events"]]


def test_page_never_mentions_other_people_or_owner_money(fast, debtor):
    text = json.dumps(page(fast, share(fast, debtor)["token"]), ensure_ascii=False)
    meta = send(fast, "GET", API + "/meta")
    for other in meta["people"]:
        if other["id"] != debtor:
            assert other["display_name"] not in text, other["id"]
    for account in meta["accounts"]:
        assert account["name"] not in text
    for income in send(fast, "GET", API + "/incomes")["items"]:
        assert income["title"] not in text
    dossier = send(fast, "GET", f"{API}/people/{debtor}")
    for item in [*dossier["events"], *dossier["promises"]]:
        for words in (item.get("comment"), item.get("text")):
            assert not words or words not in text


def test_person_without_enough_loans_has_no_rating(fast):
    made = send(fast, "POST", API + "/people", {"client_id": cid(), "display_name": "Пробный Человек"}, 201)
    data = page(fast, share(fast, made["id"])["token"])
    assert (data["owed_now"], data["reliability"], data["promise"], data["events"]) == (0, None, None, [])


def test_page_is_live(fast, debtor):
    token = share(fast, debtor)["token"]
    before = page(fast, token)["owed_now"]
    send(fast, "POST", API + "/debts/events", {"client_id": cid(), "person_id": debtor, "kind": "repaid",
                                               "amount": 12300}, 201)
    assert page(fast, token)["owed_now"] == before - 12300


def test_views_are_counted_by_data_only(fast, debtor, set_now):
    token = share(fast, debtor)["token"]
    send(fast, "GET", f"/s/{token}")                       # сама страница — не просмотр (её открывают и роботы)
    set_now("2026-12-02T18:40:00+06:00")
    page(fast, token)
    page(fast, token)
    item = send(fast, "GET", f"{API}/people/{debtor}/shares")["items"][0]
    assert (item["views"], item["last_viewed_at"]) == (2, "2026-12-02T18:40:00+06:00")


# ------------------------------------------------------------------ недействительные ссылки
GONE = {"error": {"code": "share_not_found", "message": "Ссылка недействительна.", "details": {}}}


def test_revoked_expired_unknown_and_forged_look_the_same(fast, debtor, set_now):
    revoked, expiring = share(fast, debtor), share(fast, debtor, days=1)
    send(fast, "DELETE", f"{API}/shares/{revoked['id']}", status=204)
    send(fast, "DELETE", f"{API}/shares/{revoked['id']}", status=204)          # повтор — не ошибка
    good = share(fast, debtor)["token"]
    forged = good[:-1] + ("A" if good[-1] != "A" else "B")
    set_now("2026-12-02T09:00:01+06:00")
    for token in (revoked["token"], expiring["token"], forged, "x" * 43):
        assert page(fast, token, 404) == GONE
    assert [x["id"] for x in send(fast, "GET", f"{API}/people/{debtor}/shares")["items"]] != [revoked["id"]]
    assert page(fast, good)["name"]


def test_link_dies_with_archived_person(fast, debtor):
    token = share(fast, debtor)["token"]
    person = send(fast, "GET", f"{API}/people/{debtor}")["person"]
    send(fast, "PATCH", f"{API}/people/{debtor}", {"version": person["version"], "is_archived": True})
    assert page(fast, token, 404) == GONE


@pytest.mark.parametrize("path", [
    "/s/", "/s/abc", "/s/abc/data", "/s/%2e%2e/api/v1/meta", "/s/js/store.js", "/s/js/api.js", "/s/index.html",
    "/s/share/index.html", "/s/share.js", "/s/" + "A" * 43 + "/data/extra", "/s/" + "A" * 43 + "/photo",
])
def test_nothing_else_is_reachable_under_the_public_prefix(fast, path):
    response = fast.get(path)
    assert response.status_code == 404 and response.json() == GONE, path


def raw_get(app, path: str) -> tuple[int, bytes]:
    """Запрос с путём как есть: обычные клиенты сами сворачивают «..», а злоумышленник — нет."""
    sent: list[dict] = []
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "GET", "scheme": "http",
             "path": path, "raw_path": path.encode(), "query_string": b"", "root_path": "",
             "headers": [(b"host", b"testserver")], "client": ("127.0.0.1", 50000), "server": ("testserver", 80)}

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def respond(message):
        sent.append(message)

    asyncio.run(app(scope, receive, respond))
    return sent[0]["status"], b"".join(m.get("body", b"") for m in sent[1:])


@pytest.mark.parametrize("path", [
    "/s/../api/v1/meta", "/s/../api/v1/debts", "/s/../index.html", "/s/../js/store.js", "/s/js/../index.html",
    "/s/share/../../index.html", "/s/js/..\\index.html",
])
def test_dot_segments_do_not_escape_the_public_prefix(fast, path):
    status, body = raw_get(fast.app, path)
    assert status == 404 and json.loads(body) == GONE, (path, body[:200])


@pytest.mark.parametrize("path", ["/budget/s/../api/v1/debts", "/budget/s/../js/store.js", "/budget/s/../index.html"])
def test_dot_segments_on_the_server_reach_nothing(server, path):
    status, body = raw_get(server.app, path)
    assert status == 404 and json.loads(body) == GONE, (path, body[:200])


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
def test_public_prefix_is_read_only(fast, debtor, method):
    token = share(fast, debtor)["token"]
    for path in (f"/s/{token}", f"/s/{token}/data"):
        assert fast.request(method, path).status_code == 404


def test_static_files_by_name(fast):
    for name in ("js/charts.js", "js/chartfx.js", "js/format.js"):
        response = fast.get(f"/s/{name}")
        assert response.status_code == 200 and "javascript" in response.headers["content-type"], name


def test_page_icon_is_served_and_nothing_else_next_to_it(fast, server):
    response = fast.get("/s/share/icon.svg")
    assert response.status_code == 200 and response.headers["content-type"].startswith("image/svg+xml")
    assert server.get("/budget/s/share/icon.svg").status_code == 200          # на сервере — без входа
    assert 'href="share/icon.svg"' in (fast.app.state.config.web_dir / "share" / "index.html").read_text("utf-8")
    for path in ("/s/share/index.html", "/s/share/icon.png", "/s/icon.svg", "/s/share/", "/s/favicon.ico"):
        assert fast.get(path).status_code == 404, path


def test_shared_js_does_not_pull_in_the_application(fast):
    """Три общих модуля не должны требовать других файлов приложения: их под /s/ не отдают."""
    for name in ("charts.js", "chartfx.js", "format.js"):
        imports = re.findall(r"""(?:from|import)\s*\(?\s*["']([^"']+)["']""", fast.get(f"/s/js/{name}").text)
        assert set(imports) <= {"./format.js", "./chartfx.js", "./charts.js"}, (name, imports)


@pytest.mark.parametrize("path", ["/s/share/share.css", "/s/js/format.js", "/s/nothing", "/s/" + "A" * 43 + "/data",
                                  None])
def test_headers_forbid_indexing_referrer_and_cache(fast, debtor, path):
    path = path or f"/s/{share(fast, debtor)['token']}/data"
    headers = fast.get(path).headers
    assert "noindex" in headers["x-robots-tag"] and headers["referrer-policy"] == "no-referrer"
    assert headers["cache-control"] == "no-store" and headers["x-content-type-options"] == "nosniff"
    assert "default-src 'self'" in headers["content-security-policy"]
    assert "frame-ancestors 'none'" in headers["content-security-policy"]
    assert "unsafe" not in headers["content-security-policy"]


def test_page_file_is_served_and_wrong_token_gets_404_with_it(fast, debtor, config):
    if not (config.web_dir / "share" / "index.html").is_file():
        pytest.skip("страницы должника в web/ ещё нет")
    good = fast.get(f"/s/{share(fast, debtor)['token']}")
    bad = fast.get("/s/" + "B" * 43)
    assert good.status_code == 200 and bad.status_code == 404 and good.text == bad.text
    assert "<base" not in good.text
    assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", good.text), "инлайн-скрипт не пропустит CSP"
    for asset in re.findall(r'(?:src|href)="([^"#:]+\.(?:js|css))"', good.text):
        assert fast.get(f"/s/{asset}").status_code == 200, asset


# ------------------------------------------------------------------ вход на сервере: открыт только /s/
class DenyAll:
    def authenticate(self, headers, cookies, miniapp_only=False):
        raise ApiError(ErrorCode.AUTH_REQUIRED, "Нужен вход.")


@pytest.fixture
def server(db, tmp_path):
    """Как на сервере: режим cf_access, база приложения под /budget, без JWT не пускает никуда."""
    config = make_config(tmp_path, auth_mode="cf_access", cf_team_domain="team.example", cf_aud="aud",
                         base_path="/budget")
    app = create_app(config, db=db, authenticator=DenyAll())
    app.state.share_delay = 0
    with TestClient(app) as client:
        yield client


def server_link(db, server) -> str:
    from budget.services import shares

    from budget.access import shares as access_shares

    token = shares.new_token()
    hub = server.app.state.access
    with hub.core.read() as conn:          # без входа ссылка находит бюджет через core.share_routes (§3.5)
        budget_id = conn.execute("SELECT id FROM budgets ORDER BY id LIMIT 1").fetchone()[0]
    access_shares.add_route(hub, types.SimpleNamespace(budget_id=budget_id), token)
    with db.write() as conn:
        pid = conn.execute("SELECT person_id FROM debt_events GROUP BY person_id ORDER BY COUNT(*) DESC").fetchone()[0]
        return shares.create(conn, pid, 30, None, "web", token=token)["token"]


def test_only_the_share_prefix_is_open_without_login(server, db):
    token = server_link(db, server)
    assert server.get(f"/budget/s/{token}/data").status_code == 200
    assert server.get("/budget/s/js/format.js").status_code == 200
    for path in ("/budget/", "/budget/index.html", "/budget/js/store.js", "/budget/share/index.html",
                 "/budget/api/v1/meta", "/budget/api/v1/people", "/budget/api/v1/debts",
                 "/budget/api/v1/people/1/shares", f"/s/{token}/data", f"/budget/S/{token}/data", "/budget/sx",
                 "/budget/s"):
        status = server.get(path).status_code
        assert status in (401, 403), (path, status)
    # путь Mini App без входа отдаёт только статику интерфейса — страницы должника там нет
    assert server.get(f"/budget/tg/s/{token}/data").status_code == 404
    response = server.get("/budget/s/%2e%2e/api/v1/debts")
    assert response.status_code == 404 and "people" not in response.text


def test_owner_api_needs_login(server, db):
    assert server.post("/budget/api/v1/people/1/shares", json={}).status_code in (401, 403)
    assert server.delete("/budget/api/v1/shares/1").status_code in (401, 403)


# ------------------------------------------------------------------ частота и журнал
def test_guessing_is_slowed_down(fast, debtor):
    good = share(fast, debtor)["token"]
    codes = [fast.get(f"/s/{'C' * 42}{i % 10}/data").status_code for i in range(25)]
    assert codes[:20] == [404] * 20 and set(codes[20:]) == {429}
    assert fast.get(f"/s/{good}/data").status_code == 429                # этот адрес притормаживаем целиком


def test_too_many_requests_from_one_address(fast):
    fast.app.state.share_limiter = routes_share.Limiter(per_ip=3)
    assert [fast.get("/s/js/format.js").status_code for _ in range(5)][3:] == [429, 429]


def test_limit_is_per_address_and_forgets_after_a_minute():
    clock = [0.0]
    limiter = routes_share.Limiter(per_ip=2, bad_per_ip=2, bad_total=3, clock=lambda: clock[0])
    assert [limiter.hit("a"), limiter.hit("a"), limiter.hit("a"), limiter.hit("b")] == [True, True, False, True]
    clock[0] = 61
    assert limiter.hit("a")
    assert [limiter.miss(ip) for ip in "cdef"] == [True, True, True, False]      # общий потолок неверных
    assert limiter.hit("g")                                                     # чужие неудачи других не глушат


def test_server_takes_the_address_from_cloudflare(server, db):
    token = server_link(db, server)
    server.app.state.share_limiter = routes_share.Limiter(per_ip=1)
    first = {"CF-Connecting-IP": "203.0.113.1"}
    assert server.get(f"/budget/s/{token}/data", headers=first).status_code == 200
    assert server.get(f"/budget/s/{token}/data", headers=first).status_code == 429
    assert server.get(f"/budget/s/{token}/data", headers={"CF-Connecting-IP": "203.0.113.2"}).status_code == 200


def test_tokens_never_reach_the_log(fast, debtor, caplog):
    token = share(fast, debtor)["token"]
    with caplog.at_level(logging.DEBUG, logger="budget"):
        page(fast, token)
        fast.get(f"/s/{token[:-1]}_/data")
        fast.post(f"/s/{token}/data")
        fast.get(f"/s/{token}/data", headers={"Origin": "https://evil.example", "Host": "evil.example"})
    text = "\n".join(r.getMessage() for r in caplog.records if r.name.startswith("budget"))
    assert token not in text and token[:30] not in text


def test_example_matches_the_model():
    from budget import schemas as S
    from corelib import EXAMPLES, NO_EXAMPLES

    if not EXAMPLES.is_dir():
        pytest.skip(NO_EXAMPLES)
    S.SharedPageOut.model_validate(load_json(EXAMPLES / "share.page.response.json"))
