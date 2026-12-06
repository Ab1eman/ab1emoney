"""Поток T, волна 2, часть FA «Доступ и безопасность»: T3-8 (= T5-6), T3-2…T3-7, T5-12, T5-21, T5-24, В-2, В-3.

Стенд — accounts_support (выдуманные люди и метки, вход подписью Mini App).
"""
from __future__ import annotations

import json

import pytest

from accounts_support import ALICE, API, BOB, MARK, STRANGER_USER, TG_API, VIEWER, add_user, make_stand
from budget.access import budgets, invites, user_settings, users
from budget.errors import ApiError

OUTSIDER = 7777001          # верная подпись Telegram, не пользователь


@pytest.fixture
def stand(tmp_path):
    made = make_stand(tmp_path)
    yield made
    made.close()


def link(stand, who: int, body=None, status=201) -> dict:
    response = stand.call("POST", "/me/link", who, json=body) if body is not None else stand.call("POST", "/me/link", who)
    assert response.status_code == status, response.text
    data = response.json()
    if status == 201:
        data["token"] = data["links"]["web"].rsplit("/", 1)[1]
    return data


def user(stand, tg: int):
    with stand.hub.core.read() as conn:
        return users.by_tg(conn, tg)


def audit(stand, action: str) -> list[dict]:
    with stand.hub.core.read() as conn:
        rows = conn.execute("SELECT * FROM core_audit WHERE action=? ORDER BY id", (action,)).fetchall()
    return [{**dict(r), "details": json.loads(r["details"]) if r["details"] else None} for r in rows]


def outbox(stand) -> list[dict]:
    with stand.hub.core.read() as conn:
        return user_settings.pending_tg_notices(conn)


# ------------------------------------------------------------------ T3-8 = T5-6
def test_link_for_telegram_user_adds_only_email_and_stranger_telegram_cannot_take_it(stand):
    """У Боба только Telegram: ссылка — только на почту (bind=email); чужой Telegram ею не воспользуется."""
    made = link(stand, BOB)
    assert made["links"]["telegram"] is None                        # ссылки в бота нет: Telegram у Боба уже есть
    joined = stand.call("POST", "/join", OUTSIDER, prefix=TG_API, json={"token": made["token"]})
    assert joined.status_code == 404
    assert user(stand, BOB) is not None and user(stand, OUTSIDER) is None   # вход Боба цел
    bob = user(stand, BOB)
    added, _ = invites.accept(stand.hub, made["token"], email="Bob@Example.org", channel="web")
    assert added.id == bob.id and added.email == "bob@example.org" and added.tg_user_id == BOB
    record = audit(stand, "user.link")[-1]["details"]
    assert record == {"login": "email", "action": "added", "old": None, "new": "bo***@e***.org"}
    notice = stand.ok("GET", "/me", BOB)["user"]["login_notice"]
    assert notice["login"] == "email" and notice["action"] == "added" and notice["value"] == "bo***@e***.org"
    sent = [n for n in outbox(stand) if n["tg_user_id"] == BOB]
    assert len(sent) == 1 and "bo***@e***.org" in sent[0]["text"] and "bob@example.org" not in sent[0]["text"]
    assert stand.call("DELETE", "/me/login-notice", BOB).status_code == 204
    assert stand.ok("GET", "/me", BOB)["user"]["login_notice"] is None
    with stand.hub.core.write() as conn:
        user_settings.tg_notice_sent(conn, bob.id, sent[0]["at"])
    assert not [n for n in outbox(stand) if n["tg_user_id"] == BOB]


def test_legacy_any_link_never_replaces_an_existing_login(stand):
    """Ссылки, выпущенные до исправления (bind=any), и любые без подтверждения: замена — 409, ссылка не сгорает."""
    made = link(stand, BOB)
    with stand.hub.core.write() as conn:
        conn.execute("UPDATE invites SET bind='any' WHERE for_user_id=(SELECT id FROM users WHERE tg_user_id=?)", (BOB,))
    joined = stand.call("POST", "/join", OUTSIDER, prefix=TG_API, json={"token": made["token"]})
    assert joined.status_code == 409 and joined.json()["error"]["details"]["reason"] == "login_taken_self"
    assert user(stand, BOB) is not None and user(stand, OUTSIDER) is None
    assert stand.call("GET", "/me", BOB).status_code == 200                   # Боб входит как раньше
    assert stand.call("GET", "/me", OUTSIDER).status_code == 403
    added, _ = invites.accept(stand.hub, made["token"], email="bob@example.org")   # ссылка жива для самого Боба
    assert added.tg_user_id == BOB and added.email == "bob@example.org"


def test_new_link_revokes_the_previous_ones(stand):
    first, second = link(stand, BOB), link(stand, BOB)
    with pytest.raises(ApiError) as gone:
        invites.accept(stand.hub, first["token"], email="bob@example.org")
    assert gone.value.code.value == "not_found"
    assert invites.accept(stand.hub, second["token"], email="bob@example.org")[0].email == "bob@example.org"
    assert audit(stand, "invite.create")[-1]["details"]["revoked_old"] == 1


def test_both_logins_present_needs_explicit_replace_and_old_login_is_told(stand):
    bob = user(stand, BOB)
    with stand.hub.core.write() as conn:
        conn.execute("UPDATE users SET email='bob@example.org' WHERE id=?", (bob.id,))
    assert link(stand, BOB, status=409)["error"]["details"]["reason"] == "both_linked"
    options = stand.ok("GET", "/me", BOB)["user"]["link_options"]
    assert options == {"add": None, "replace": ["email", "tg"]}
    made = link(stand, BOB, {"replace": "tg"})
    assert made["links"]["telegram"] is None or made["links"]["telegram"].endswith(made["token"])
    with pytest.raises(ApiError):                                       # почтой ссылку на замену Telegram не взять
        invites.accept(stand.hub, made["token"], email="other@example.org")
    replaced = stand.call("POST", "/join", OUTSIDER, prefix=TG_API, json={"token": made["token"]})
    assert replaced.status_code == 200, replaced.text
    assert stand.call("GET", "/me", BOB).status_code == 403                    # прежний Telegram больше не входит
    assert user(stand, OUTSIDER).id == bob.id
    record = audit(stand, "user.link")[-1]["details"]
    assert record["action"] == "replaced" and record["old"] == BOB and record["login"] == "tg"
    told = [n for n in outbox(stand) if n["tg_user_id"] == BOB]
    assert len(told) == 1 and "больше не входит" in told[0]["text"]


def test_admin_link_is_short_and_never_replaces(stand):
    with stand.hub.core.write() as conn:
        conn.execute("UPDATE users SET email=NULL WHERE tg_user_id=?", (ALICE,))
    refused = link(stand, ALICE, {"replace": "tg"}, status=403)
    assert refused["error"]["details"]["reason"] == "admin_relink"
    assert stand.ok("GET", "/me", ALICE)["user"]["link_options"] == {"add": "email", "replace": []}
    made = link(stand, ALICE)
    with stand.hub.core.read() as conn:
        row = conn.execute("SELECT * FROM invites WHERE for_user_id IS NOT NULL ORDER BY id DESC").fetchone()
    assert row["bind"] == "email"
    from datetime import datetime
    ttl = datetime.fromisoformat(row["expires_at"]) - datetime.fromisoformat(row["created_at"])
    assert ttl.total_seconds() == 3600
    with stand.hub.core.write() as conn:                                # даже ссылка «на замену» в базе — не заменит
        conn.execute("UPDATE invites SET bind='any', label=? WHERE id=?", (invites.LINK_REPLACE, row["id"]))
    joined = stand.call("POST", "/join", OUTSIDER, prefix=TG_API, json={"token": made["token"]})
    assert joined.status_code == 409
    assert user(stand, ALICE).is_admin and user(stand, OUTSIDER) is None


# ------------------------------------------------------------------ T5-21: лимит попыток — понятный ответ
def test_too_many_bad_invites_give_429_with_retry_after(stand):
    for _ in range(invites.Attempts.PER_WHO):
        assert stand.call("POST", "/join", OUTSIDER, prefix=TG_API, json={"token": "z" * 43}).status_code == 404
    limited = stand.call("POST", "/join", OUTSIDER, prefix=TG_API, json={"token": "z" * 43})
    assert limited.status_code == 429
    details = limited.json()["error"]["details"]
    assert details["reason"] == "too_many_attempts" and 3500 <= details["retry_after"] <= 3601
    assert "Подожди" in limited.json()["error"]["message"]
    other = stand.call("POST", "/join", OUTSIDER + 1, prefix=TG_API, json={"token": "z" * 43})
    assert other.status_code == 404                                          # у другого — свой счёт


def test_attempts_window_moves(stand):
    now = [0.0]
    limiter = invites.Attempts(clock=lambda: now[0])
    for _ in range(limiter.PER_WHO):
        limiter.failed("tg:1")
    with pytest.raises(ApiError):
        limiter.check("tg:1")
    now[0] += limiter.WINDOW + 1
    limiter.check("tg:1")


# ------------------------------------------------------------------ T3-3, T3-4 = T5-12
def test_admin_cannot_become_a_viewer(stand):
    alice = user(stand, ALICE)
    granted = stand.call("POST", "/access/memberships", ALICE, json={"budget": stand.b, "user_id": alice.id})
    assert granted.status_code == 422
    made = stand.ok("POST", "/access/invites", ALICE, body={"label": "просмотр", "kind": "viewer",
                                                            "grant_budget": stand.b})
    token = made["links"]["web"].rsplit("/", 1)[1]
    refused = stand.call("POST", "/join", ALICE, prefix=TG_API, json={"token": token})
    assert refused.status_code == 409 and refused.json()["error"]["details"]["reason"] == "admin_sees_all"
    with stand.hub.core.read() as conn:
        assert invites.find(conn, token) is not None                        # приглашение не сгорело


def test_new_user_invite_is_not_burnt_by_an_existing_user(stand):
    made = stand.ok("POST", "/access/invites", ALICE, body={"label": "Мама", "kind": "new_user"})
    token = made["links"]["web"].rsplit("/", 1)[1]
    refused = stand.call("POST", "/join", BOB, prefix=TG_API, json={"token": token})
    assert refused.status_code == 409 and refused.json()["error"]["details"]["reason"] == "already_user"
    with stand.hub.core.read() as conn:
        assert invites.find(conn, token) is not None
        before = users.count(conn)
    assert stand.call("POST", "/join", OUTSIDER, prefix=TG_API, json={"token": token}).status_code == 200
    with stand.hub.core.read() as conn:
        assert users.count(conn) == before + 1


# ------------------------------------------------------------------ T3-5, T3-6
def test_rename_by_admin_is_logged_as_admin(stand):
    bob = user(stand, BOB)
    stand.ok("PATCH", f"/access/users/{bob.id}", ALICE, body={"name": "Боб Новый"})
    assert audit(stand, "user.rename")[-1]["user_id"] == user(stand, ALICE).id
    stand.ok("PATCH", "/me", BOB, body={"name": "Боб Сам"})
    assert audit(stand, "user.rename")[-1]["user_id"] == bob.id


@pytest.mark.parametrize("raw, clean", [("a\u0000b", "a b"), ("‮abc", "abc"), ("x​y", "x y"),
                                        ("👨‍👩‍👧", "👨‍👩‍👧"), ("a\u0007\u001b", "a")])
def test_control_characters_are_dropped_from_names(stand, raw, clean):
    assert stand.ok("PATCH", "/me", BOB, body={"name": raw})["user"]["name"] == clean
    stand.ok("PATCH", f"/access/budgets/{stand.b}", BOB, body={"name": raw})
    with stand.hub.core.read() as conn:
        assert budgets.by_public_id(conn, stand.b).name == clean
    assert users.clean_name(raw) == clean


def test_name_of_only_control_characters_is_empty(stand):
    assert stand.call("PATCH", "/me", BOB, json={"name": "‮\u0000"}).status_code == 422


# ------------------------------------------------------------------ T3-2, В-2
def test_viewer_does_not_get_rules(stand):
    assert stand.call("GET", "/rules", VIEWER, stand.a).status_code == 403
    assert stand.call("GET", "/rules", ALICE, stand.b).status_code == 403          # админ в чужом — тоже
    assert stand.call("GET", "/rules", ALICE, stand.a).status_code == 200


def test_viewer_does_not_see_owners_free_texts(stand):
    """В-2: комментарии записей и долгов, тексты обещаний (и в прогнозе/календаре), заметки, text_aliases счетов."""
    a = stand.ids["A"]
    stand.ok("PATCH", f"/accounts/{a['account']}", ALICE, stand.a,
             {"text_aliases": ["секретнаякарта"],
              "version": stand.ok("GET", "/accounts", ALICE, stand.a)["items"][-1]["version"]})
    stand.ok("POST", "/obligations", ALICE, stand.a,
             {"title": "Подписка", "kind": "monthly", "amount": 10000, "day_of_month": 3,
              "note": "SECRETOBNOTE"})
    stand.ok("POST", "/promises", ALICE, stand.a, {"client_id": "prom-A-0000002", "person_id": a["person"],
                                                   "amount": 1000, "due_from": "2026-12-01", "due_to": "2026-12-31",
                                                   "trigger": "date", "text": "SECRETPROMISE"})
    secrets_ = (f"Покупка {MARK['A']}", f"Займ {MARK['A']}", f"Обещание {MARK['A']}", "SECRETPROMISE",
                "секретнаякарта", "SECRETOBNOTE")
    urls = ["/operations?month=2026-12", f"/people/{a['person']}", "/promises", "/accounts", "/obligations",
            "/forecast?month=2026-12", "/calendar?from=2026-12-01&to=2026-12-31", "/debts", "/reports/month?month=2026-12"]
    owner = "".join(stand.call("GET", u, ALICE, stand.a).text for u in urls)
    assert all(s in owner for s in secrets_), [s for s in secrets_ if s not in owner]
    for u in urls:
        response = stand.call("GET", u, VIEWER, stand.a)
        assert response.status_code == 200, (u, response.text)
        assert not [s for s in secrets_ if s in response.text], u
    forecast = stand.call("GET", "/forecast?month=2026-12", VIEWER, stand.a).text
    assert "обещал вернуть" in forecast and f"Человек {MARK['A']}" in forecast     # сама строка обещания осталась
    admin = "".join(stand.call("GET", u, ALICE, stand.a).text for u in urls)       # В-1: админ видит всё
    assert "SECRETPROMISE" in admin


# ------------------------------------------------------------------ В-3 = T3-7
def test_archive_revokes_debtor_link_forever(stand):
    person = stand.ids["A"]["person"]
    made = stand.ok("POST", f"/people/{person}/shares", ALICE, stand.a, {"days": 30})
    token = made["token"]
    assert stand.client.get(f"/s/{token}/data").status_code == 200
    version = stand.ok("GET", f"/people/{person}", ALICE, stand.a)["person"]["version"]
    stand.ok("PATCH", f"/people/{person}", ALICE, stand.a, {"version": version, "is_archived": True})
    assert stand.client.get(f"/s/{token}/data").status_code == 404
    version = stand.ok("GET", f"/people/{person}", ALICE, stand.a)["person"]["version"]
    stand.ok("PATCH", f"/people/{person}", ALICE, stand.a, {"version": version, "is_archived": False})
    assert stand.client.get(f"/s/{token}/data").status_code == 404                  # не ожила
    assert stand.ok("GET", f"/people/{person}/shares", ALICE, stand.a)["items"] == []
    fresh = stand.ok("POST", f"/people/{person}/shares", ALICE, stand.a, {"days": 30})["token"]
    assert stand.client.get(f"/s/{fresh}/data").status_code == 200                  # новая — работает


# ------------------------------------------------------------------ T5-24
@pytest.mark.parametrize("body", [{"enabled": "yes"}, {"promises": 1}, {"time": None}, {"enabled": None},
                                  {"time": "9:00"}, {"credit": "false"}])
def test_reminder_settings_are_strict(stand, body):
    assert stand.call("PATCH", "/me/reminders", BOB, json=body).status_code == 422


def test_reminder_settings_accept_real_values(stand):
    data = stand.ok("PATCH", "/me/reminders", BOB, body={"enabled": False, "time": "07:30"})
    assert data["enabled"] is False and data["time"] == "07:30"


# ------------------------------------------------------------------ признак «только чтение» для интерфейса
def test_me_tells_role_and_write_right_in_current_budget(stand):
    own = stand.ok("GET", "/me", VIEWER)["user"]
    assert (own["current_role"], own["can_write"]) == ("viewer", False)        # у зрителя только чужой бюджет
    viewer = stand.call("GET", "/me", VIEWER, stand.a).json()["user"]
    assert (viewer["current_role"], viewer["can_write"]) == ("viewer", False)
    admin = stand.call("GET", "/me", ALICE, stand.b).json()["user"]
    assert (admin["current_role"], admin["can_write"]) == ("admin_view", False)
    mine = stand.call("GET", "/me", ALICE, stand.a).json()["user"]
    assert (mine["current_role"], mine["can_write"]) == ("owner", True)


# ------------------------------------------------------------------ T4-8: ссылка должника — только должнику
def _person(stand, name: str) -> int:
    return stand.ok("POST", "/people", ALICE, stand.a, {"client_id": f"person-{name}-0001", "display_name": name,
                                                       "relation": "friend"})["id"]


def _event(stand, pid: int, kind: str, amount: int, n: int) -> None:
    stand.ok("POST", "/debts/events", ALICE, stand.a, {"client_id": f"ev-{pid}-{kind}-{n:04d}", "person_id": pid,
                                                       "kind": kind, "amount": amount, "date": "2026-11-20"})


def test_no_debtor_link_for_someone_i_owe(stand):
    creditor = _person(stand, "Кредитор")
    _event(stand, creditor, "borrowed", 300000, 1)                       # я взял у него — он мне не должен
    refused = stand.call("POST", f"/people/{creditor}/shares", ALICE, stand.a, json={"days": 30})
    assert refused.status_code == 422 and "ты должен" in refused.json()["error"]["details"]["fields"]["person_id"]
    _event(stand, creditor, "repaid_by_me", 300000, 2)                    # я вернул — долгов нет, ссылку можно
    assert stand.call("POST", f"/people/{creditor}/shares", ALICE, stand.a, json={"days": 30}).status_code == 201
    _event(stand, creditor, "borrowed", 100000, 3)
    assert stand.call("POST", f"/people/{creditor}/shares", ALICE, stand.a, json={"days": 30}).status_code == 422
    closed = _person(stand, "Вернувший")                                  # брал и всё вернул — история есть, можно
    _event(stand, closed, "lent", 200000, 1)
    _event(stand, closed, "repaid", 200000, 2)
    made = stand.ok("POST", f"/people/{closed}/shares", ALICE, stand.a, {"days": 30})
    page = stand.client.get(f"/s/{made['token']}/data").json()
    assert page["owed_now"] == 0 and len(page["events"]) == 2
    both = _person(stand, "Взаимный")                                    # и он мне, и я ему — показывается его долг
    _event(stand, both, "lent", 100000, 1)
    _event(stand, both, "borrowed", 500000, 2)
    assert stand.call("POST", f"/people/{both}/shares", ALICE, stand.a, json={"days": 30}).status_code == 201


# ------------------------------------------------------------------ T3-R1: добавленный вход не выбивает прежний
@pytest.fixture
def dual(tmp_path):
    """Вход и по почте (подставной Access, настоящий проверяльщик JWT), и из Mini App (подпись тестовым токеном)."""
    jwt = pytest.importorskip("jwt")
    from datetime import datetime as dt

    from cryptography.hazmat.primitives.asymmetric import rsa
    from fastapi.testclient import TestClient
    from jwt.algorithms import RSAAlgorithm

    from accounts_support import TOKEN, headers
    from budget.api import app as app_module
    from budget.auth import Authenticator, cf_access
    from corelib import make_config

    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = RSAAlgorithm.to_jwk(private.public_key(), as_dict=True) | {"kid": "k1"}
    config = make_config(tmp_path, auth_mode="cf_access", cf_team_domain="team.example.test", cf_aud="aud",
                         admin_email="admin@example.test", tg_bot_token=TOKEN)
    verifier = cf_access.Verifier("team.example.test", config.cf_auds, fetch=lambda url: {"keys": [jwk]})
    app = app_module.create_app(config, authenticator=Authenticator(config, verifier))

    class Dual:
        def mail(self, email):
            now = int(dt.now().timestamp())
            body = {"aud": "aud", "iss": "https://team.example.test", "exp": now + 600, "iat": now, "email": email}
            return {"Cf-Access-Jwt-Assertion": jwt.encode(body, private, algorithm="RS256", headers={"kid": "k1"})}

        def tg(self, tg_id):
            return headers(tg_id)

        def call(self, method, url, who: dict, **kw):
            prefix = TG_API if "X-Telegram-Init-Data" in who else API
            return self.client.request(method, prefix + url, headers=who, **kw)

        def user(self, user_id):
            with self.hub.core.read() as conn:
                return users.by_id(conn, user_id)

    with TestClient(app, base_url="https://hub.example.test") as client:
        made = Dual()
        made.client, made.hub = client, app.state.access
        with made.hub.core.write() as conn:
            made.mail_id = users.create(conn, name="Почтовый", email="mail@example.test")
            made.tg_id = users.create(conn, name="Телеграмный", tg_user_id=5550001)
            for uid in (made.mail_id, made.tg_id):
                budget = made.hub.create_budget(conn, "Свой", uid, uid, "web")
                made.hub.init_budget(budget)
        yield made


def _age(hub, user_id: int, kind: str, hours: int) -> None:
    """Сдвинуть «когда привязан» входа в прошлое (вместо ожидания 72 ч)."""
    from datetime import timedelta

    from budget import timeutil
    with hub.core.write() as conn:
        since = user_settings.login_since(conn, user_id)
        since[kind] = timeutil.to_ts(timeutil.now() - timedelta(hours=hours))
        user_settings._put(conn, user_id, user_settings.LOGIN_SINCE, since)


def test_t3r1_chain_on_email_only_account_is_closed(dual):
    owner, thief_tg = dual.mail("mail@example.test"), dual.tg(7770001)
    made = dual.call("POST", "/me/link", owner)
    assert made.status_code == 201
    token = made.json()["links"]["web"].rsplit("/", 1)[1]
    assert dual.call("POST", "/join", thief_tg, json={"token": token}).status_code == 200      # ссылка утекла
    # 1. новый вход не закрывает плашку о себе
    refused = dual.call("DELETE", "/me/login-notice", thief_tg)
    assert refused.status_code == 403 and refused.json()["error"]["details"]["reason"] == "notice_needs_old_login"
    thief_me = dual.call("GET", "/me", thief_tg).json()["user"]
    assert thief_me["login_notice"]["can_dismiss"] is False and thief_me["link_options"]["replace"] == []
    # 2. новый вход не заменяет прежний — ни сразу, ни через 73 ч (он всё равно моложе почты)
    for hours in (0, 73):
        _age(dual.hub, dual.mail_id, "tg", hours)
        tried = dual.call("POST", "/me/link", thief_tg, json={"replace": "email"})
        assert tried.status_code == 403 and tried.json()["error"]["details"]["reason"] == "login_too_new"
    assert dual.user(dual.mail_id).email == "mail@example.test"
    assert dual.call("GET", "/me", owner).status_code == 200                              # владелец не выбит
    # 3. прежний вход видит плашки (добавление и попытки замены) и может их закрыть
    notice = dual.call("GET", "/me", owner).json()["user"]["login_notice"]
    assert notice["action"] == "replace_refused" and notice["count"] == 3 and notice["can_dismiss"] is True
    with dual.hub.core.read() as conn:
        actions = [r[0] for r in conn.execute("SELECT details FROM core_audit WHERE action='user.link' "
                                              "AND details LIKE '%replace_request%'")]
    assert len(actions) == 2 and all('"login_too_new"' in a for a in actions)
    # 4. настоящий владелец со старого входа может выкинуть чужой Telegram заменой… на свой
    fix = dual.call("POST", "/me/link", owner, json={"replace": "tg"})
    assert fix.status_code == 201
    fix_token = fix.json()["links"]["web"].rsplit("/", 1)[1]
    assert dual.call("POST", "/join", dual.tg(7770002), json={"token": fix_token}).status_code == 200
    assert dual.call("GET", "/me", thief_tg).status_code == 403
    assert dual.call("DELETE", "/me/login-notice", owner).status_code == 204
    left = dual.call("GET", "/me", owner).json()["user"]["login_notice"]
    assert left is None or left["can_dismiss"] is False                        # закрыто всё, что можно почте


def test_t3r1_same_chain_on_telegram_account(dual):
    owner, thief_mail = dual.tg(5550001), dual.mail("thief@example.test")
    made = dual.call("POST", "/me/link", owner).json()
    token = made["links"]["web"].rsplit("/", 1)[1]
    assert dual.call("POST", "/join", thief_mail, json={"token": token}).status_code == 200
    assert dual.call("DELETE", "/me/login-notice", thief_mail).status_code == 403
    tried = dual.call("POST", "/me/link", thief_mail, json={"replace": "tg"})
    assert tried.status_code == 403 and tried.json()["error"]["details"]["reason"] == "login_too_new"
    assert dual.user(dual.tg_id).tg_user_id == 5550001
    with dual.hub.core.read() as conn:
        told = [n["text"] for n in user_settings.pending_tg_notices(conn) if n["tg_user_id"] == 5550001]
    assert len(told) == 2 and "привязана" in told[0] and "отклонена" in told[1]        # добавление и попытка
    # владелец своим старым Telegram выкидывает чужую почту
    assert dual.call("GET", "/me", owner).json()["user"]["link_options"]["replace"] == ["email", "tg"]
    fix = dual.call("POST", "/me/link", owner, json={"replace": "email"})
    assert fix.status_code == 201
    assert invites.accept(dual.hub, fix.json()["links"]["web"].rsplit("/", 1)[1], email="mine@example.test")
    assert dual.call("GET", "/me", thief_mail).status_code == 403
    assert dual.call("DELETE", "/me/login-notice", owner).status_code == 204


def test_t3r1_old_login_can_replace_itself_after_72h_only_if_it_was_linked(dual):
    """Вход, привязанный ссылкой, через 72 ч может заменить сам себя (сменить свой Telegram), но не старшую почту."""
    owner = dual.mail("mail@example.test")
    token = dual.call("POST", "/me/link", owner).json()["links"]["web"].rsplit("/", 1)[1]
    mine = dual.tg(7770003)
    assert dual.call("POST", "/join", mine, json={"token": token}).status_code == 200
    assert dual.call("POST", "/me/link", mine, json={"replace": "tg"}).status_code == 403
    _age(dual.hub, dual.mail_id, "tg", 73)
    assert dual.call("POST", "/me/link", mine, json={"replace": "tg"}).status_code == 201
    assert dual.call("POST", "/me/link", mine, json={"replace": "email"}).status_code == 403


# ------------------------------------------------------------------ T3-R2: в имени — хоть один видимый знак
@pytest.mark.parametrize("raw", ["‍", "‍" * 60, "ㅤ", "⠀", "ﾠ ᅟ", " ‍ㅤ "])
def test_invisible_only_names_are_refused(stand, raw):
    assert stand.call("PATCH", "/me", BOB, json={"name": raw}).status_code == 422
    assert stand.call("PATCH", f"/access/budgets/{stand.b}", BOB, json={"name": raw}).status_code == 422
    assert users.clean_name(raw) == "Без имени"


def test_combining_marks_are_capped_and_zwj_lives_only_inside_emoji(stand):
    name = stand.ok("PATCH", "/me", BOB, body={"name": "a" + "́" * 50})["user"]["name"]
    assert name == "á́"
    assert stand.ok("PATCH", "/me", BOB, body={"name": "a‍b"})["user"]["name"] == "a b"
    assert stand.ok("PATCH", "/me", BOB, body={"name": "👨‍👩‍👧"})["user"]["name"] == "👨‍👩‍👧"
