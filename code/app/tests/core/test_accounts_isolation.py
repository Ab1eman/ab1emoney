"""Тесты изоляции бюджетов — обязательные (docs/accounts.md §8.3: I, V, P, S, D). Без личных данных.

Ошибка здесь = чужие финансы на чужом экране. Каждый маршрут API проверяется по списку app.routes:
новый маршрут без политики не даст приложению стартовать (I1), а с политикой — сам попадёт в эти проверки.
"""
from __future__ import annotations

import contextvars
import logging
import sqlite3
import threading
import types
from datetime import datetime

import pytest
from fastapi import APIRouter
from fastapi.testclient import TestClient

from accounts_support import (ALICE, API, BOB, MARK, NOBODY, STRANGER_USER, TG_API, VIEWER, add_user, api_routes,
                              build_app, headers, make_stand, request_any)
from budget import personal, scope, timeutil
from budget.access import budgets, invites, setup, users
from budget.api import app as app_module
from budget.db import ReadOnlyDatabase
from budget.scope import NoBudgetContext
from corelib import make_config

DATA_POLICIES = ("read", "write", "owner")


@pytest.fixture
def stand(tmp_path):
    made = make_stand(tmp_path)
    yield made
    made.close()


def routes(stand, *policies, prefix=API):
    return [(m, p, pol) for m, p, pol in api_routes(stand.client.app, prefix) if pol in policies]


def no_marks_of(text: str, side: str) -> bool:
    return MARK[side] not in text


# ------------------------------------------------------------------ I — выбор бюджета
def test_i1_every_api_route_has_exactly_one_policy(stand):
    every = api_routes(stand.client.app) + api_routes(stand.client.app, TG_API)
    assert len(every) > 200 and {p for _, _, p in every} <= {"open", "invitee", "user", "read", "write", "owner",
                                                              "admin"}


def test_i1_app_without_policy_does_not_start(tmp_path, monkeypatch):
    rogue = APIRouter()

    @rogue.get("/rogue")
    def handler():
        return {"leak": True}

    monkeypatch.setattr(app_module, "ROUTERS", (*app_module.ROUTERS, types.SimpleNamespace(router=rogue)))
    with pytest.raises(RuntimeError, match="без политики"):
        build_app(tmp_path)


@pytest.mark.parametrize("prefix", [API, TG_API])
def test_i2_foreign_budget_header_is_404_on_every_data_route(stand, prefix):
    checked = 0
    for method, path, _ in routes(stand, *DATA_POLICIES, prefix=prefix):
        response = request_any(stand, method, path, BOB, stand.a, prefix)
        assert response.status_code == 404, (method, path, response.status_code, response.text)
        body = response.json()["error"]
        assert body["code"] == "not_found" and body["details"]["entity"] == "budget", (method, path)
        assert no_marks_of(response.text, "A"), (method, path)
        checked += 1
    assert checked > 100


def test_i3_without_header_bob_sees_only_his_budget(stand):
    for method, path, _ in routes(stand, "read"):
        response = request_any(stand, method, path, BOB, None)
        assert response.status_code < 500, (path, response.text)
        assert no_marks_of(response.text, "A"), path
    people = stand.ok("GET", "/people", BOB)["items"]
    assert [p["display_name"] for p in people] == [f"Человек {MARK['B']}"]
    assert stand.call("GET", "/people", BOB).headers["X-Budget-Id"] == stand.b


@pytest.mark.parametrize("bad", ["", " ", "b" * 13, "B" + "a" * 12, "../" + "a" * 10, "x" * 10_000,
                                 "bk3m5q7r2t4v' OR 1=1 --", "bzzzzzzzzzzzz", "%00", "b1234567890ab"])
def test_i4_garbage_budget_header_is_404_not_500(stand, bad):
    for method, path, _ in routes(stand, "read")[:12] + routes(stand, "write")[:5]:
        response = request_any(stand, method, path, ALICE, bad)
        assert response.status_code == 404, (bad[:20], path, response.status_code)
        assert response.json()["error"]["details"]["entity"] == "budget"


@pytest.mark.parametrize("prefix", [API, TG_API])
def test_i5_valid_identity_that_is_not_a_user_gets_not_invited(stand, prefix):
    for method, path, policy in api_routes(stand.client.app, prefix):
        if policy in ("open", "invitee"):
            continue
        response = request_any(stand, method, path, NOBODY, stand.a, prefix)
        assert response.status_code == 403, (method, path, response.status_code)
        assert response.json()["error"]["details"] == {"reason": "not_invited"}, (method, path)
        assert no_marks_of(response.text, "A") and no_marks_of(response.text, "B")


def test_i6_disabled_user_is_out_on_the_next_request(stand):
    assert stand.call("GET", "/people", BOB).status_code == 200
    with stand.hub.core.write() as conn:
        users.set_disabled(conn, stand.alice, users.by_tg(conn, BOB).id, True, "web")
    for prefix in (API, TG_API):
        response = stand.call("GET", "/people", BOB, prefix=prefix)
        assert response.status_code == 403 and response.json()["error"]["details"]["reason"] == "not_invited"
    assert stand.hub.bot_user(BOB) is None
    with pytest.raises(Exception):
        stand.hub.bot_ctx(BOB)


def test_i7_mini_app_path_without_signature_is_refused(stand):
    assert stand.client.get(TG_API + "/people").status_code == 401
    assert stand.client.get(TG_API + "/people", headers={"X-Budget-Id": stand.a}).status_code == 401


# ------------------------------------------------------------------ V — просмотр
def test_v1_viewer_cannot_change_anything(stand):
    before = stand.fingerprint(stand.a)
    expected = {"write": "read_only", "owner": "owner_only", "admin": "admin_only"}
    for prefix in (API, TG_API):
        for method, path, policy in routes(stand, "write", "owner", "admin", prefix=prefix):
            response = request_any(stand, method, path, VIEWER, stand.a, prefix)
            assert response.status_code == 403, (method, path, response.status_code, response.text)
            assert response.json()["error"]["details"]["reason"] == expected[policy], (method, path)
    assert stand.fingerprint(stand.a) == before


def test_v2_viewer_reads_budget_a_without_photos(stand):
    person = stand.ids["A"]["person"]
    with stand.hub.registry.open(stand.a, readonly=False).write() as conn:
        conn.execute("UPDATE people SET photo_path='photos/1-abcdef12.jpg' WHERE id=?", (person,))
    owner_view = stand.ok("GET", f"/people/{person}", ALICE, stand.a)
    assert owner_view["person"]["photo_url"]
    for method, path, _ in routes(stand, "read"):
        response = request_any(stand, method, path, VIEWER, stand.a)
        assert response.status_code in (200, 404, 422), (path, response.status_code, response.text)
        assert response.status_code != 404 or response.json()["error"]["details"].get("entity") != "budget", path
        assert no_marks_of(response.text, "B"), path
        assert "photos/" not in response.text and "/photo?" not in response.text, path
        if response.status_code == 200:
            assert response.headers["X-Budget-Cache"] == "no" and response.headers["Cache-Control"] == "no-store"
    people = stand.ok("GET", "/people", VIEWER, stand.a)["items"]
    assert [p["display_name"] for p in people] == [f"Человек {MARK['A']}"]
    assert stand.ok("GET", f"/people/{person}", VIEWER, stand.a)["person"]["photo_url"] is None
    assert stand.call("GET", f"/people/{person}/photo", VIEWER, stand.a).status_code == 403


def test_v3_viewer_connection_is_read_only_in_sqlite_itself(stand):
    with stand.hub.core.read() as conn:
        viewer = users.by_tg(conn, VIEWER)
        budget_a = budgets.by_public_id(conn, stand.a)
    ctx = stand.hub.ctx(viewer, budget_a, "viewer", "web")
    assert ctx.db.readonly
    with pytest.raises(ReadOnlyDatabase):
        with ctx.db.write():
            pass
    with ctx.db.read() as conn:
        with pytest.raises(sqlite3.OperationalError, match="readonly|read-only|query_only"):
            conn.execute("INSERT INTO settings (key, value, updated_at) VALUES ('x', '1', 'now')")
    owner_ctx = stand.hub.ctx(stand.alice, budget_a, "owner", "web")
    assert owner_ctx.db is not ctx.db and not owner_ctx.db.readonly


def test_v4_revoked_viewer_is_out_and_nothing_was_cacheable(stand):
    response = stand.call("GET", "/people", VIEWER, stand.a)
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store" and response.headers["X-Budget-Cache"] == "no"
    assert stand.call("DELETE", f"/access/memberships/{stand.viewer_membership}", ALICE).status_code == 204
    gone = stand.call("GET", "/people", VIEWER, stand.a)
    assert gone.status_code == 404 and gone.json()["error"]["details"]["entity"] == "budget"
    assert stand.call("GET", "/people", VIEWER).status_code == 404          # и без заголовка: бюджетов нет
    assert stand.ok("GET", "/me", VIEWER)["budgets"] == []


def test_v5_viewer_replaying_owners_client_id_gets_403_not_the_stored_answer(stand):
    body = {"client_id": "replay-owner-000001", "amount": -100, "type": "expense",
            "account_id": stand.ids["A"]["cash"], "category_id": stand.ids["A"]["category"]}
    stand.ok("POST", "/operations", ALICE, stand.a, body)
    replay = stand.call("POST", "/operations", VIEWER, stand.a, json=body)
    assert replay.status_code == 403 and "Idempotent-Replay" not in replay.headers
    assert replay.json()["error"]["details"]["reason"] == "read_only"


def test_v6_admin_sees_any_budget_read_only_and_it_is_logged_once_a_day(stand):
    before = stand.fingerprint(stand.b)
    bob_audit = _audit_rows(stand, stand.b)
    for method, path, _ in routes(stand, "read"):
        response = request_any(stand, method, path, ALICE, stand.b)
        assert response.status_code in (200, 404, 422), (path, response.status_code)
        assert no_marks_of(response.text, "A"), path
        assert "photos/" not in response.text
    people = stand.ok("GET", "/people", ALICE, stand.b)["items"]
    assert [p["display_name"] for p in people] == [f"Человек {MARK['B']}"]
    for method, path, policy in routes(stand, "write", "owner"):
        response = request_any(stand, method, path, ALICE, stand.b)
        assert response.status_code == 403, (method, path)
        assert response.json()["error"]["details"]["reason"] == {"write": "read_only", "owner": "owner_only"}[policy]
    assert stand.fingerprint(stand.b) == before and _audit_rows(stand, stand.b) == bob_audit
    with stand.hub.core.read() as conn:
        views = conn.execute("SELECT user_id, target FROM core_audit WHERE action='budget.admin_view'").fetchall()
    assert [tuple(v) for v in views] == [(stand.alice.id, f"budget:{stand.b}")]
    ctx = stand.hub.ctx(stand.alice, budgets.Budget(0, stand.b, "", "ok"), "admin_view", "web")
    assert ctx.db.readonly


def _audit_rows(stand, public_id) -> int:
    with stand.hub.registry.open(public_id, readonly=True).read() as conn:
        return conn.execute("SELECT count(*) FROM audit_log").fetchone()[0]


def test_v7_me_lists_all_budgets_only_for_the_admin(stand):
    alice = stand.ok("GET", "/me", ALICE)
    assert {(b["id"], b["role"]) for b in alice["budgets"]} == {(stand.a, "owner"), (stand.b, "admin_view")}
    assert alice["current_budget"] == stand.a and alice["user"]["is_admin"] is True
    bob = stand.ok("GET", "/me", BOB)
    assert [(b["id"], b["role"]) for b in bob["budgets"]] == [(stand.b, "owner")] and bob["user"]["is_admin"] is False
    viewer = stand.ok("GET", "/me", VIEWER)
    assert [(b["id"], b["role"]) for b in viewer["budgets"]] == [(stand.a, "viewer")]
    assert stand.call("GET", "/accounts", BOB, stand.a).status_code == 404
    assert stand.ok("GET", "/me", STRANGER_USER)["budgets"] == []
    assert stand.call("GET", "/accounts", STRANGER_USER).status_code == 404


# ------------------------------------------------------------------ P — доступ и приглашения
def _core_counts(stand) -> dict:
    with stand.hub.core.read() as conn:
        return {t: conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0]  # noqa: S608
                for t in ("users", "budgets", "memberships", "invites", "share_routes")}


def test_p1_invite_is_single_use_even_in_parallel(stand):
    with stand.hub.core.write() as conn:
        _, token = invites.create(conn, stand.alice, label="Мама", kind="new_user", grant_budget=stand.a)
    results, ctx = [], contextvars.copy_context()

    def accept(tg):
        try:
            results.append(invites.accept(stand.hub, token, tg_user_id=tg, name="Мама"))
        except Exception as exc:  # noqa: BLE001
            results.append(exc)

    threads = [threading.Thread(target=ctx.copy().run, args=(accept, 2000 + i)) for i in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    winners = [r for r in results if not isinstance(r, Exception)]
    assert len(winners) == 1 and len(results) == 6
    user, budget = winners[0]
    assert budget is not None and stand.hub.registry.exists(budget.public_id)
    roles = {(b["id"], b["role"]) for b in stand.ok("GET", "/me", user.tg_user_id)["budgets"]}
    assert roles == {(budget.public_id, "owner"), (stand.a, "viewer")}
    assert stand.call("GET", "/meta", user.tg_user_id).status_code == 200      # новый бюджет уже с умолчаниями


def test_p2_bad_tokens_are_refused_and_only_the_hash_is_stored(stand, caplog):
    with stand.hub.core.write() as conn:
        _, token = invites.create(conn, stand.alice, label="Папа", kind="new_user", grant_budget=None)
        _, revoked = invites.create(conn, stand.alice, label="Брат", kind="new_user", grant_budget=None)
        _, expired = invites.create(conn, stand.alice, label="Сестра", kind="new_user", grant_budget=None, days=1)
        invites.revoke(conn, stand.alice, conn.execute("SELECT id FROM invites WHERE label='Брат'").fetchone()[0], "web")
        dump = "\n".join(conn.iterdump())
    assert token not in dump and invites.token_hash(token) in dump
    with caplog.at_level(logging.DEBUG):
        for bad in (revoked, token.upper(), token.lower(), token[:-1], token + "x", "inv_" + token, "", "x" * 43):
            response = stand.call("POST", "/join", 3000, json={"token": bad})
            assert response.status_code in (404, 422), bad[:8]
            if response.status_code == 404:
                assert response.json()["error"]["details"]["entity"] == "invite"
            assert stand.call("GET", f"/join/{bad or 'x'}", 3000).status_code in (404, 422)
        timeutil.set_clock(lambda: datetime.fromisoformat("2026-12-09T09:00:00+06:00"))
        assert stand.call("POST", "/join", 3001, json={"token": expired}).status_code == 404
    ours = " | ".join(r.getMessage() for r in caplog.records if r.name.startswith("budget"))   # журнал приложения
    for secret in (token, revoked, expired):
        assert secret not in ours
    assert "/join/***" in ours


def test_p3_non_admin_owner_cannot_touch_access_anywhere(stand):
    before = _core_counts(stand)
    admin_routes = routes(stand, "admin") + routes(stand, "admin", prefix=TG_API)
    assert {p for _, p, _ in admin_routes} >= {"/access", "/access/invites", "/access/memberships",
                                               "/access/invites/1", "/access/memberships/1", "/access/users/1",
                                               "/access/audit"}
    for method, path, _ in admin_routes:
        for prefix in (API, TG_API):
            response = request_any(stand, method, path, BOB, stand.b, prefix)
            assert response.status_code == 403, (method, path)
            assert response.json()["error"]["details"]["reason"] == "admin_only"
    for body in ({"label": "Друг", "kind": "new_user"}, {"label": "Друг", "kind": "viewer", "grant_budget": stand.b}):
        assert stand.call("POST", "/access/invites", BOB, json=body).status_code == 403
    assert stand.call("POST", "/access/memberships", BOB,
                      json={"budget": stand.b, "user_id": users_id(stand, STRANGER_USER)}).status_code == 403
    assert _core_counts(stand) == before


def users_id(stand, tg):
    with stand.hub.core.read() as conn:
        return users.by_tg(conn, tg).id


def test_p4_owner_membership_and_self_disable_are_protected(stand):
    with stand.hub.core.read() as conn:
        own = conn.execute("SELECT id FROM memberships WHERE role='owner' AND budget_id="
                           "(SELECT id FROM budgets WHERE public_id=?)", (stand.a,)).fetchone()[0]
    response = stand.call("DELETE", f"/access/memberships/{own}", ALICE)
    assert response.status_code == 403 and response.json()["error"]["details"]["reason"] == "owner_membership"
    me = stand.alice.id
    response = stand.call("PATCH", f"/access/users/{me}", ALICE, json={"disabled": True})
    assert response.status_code == 403 and response.json()["error"]["details"]["reason"] == "self"
    assert stand.call("GET", "/me", ALICE).status_code == 200


def test_p5_service_tokens_and_foreign_aud(tmp_path):
    jwt = pytest.importorskip("jwt")
    from cryptography.hazmat.primitives.asymmetric import rsa
    from jwt.algorithms import RSAAlgorithm

    from budget.auth import Authenticator, cf_access

    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = RSAAlgorithm.to_jwk(private.public_key(), as_dict=True) | {"kid": "k1"}
    config = make_config(tmp_path, auth_mode="cf_access", cf_team_domain="team.example.test",
                         cf_aud="new-aud,old-aud", admin_email="owner@example.test",
                         cf_service_token_ids=frozenset({"agent-ok"}))
    verifier = cf_access.Verifier("team.example.test", config.cf_auds, fetch=lambda url: {"keys": [jwk]})
    app = app_module.create_app(config, authenticator=Authenticator(config, verifier))

    def token(**claims):
        now = int(datetime.now().timestamp())
        body = {"aud": "new-aud", "iss": "https://team.example.test", "exp": now + 600, "iat": now} | claims
        return {"Cf-Access-Jwt-Assertion": jwt.encode(body, private, algorithm="RS256", headers={"kid": "k1"})}

    with TestClient(app, base_url="https://hub.example.test") as client:
        assert client.get(API + "/me", headers=token(email="Owner@Example.test")).json()["user"]["is_admin"]
        assert client.get(API + "/me", headers=token(email="owner@example.test", aud="old-aud")).status_code == 200
        assert client.get(API + "/me", headers=token(email="owner@example.test", aud="other")).status_code == 401
        assert client.get(API + "/meta", headers=token(common_name="agent-ok")).status_code == 200
        bad = client.get(API + "/meta", headers=token(common_name="agent-unknown"))
        assert bad.status_code == 403 and bad.json()["error"]["details"]["reason"] == "not_invited"
        stranger = client.get(API + "/meta", headers=token(email="stranger@example.test"))
        assert stranger.status_code == 403 and stranger.json()["error"]["details"]["reason"] == "not_invited"


def test_p6_setup_code_makes_exactly_one_first_admin(tmp_path, caplog):
    config = make_config(tmp_path, tg_bot_token="123456:TEST-token-for-accounts-tests-only", auth_mode="cf_access",
                         cf_team_domain="team.example.test", cf_aud="aud")
    from budget.access.hub import Hub

    hub = Hub(config)
    hub.core.init()
    with caplog.at_level(logging.WARNING):
        code = setup.ensure_admin(hub)
    assert code and len(code) == 8 and setup.needed(hub)
    with hub.core.read() as conn:
        assert code not in "\n".join(conn.iterdump())
    with pytest.raises(Exception, match="не подошёл"):
        setup.claim(hub, "WRONG123", tg_user_id=7)
    assert setup.needed(hub)
    user, budget = setup.claim(hub, code.lower(), tg_user_id=7, name="Админ")
    assert user.is_admin and hub.registry.exists(budget.public_id)
    with pytest.raises(Exception, match="не подошёл"):
        setup.claim(hub, code, tg_user_id=8)
    assert setup.ensure_admin(hub) is None
    with hub.core.read() as conn:
        assert conn.execute("SELECT count(*) FROM users").fetchone()[0] == 1


def test_p6_setup_and_join_over_http(tmp_path, caplog):
    """Telegram-only установка: код из журнала → /setup; потом приглашение админа → /join."""
    config = make_config(tmp_path, tg_bot_token="123456:TEST-token-for-accounts-tests-only", auth_mode="cf_access",
                         cf_team_domain="team.example.test", cf_aud="aud")
    with caplog.at_level(logging.WARNING, logger="budget.api"):
        app = app_module.create_app(config)
    line = next(r.getMessage() for r in caplog.records if "Код первого запуска" in r.getMessage())
    code = line.split("Код первого запуска: ")[1].split(" ")[0]
    with TestClient(app) as client:
        me = {"X-Telegram-Init-Data": _sign(9001)}
        assert client.get(API + "/me", headers=me).json()["error"]["details"]["reason"] == "setup_required"
        assert client.post(API + "/setup", json={"code": "AAAAAAAA"}, headers=me).status_code == 403
        made = client.post(API + "/setup", json={"code": code, "name": "Я"}, headers=me)
        assert made.status_code == 200 and made.json()["user"]["is_admin"] and len(made.json()["budgets"]) == 1
        assert client.post(API + "/setup", json={"code": code}, headers={"X-Telegram-Init-Data": _sign(9002)}
                           ).status_code == 403
        invite = client.post(API + "/access/invites", json={"label": "Мама", "kind": "new_user"}, headers=me)
        assert invite.status_code == 201 and invite.json()["shown_once"]
        token = invite.json()["links"]["web"].rsplit("/", 1)[1]
        mom = {"X-Telegram-Init-Data": _sign(9003)}
        assert client.get(API + "/me", headers=mom).json()["error"]["details"]["reason"] == "not_invited"
        preview = client.get(API + f"/join/{token}", headers=mom).json()
        assert preview["kind"] == "new_user" and preview["invited_by"] == "Я"
        joined = client.post(API + "/join", json={"token": token}, headers=mom)
        assert joined.status_code == 200 and [b["role"] for b in joined.json()["budgets"]] == ["owner"]
        assert client.post(API + "/join", json={"token": token}, headers={"X-Telegram-Init-Data": _sign(9004)}
                           ).status_code == 404
        assert client.get(API + "/access", headers=me).status_code == 200
        assert client.get(API + "/access", headers=mom).json()["error"]["details"]["reason"] == "admin_only"


def _sign(user_id):
    from accounts_support import init_data

    return init_data(user_id, "123456:TEST-token-for-accounts-tests-only")


# ------------------------------------------------------------------ S — страница должника
def _share(stand, who, budget, person):
    return stand.ok("POST", f"/people/{person}/shares", who, budget, {"days": 30})


def test_s1_share_link_opens_only_its_own_budget(stand):
    made_a = _share(stand, ALICE, stand.a, stand.ids["A"]["person"])
    made_b = _share(stand, BOB, stand.b, stand.ids["B"]["person"])
    assert stand.ids["A"]["person"] == stand.ids["B"]["person"]           # те же id в обоих бюджетах
    page_a = stand.client.get(f"/s/{made_a['token']}/data")
    page_b = stand.client.get(f"/s/{made_b['token']}/data")
    assert page_a.status_code == page_b.status_code == 200
    assert page_a.json()["name"] == f"Человек {MARK['A']}" and MARK["B"] not in page_a.text
    assert page_b.json()["name"] == f"Человек {MARK['B']}" and MARK["A"] not in page_b.text
    assert stand.call("POST", f"/people/{stand.ids['A']['person']}/shares", VIEWER, stand.a,
                      json={"days": 30}).status_code == 403            # viewer ссылок должникам не делает


def test_s2_revoked_link_is_404_even_with_its_route_left(stand):
    made = _share(stand, ALICE, stand.a, stand.ids["A"]["person"])
    assert stand.call("DELETE", f"/shares/{made['id']}", ALICE, stand.a).status_code == 204
    with stand.hub.core.read() as conn:
        assert conn.execute("SELECT count(*) FROM share_routes").fetchone()[0] == 1
    stand.client.app.state.share_delay = 0
    assert stand.client.get(f"/s/{made['token']}/data").status_code == 404


def test_s3_route_without_link_in_the_budget_is_404(stand):
    from budget.access import shares as access_shares
    from budget.services import shares

    token = shares.new_token()
    with stand.hub.core.read() as conn:
        budget_id = budgets.by_public_id(conn, stand.a).id
    access_shares.add_route(stand.hub, types.SimpleNamespace(budget_id=budget_id), token)
    stand.client.app.state.share_delay = 0
    assert stand.client.get(f"/s/{token}/data").status_code == 404
    assert stand.client.get(f"/s/{token}").status_code == 404


def test_s_link_of_b_cannot_be_revoked_from_a(stand):
    made_b = _share(stand, BOB, stand.b, stand.ids["B"]["person"])
    stand.call("DELETE", f"/shares/{made_b['id']}", ALICE, stand.a)        # тот же номер — но это ссылка A (или 404)
    assert stand.client.get(f"/s/{made_b['token']}/data").status_code == 200


# ------------------------------------------------------------------ D — данные бюджета вне базы
def test_d1_backups_and_photos_stay_inside_their_budget_folder(stand):
    made = stand.ok("POST", "/backups", ALICE, stand.a)
    assert (stand.hub.registry.folder(stand.a) / "backups" / made["name"]).is_file()
    assert stand.call("GET", f"/backups/{made['name']}", ALICE, stand.a).status_code == 200
    assert stand.call("GET", f"/backups/{made['name']}", BOB, stand.b).status_code == 404
    assert made["name"] not in stand.call("GET", "/backups", BOB, stand.b).text
    jpeg = b"\xff\xd8\xff\xe0" + b"0" * 200
    person = stand.ids["A"]["person"]
    put = stand.call("PUT", f"/people/{person}/photo", ALICE, stand.a, files={"file": ("p.jpg", jpeg, "image/jpeg")})
    assert put.status_code == 200, put.text
    assert list((stand.hub.registry.folder(stand.a) / "photos").iterdir())
    assert not (stand.hub.registry.folder(stand.b) / "photos").exists()
    assert stand.call("GET", f"/people/{person}/photo", BOB, stand.b).status_code == 404
    assert stand.call("GET", f"/people/{person}/photo", ALICE, stand.a).status_code == 200


def test_d2_personal_json_belongs_to_its_budget(stand):
    folder_a = stand.hub.registry.folder(stand.a)
    (folder_a / "personal.json").write_text('{"income": {"trigger": "чаевые", "words": [["чаевые", "income.other"]]}}',
                                            encoding="utf-8")
    phrase = {"text": "чаевые 500"}
    in_a = stand.ok("POST", "/quick/parse", ALICE, stand.a, phrase)["drafts"][0]
    in_b = stand.ok("POST", "/quick/parse", BOB, stand.b, phrase)["drafts"][0]
    assert in_a["type"] == "income" and in_a["amount"] > 0
    assert in_b["type"] != "income"

    def outside():
        return personal.load()

    with pytest.raises(NoBudgetContext):
        contextvars.Context().run(outside)


def test_d2_audit_outside_a_budget_context_is_an_error():
    from budget.services import common

    def outside():
        conn = sqlite3.connect(":memory:")
        common.audit(conn, "web", "x", 1, "create")

    with pytest.raises(NoBudgetContext):
        contextvars.Context().run(outside)


def test_d2_audit_records_who(stand):
    stand.ok("POST", "/templates", ALICE, stand.a, {"title": "кто записал"})
    with stand.hub.registry.open(stand.a, readonly=True).read() as conn:
        row = conn.execute("SELECT actor, user_id FROM audit_log WHERE entity='templates' ORDER BY id DESC").fetchone()
    assert tuple(row) == ("miniapp", stand.alice.id)


def test_d3_background_jobs_keep_budgets_apart(stand):
    app = stand.client.app
    timeutil.set_clock(lambda: datetime.fromisoformat("2026-12-20T10:00:00+06:00"))
    with stand.hub.registry.open(stand.b, readonly=False).write() as conn:     # у Боба обещание ещё в силе
        conn.execute("UPDATE promises SET due_from='2026-12-25', due_to='2026-12-28'")
    app.state.maintenance_day = None
    app_module._maintenance(app)
    state = {}
    for side, public_id in (("A", stand.a), ("B", stand.b)):
        with stand.hub.registry.open(public_id, readonly=True).read() as conn:
            state[side] = conn.execute("SELECT status FROM promises").fetchone()[0]
    assert state == {"A": "broken", "B": "open"}
    app.state.fetch_rate = lambda url: ("2026-12-20", 880000)
    app_module.refresh_rates_everywhere(app.state)
    for public_id in (stand.a, stand.b):
        with stand.hub.registry.open(public_id, readonly=True).read() as conn:
            assert conn.execute("SELECT rate_e4 FROM rates WHERE source='nbkr' AND date='2026-12-20'").fetchone()[0] \
                == 880000


def test_services_never_open_core():
    """Сервисы бюджета не знают о core.sqlite и пакете access (accounts.md §1.4, §3.1)."""
    from pathlib import Path

    root = Path(app_module.__file__).resolve().parents[1] / "services"
    for path in root.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert "budget.access" not in text and "core.sqlite" not in text, path.name


def test_no_global_database_on_the_app(stand):
    assert not hasattr(stand.client.app.state, "db")
    state = stand.client.app.state
    with pytest.raises(AttributeError):
        state.db  # noqa: B018
    with pytest.raises(RuntimeError):
        from budget.api import common
        common.db_of(types.SimpleNamespace(state=types.SimpleNamespace()))


# ------------------------------------------------------------------ контекст бота (ядро; сами команды — B4)
def test_bot_context_follows_memberships(stand):
    from budget.errors import ApiError

    hub = stand.hub
    assert hub.bot_user(NOBODY) is None and hub.bot_user(BOB).name == "Боб"
    assert hub.bot_ctx(BOB).public_id == stand.b and hub.bot_ctx(BOB).role == "owner"
    with pytest.raises(ApiError):
        hub.bot_ctx(BOB, stand.a)                                     # чужой public_id из callback_data
    with pytest.raises(ApiError):
        hub.bot_ctx(NOBODY)
    viewer = hub.bot_user(VIEWER)
    hub.set_bot_budget(viewer, stand.a)
    ctx = hub.bot_ctx(VIEWER)
    assert (ctx.public_id, ctx.role, ctx.db.readonly) == (stand.a, "viewer", True)
    with pytest.raises(ReadOnlyDatabase):
        hub.run_in(ctx, lambda: ctx.db.write().__enter__())
    bob = hub.bot_user(BOB)
    with pytest.raises(ApiError):
        hub.set_bot_budget(bob, stand.a)
    admin = hub.bot_ctx(ALICE, stand.b)
    assert (admin.role, admin.db.readonly) == ("admin_view", True)
    targets = {ctx.public_id: tg for ctx, tg in hub.digest_targets()}
    assert targets == {stand.a: ALICE, stand.b: BOB}                 # viewer сводок не получает
    assert hub.active_tg_ids() >= {ALICE, BOB, VIEWER} and NOBODY not in hub.active_tg_ids()
    stand.ok("DELETE", f"/access/memberships/{stand.viewer_membership}", ALICE, status=204)
    with pytest.raises(ApiError):
        hub.bot_ctx(VIEWER)                                           # своего бюджета нет — доступа нет


# ------------------------------------------------------------------ ревью C1 (findings/C1.md §3, пп. 3–7)
@pytest.mark.no_budget_scope
def test_c1_3_without_the_test_scope_code_outside_api_fails_loudly(tmp_path):
    from budget.services import common

    assert scope.current() is None
    with pytest.raises(NoBudgetContext):
        personal.load()
    with pytest.raises(NoBudgetContext):
        common.audit(sqlite3.connect(":memory:"), "bot", "x", 1, "create")


def test_c1_4_meta_hides_budget_settings_from_viewers(stand):
    with stand.hub.registry.open(stand.a, readonly=False).write() as conn:
        conn.execute("INSERT INTO settings (key, value, updated_at) VALUES ('anonymous_counterparties', "
                     "'[\"Подпись Владельца\"]', '2026-12-01T09:00:00+06:00')")
    owner = stand.ok("GET", "/meta", ALICE, stand.a)["settings"]
    viewer = stand.ok("GET", "/meta", VIEWER, stand.a)["settings"]
    assert owner["anonymous_counterparties"] == ["Подпись Владельца"]
    assert viewer["anonymous_counterparties"] == [] and "Подпись Владельца" not in str(viewer)
    assert viewer["avg_window_months"] == owner["avg_window_months"]


def test_c1_5_missing_budget_file_is_refused_not_recreated_empty(stand):
    path = stand.db_file(stand.b)
    stand.hub.registry.forget(stand.b)
    for suffix in ("", "-wal", "-shm"):
        side = path.with_name(path.name + suffix)
        if side.exists():
            side.unlink()
    response = stand.call("GET", "/people", BOB)
    assert response.status_code == 403 and response.json()["error"]["details"]["reason"] == "budget_unavailable"
    assert not path.exists()
    assert stand.call("GET", "/people", ALICE).status_code == 200            # другие бюджеты работают


def test_c1_6_admin_view_is_logged_once_without_extra_writes(stand):
    for _ in range(3):
        stand.ok("GET", "/people", ALICE, stand.b)
    with stand.hub.core.read() as conn:
        assert conn.execute("SELECT count(*) FROM core_audit WHERE action='budget.admin_view'").fetchone()[0] == 1


def test_c1_7_setup_code_guessing_is_rate_limited(tmp_path, monkeypatch):
    from budget.access.hub import Hub

    monkeypatch.setattr(setup, "_fails", {})
    hub = Hub(make_config(tmp_path, auth_mode="cf_access", cf_team_domain="t.example", cf_aud="a"))
    hub.core.init()
    code = setup.ensure_admin(hub)
    for _ in range(setup.MAX_FAILS_PER_HOUR):
        with pytest.raises(Exception, match="не подошёл"):
            setup.claim(hub, "WRONGXYZ", tg_user_id=42)
    with pytest.raises(Exception) as limited:
        setup.claim(hub, code, tg_user_id=42)                 # даже верный — после 10 неверных ждать
    assert limited.value.code.value == "rate_limited"
    user, _ = setup.claim(hub, code, tg_user_id=43)           # другой человек — свой счёт
    assert user.is_admin


def test_local_admin_links_telegram_via_me_link(tmp_path):
    """Локальная установка: Telegram админу — единственный TG_ALLOWED_USER_IDS при первом запуске или /me/link → бот."""
    from accounts_support import TOKEN

    app = app_module.create_app(make_config(tmp_path, tg_bot_token=TOKEN, tg_allowed_user_ids=frozenset({7007})))
    with TestClient(app) as client:
        assert client.get(API + "/me").json()["user"]["tg_user_id"] == 7007
    hub_dir = tmp_path / "other"
    app = app_module.create_app(make_config(hub_dir, tg_bot_token=TOKEN))
    with TestClient(app) as client:
        assert client.get(API + "/me").json()["user"]["tg_user_id"] is None
        with app.state.access.core.write() as conn:
            from budget.access import core as core_module
            core_module.put_setting(conn, "tg_bot_username", "test_budget_bot")
        made = client.post(API + "/me/link").json()
        token = made["links"]["web"].rsplit("/", 1)[1]
        assert made["links"]["telegram"].endswith(f"start=inv_{token}")
        user, budget = invites.accept(app.state.access, token, tg_user_id=8008, channel="bot")
        assert budget is None and user.is_admin and user.tg_user_id == 8008
        assert client.get(API + "/me", headers=headers(8008)).json()["user"]["is_admin"]
        with pytest.raises(Exception):
            invites.accept(app.state.access, token, tg_user_id=9009, channel="bot")      # одноразовая


def test_viewer_does_not_get_contacts_of_people(stand):
    """Решение мозга по ревью C1: viewer не видит телефоны, Telegram, заметки и алиасы людей; долги и история — да.
    Админ, смотрящий чужой бюджет, и владелец — видят."""
    person = stand.ids["A"]["person"]
    secrets_ = ("+996000111222", "contact_tg_handle", "SECRETNOTE", f"alias{MARK['A']}")
    with stand.hub.registry.open(stand.a, readonly=False).write() as conn:
        conn.execute("UPDATE people SET phone=?, telegram=?, notes=? WHERE id=?", (*secrets_[:3], person))
    owner = stand.call("GET", f"/people/{person}", ALICE, stand.a).text
    assert all(s in owner for s in secrets_)
    for method, path, _ in routes(stand, "read"):
        response = request_any(stand, method, path, VIEWER, stand.a)
        assert not any(s in response.text for s in secrets_), path
    dossier = stand.ok("GET", f"/people/{person}", VIEWER, stand.a)
    assert (dossier["person"]["phone"], dossier["person"]["telegram"], dossier["person"]["notes"],
            dossier["person"]["aliases"]) == (None, None, None, [])
    assert dossier["person"]["display_name"] == f"Человек {MARK['A']}" and dossier["events"]
    debts_out = stand.ok("GET", "/debts", VIEWER, stand.a)
    assert debts_out["owed_to_me_total"] == 500000 and debts_out["people"][0]["display_name"]
    person_b = stand.ids["B"]["person"]                       # админ смотрит чужой бюджет — контакты видны
    with stand.hub.registry.open(stand.b, readonly=False).write() as conn:
        conn.execute("UPDATE people SET phone='+996000333444' WHERE id=?", (person_b,))
    admin = stand.ok("GET", f"/people/{person_b}", ALICE, stand.b)
    assert admin["person"]["phone"] == "+996000333444" and admin["person"]["aliases"]
    assert admin["person"]["photo_url"] is None
