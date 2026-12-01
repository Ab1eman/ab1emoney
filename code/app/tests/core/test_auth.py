"""Вход (§3) и защита браузера. Токен бота и ключи здесь выдуманные, только для тестов."""
from __future__ import annotations

import json
import time
from urllib.parse import urlencode

import pytest
from fastapi.testclient import TestClient

from budget.api.app import create_app
from budget.auth import Authenticator, cf_access, lan_pin, telegram
from budget.config import ConfigError, load_config
from budget.errors import ApiError, ErrorCode
from corelib import make_config

TEST_TOKEN = "111111:TEST-token-for-unit-tests-only"
OWNER = 424242
API = "/api/v1"


def init_data(user_id=OWNER, token=TEST_TOKEN, age=0, **extra) -> str:
    fields = {"auth_date": str(int(time.time()) - age), "query_id": "AAH",
              "user": json.dumps({"id": user_id, "first_name": "Тест"}, ensure_ascii=False), **extra}
    fields["hash"] = telegram.sign(fields, token)
    return urlencode(fields)


def app_client(db, tmp_path, base_url="http://testserver", **config):
    return TestClient(create_app(make_config(tmp_path, **config), db=db), base_url=base_url)


# ---------------------------------------------------------------- Telegram
def test_signature_algorithm_matches_documentation():
    """secret = HMAC(key='WebAppData', msg=токен); hash = HMAC(secret, data_check_string)."""
    import hashlib
    import hmac

    fields = {"b": "2", "a": "1", "signature": "x", "hash": "ignored"}
    assert telegram.data_check_string(fields) == "a=1\nb=2\nsignature=x"
    secret = hmac.new(b"WebAppData", TEST_TOKEN.encode(), hashlib.sha256).digest()
    expected = hmac.new(secret, b"a=1\nb=2\nsignature=x", hashlib.sha256).hexdigest()
    assert telegram.sign(fields, TEST_TOKEN) == expected


@pytest.mark.parametrize("data,reason", [
    (init_data(token="222:other"), "чужой токен"),
    (init_data(age=90_000), "старые данные"),
    (init_data(age=-3600), "из будущего"),
    (init_data() + "&auth_date=1", "поле дважды"),
    (init_data().replace("query_id=AAH", "query_id=BBB"), "подменили поле"),
    ("hash=abc", "мусор"), ("", "пусто"),
])
def test_bad_init_data_rejected(data, reason):
    with pytest.raises(ApiError) as error:
        telegram.verify_init_data(data, TEST_TOKEN, 86400, time.time())
    assert error.value.code == ErrorCode.AUTH_INVALID, reason


def test_miniapp_access(db, tmp_path):
    with app_client(db, tmp_path, tg_bot_token=TEST_TOKEN, tg_allowed_user_ids=frozenset({OWNER})) as client:
        ok = client.get("/tg/api/v1/me", headers={"X-Telegram-Init-Data": init_data(signature="abc")})
        assert ok.status_code == 200 and ok.json()["auth_mode"] == "telegram"
        assert ok.json()["user"]["tg_user_id"] == OWNER
        # на пути Mini App без подписи нельзя, даже в режиме local
        assert client.get("/tg/api/v1/me").json()["error"]["code"] == "auth_required"
        assert client.get("/tg/api/v1/health").status_code == 200
        stranger = client.get(API + "/me", headers={"X-Telegram-Init-Data": init_data(user_id=7)})
        assert stranger.status_code == 403 and stranger.json()["error"]["details"] == {"reason": "not_invited"}
        forged = client.get(API + "/me", headers={"X-Telegram-Init-Data": "user=%7B%7D&hash=00"})
        assert forged.status_code == 401


def test_miniapp_with_empty_allow_list_lets_nobody_in(db, tmp_path):
    with app_client(db, tmp_path, tg_bot_token=TEST_TOKEN) as client:
        assert client.get(API + "/me", headers={"X-Telegram-Init-Data": init_data()}).status_code == 403


def test_miniapp_actor_in_audit(db, tmp_path):
    with app_client(db, tmp_path, tg_bot_token=TEST_TOKEN, tg_allowed_user_ids=frozenset({OWNER})) as client:
        out = client.put("/tg/api/v1/months/2026-12/plan", json={"saved_amount": 100},
                         headers={"X-Telegram-Init-Data": init_data()})
        assert out.status_code == 200, out.text
    with db.read() as conn:
        assert conn.execute("SELECT actor FROM audit_log WHERE entity='month_plans'").fetchone()[0] == "miniapp"


# ---------------------------------------------------------------- режим local и браузер
def test_local_mode_refuses_foreign_host(db, tmp_path):
    """DNS rebinding: чужой домен, указывающий на 127.0.0.1, данных не получает."""
    with app_client(db, tmp_path) as client:
        for host in ("evil.example", "evil.example:8077", "192.168.1.5:8077"):
            response = client.get(API + "/debts", headers={"Host": host})
            assert response.status_code == 403, host
            assert client.get("/", headers={"Host": host}).status_code == 403
        for host in ("127.0.0.1:8077", "localhost:8077", "[::1]:8077"):
            assert client.get(API + "/debts", headers={"Host": host}).status_code == 200, host


def test_cross_site_writes_are_blocked(db, tmp_path):
    with app_client(db, tmp_path, base_url="http://127.0.0.1:8077") as client:
        body = {"saved_amount": 1}
        for headers in ({"Origin": "https://evil.example"}, {"Origin": "null"}, {"Origin": "http://127.0.0.1:9999"},
                        {"Sec-Fetch-Site": "cross-site"}):
            assert client.put(API + "/months/2026-12/plan", json=body, headers=headers).status_code == 403, headers
            upload = client.post(API + "/imports", files={"file": ("a.xls", b"x")}, headers=headers)
            assert upload.status_code == 403, headers
        own = {"Origin": "http://127.0.0.1:8077", "Sec-Fetch-Site": "same-origin"}
        assert client.put(API + "/months/2026-12/plan", json=body, headers=own).status_code == 200


def test_static_and_base_path(db, tmp_path):
    with app_client(db, tmp_path, base_path="/budget") as client:
        index = client.get("/budget/")
        assert index.status_code == 200 and '<base href="/budget/">' in index.text
        assert '<base href="/budget/tg/">' in client.get("/budget/tg/").text
        script = client.get("/budget/js/app.js")
        assert script.status_code == 200 and script.headers["content-type"].startswith("text/javascript")
        assert client.get("/budget/api/v1/health").status_code == 200
        assert client.get("/budget", follow_redirects=False).status_code == 307
        assert client.get("/budget/../budget/config.py").status_code == 404
        assert client.get("/budget/%2e%2e/requirements.txt").status_code == 404


def test_local_mode_must_stay_on_loopback(tmp_path):
    with pytest.raises(ConfigError):
        make_config(tmp_path, host="0.0.0.0").check_safety()
    with pytest.raises(ConfigError):
        make_config(tmp_path, auth_mode="lan_pin", host="0.0.0.0", lan_pin="12", secret_key="s" * 40).check_safety()
    with pytest.raises(ConfigError):
        make_config(tmp_path, auth_mode="cf_access").check_safety()
    make_config(tmp_path, auth_mode="lan_pin", host="0.0.0.0", lan_pin="123456", secret_key="s" * 40).check_safety()


def test_env_file_and_secrets_are_masked(tmp_path):
    env = tmp_path / ".env"
    env.write_text("BUDGET_PORT=9001   # порт\nTG_BOT_TOKEN=123:abc\nBUDGET_BASE_PATH=budget/\n"
                   "BUDGET_DATA_DIR=\nTG_ALLOWED_USER_IDS=1, 2\n", encoding="utf-8")
    config = load_config(env={}, env_file=env)
    assert (config.port, config.base_path, config.tg_allowed_user_ids) == (9001, "/budget", frozenset({1, 2}))
    assert config.tg_bot_token == "123:abc" and "123:abc" not in repr(config)


# ---------------------------------------------------------------- PIN
PIN_CONFIG = dict(auth_mode="lan_pin", host="0.0.0.0", lan_pin="482915", secret_key="k" * 40)


def test_pin_flow(db, tmp_path):
    with app_client(db, tmp_path, base_url="http://192.168.1.10:8077", **PIN_CONFIG) as client:
        assert client.get(API + "/debts").json()["error"]["code"] == "auth_required"
        assert client.get("/").status_code == 200                      # оболочка с полем PIN открыта
        assert client.get(API + "/health").status_code == 200
        bad = client.post(API + "/auth/pin", json={"pin": "000000"})
        assert bad.status_code == 401 and bad.json()["error"]["code"] == "auth_invalid"
        ok = client.post(API + "/auth/pin", json={"pin": "482915"})
        cookie = ok.headers["set-cookie"].lower()
        assert ok.status_code == 200 and "httponly" in cookie and "samesite=strict" in cookie
        assert client.get(API + "/debts").status_code == 200
        client.cookies.clear()
        client.cookies.set(lan_pin.COOKIE_NAME, "9999999999.deadbeef")
        assert client.get(API + "/debts").json()["error"]["code"] == "auth_invalid"


def test_pin_pause_after_five_mistakes(db, tmp_path):
    with app_client(db, tmp_path, base_url="http://192.168.1.10:8077", **PIN_CONFIG) as client:
        for _ in range(5):
            client.post(API + "/auth/pin", json={"pin": "111111"})
        blocked = client.post(API + "/auth/pin", json={"pin": "482915"})
        assert blocked.status_code == 401 and blocked.json()["error"]["details"]["retry_after"] > 500


def test_pin_cookie_expires_and_dies_with_pin_change():
    cookie = lan_pin.make_cookie("k" * 40, "482915", now=1000)
    assert lan_pin.cookie_ok(cookie, "k" * 40, "482915", now=2000)
    assert not lan_pin.cookie_ok(cookie, "k" * 40, "482915", now=1000 + 31 * 86400)
    assert not lan_pin.cookie_ok(cookie, "k" * 40, "111111", now=2000)
    assert not lan_pin.cookie_ok(cookie, "x" * 40, "482915", now=2000)


def test_pin_total_limit_across_clients():
    guard = lan_pin.PinGuard(clock=lambda: 100.0)
    for n in range(lan_pin.MAX_FAILS_TOTAL):
        with pytest.raises(ApiError):
            guard.check(f"10.0.0.{n}", "000000", "482915")
    with pytest.raises(ApiError) as error:
        guard.check("10.0.1.1", "482915", "482915")
    assert error.value.details["retry_after"] > 0


# ---------------------------------------------------------------- Cloudflare Access
@pytest.fixture(scope="module")
def keys():
    from cryptography.hazmat.primitives.asymmetric import rsa
    from jwt.algorithms import RSAAlgorithm

    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = json.loads(RSAAlgorithm.to_jwk(private.public_key()))
    jwk["kid"] = "test-key"
    return private, {"keys": [jwk]}


def token(private, **claims):
    import jwt

    base = {"aud": "test-aud", "iss": "https://team.example.test", "exp": int(time.time()) + 600,
            "email": "owner@example.test"}
    return jwt.encode({**base, **claims}, private, algorithm="RS256", headers={"kid": "test-key"})


def test_cf_access(db, tmp_path, keys):
    private, certs = keys
    config = make_config(tmp_path, auth_mode="cf_access", cf_team_domain="team.example.test", cf_aud="test-aud",
                         admin_email="owner@example.test")
    verifier = cf_access.Verifier("team.example.test", "test-aud", fetch=lambda url: certs)
    app = create_app(config, db=db, authenticator=Authenticator(config, verifier))
    with TestClient(app, base_url="https://hub.example.test") as client:
        header = {"Cf-Access-Jwt-Assertion": token(private)}
        ok = client.get(API + "/me", headers=header)
        assert ok.status_code == 200 and ok.json()["user"]["email"] == "owner@example.test"
        assert client.get("/", headers=header).status_code == 200
        assert client.get("/").status_code == 401                  # на сервере закрыта и статика
        assert client.get(API + "/health").status_code == 200
        for bad in (token(private, aud="other"), token(private, iss="https://evil.test"),
                    token(private, exp=int(time.time()) - 600), token(private, nbf=int(time.time()) + 600),
                    "not.a.jwt"):
            assert client.get(API + "/me", headers={"Cf-Access-Jwt-Assertion": bad}).status_code == 401


def test_cf_access_rejects_hmac_signed_token(keys):
    import jwt

    _, certs = keys
    verifier = cf_access.Verifier("team.example.test", "test-aud", fetch=lambda url: certs)
    forged = jwt.encode({"aud": "test-aud", "iss": "https://team.example.test", "exp": int(time.time()) + 60},
                        "s" * 64, algorithm="HS256", headers={"kid": "test-key"})
    with pytest.raises(ApiError):
        verifier.verify(forged)
