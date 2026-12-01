"""Настройки Телеграма из приложения (п. 25): токен только принимается, бот перезапускается сам.

Сети и настоящих токенов здесь нет: проверка токена и сам бот подменены.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from urllib.parse import urlencode

import pytest
from fastapi.testclient import TestClient

from budget.api import routes_telegram
from budget.api.app import create_app
from budget.auth import telegram
from budget.bot import main as bot_main
from budget.config import load_config
from budget.errors import ApiError, ErrorCode
from budget.services import secret_store
from corelib import budget_db, make_config

API = "/api/v1"
TOKEN = "111111111:" + "A" * 35          # по виду как настоящий, но выдуманный
OTHER = "222222222:" + "B" * 35
ENV_TOKEN = "333333333:" + "C" * 35


class FakeBot:
    """Вместо polling: «работает», пока задачу не отменят, и считает, сколько ботов было одновременно."""

    def __init__(self):
        self.events: list[tuple] = []
        self.alive = 0
        self.most = 0

    async def __call__(self, state):
        config = state.config
        self.alive += 1
        self.most = max(self.most, self.alive)
        self.events.append(("start", config.tg_bot_token, tuple(sorted(config.tg_allowed_user_ids)),
                            config.tg_webapp_url))
        try:
            await asyncio.sleep(3600)
        finally:
            await asyncio.sleep(0.05)        # настоящий бот тоже закрывает соединение не мгновенно
            self.alive -= 1
            self.events.append(("stop",))

    def starts(self):
        return [e for e in self.events if e[0] == "start"]


@pytest.fixture
def fake_bot(monkeypatch):
    fake = FakeBot()
    monkeypatch.setattr(bot_main, "start_polling", fake)
    return fake


def build(db, tmp_path, verify=None, authenticator=None, **extra):
    app = create_app(make_config(tmp_path, **extra), db=db, authenticator=authenticator)

    async def accept(token):
        return "my_budget_bot"

    app.state.verify_token = verify or accept
    return app


@pytest.fixture
def client(db, tmp_path, fake_bot):
    with TestClient(build(db, tmp_path)) as test_client:
        yield test_client


def send(client, method, url, body=None, status=200, **kw):
    response = client.request(method, API + url, json=body, **kw)
    assert response.status_code == status, f"{method} {url}: {response.status_code} {response.text}"
    return response.json()


def view(client):
    return send(client, "GET", "/settings/telegram")


def put_token(client, token=TOKEN, status=200, **kw):
    return send(client, "PUT", "/settings/telegram/token", {"token": token}, status, **kw)


def add_user(client, tg_user_id: int, admin: bool = False) -> int:
    """Кого пускать, решает core.users (accounts.md §2.1) — список id больше не настройка Телеграма."""
    from budget.access import users

    with client.app.state.access.core.write() as conn:
        return users.create(conn, name=f"Тест {tg_user_id}", tg_user_id=tg_user_id, is_admin=admin)


def settle(check, timeout=3.0):
    end = time.time() + timeout
    while time.time() < end:
        if check():
            return True
        time.sleep(0.02)
    return check()


# ------------------------------------------------------------------ токен: только запись
def test_nothing_is_set_at_first(client, fake_bot):
    data = view(client)
    assert (data["token_set"], data["token_changed_at"], data["bot_username"], data["status"]) == (
        False, None, None, "disabled")
    assert fake_bot.events == [] and "token" not in " ".join(k for k in data if k not in ("token_set",
                                                                                           "token_changed_at"))


def test_saved_token_starts_the_bot_and_is_never_returned(client, fake_bot, caplog):
    with caplog.at_level(logging.DEBUG, logger="budget"):
        answer = client.put(API + "/settings/telegram/token", json={"token": f"  {TOKEN}\n"},
                            headers={"Idempotency-Key": "11111111-1111-4111-8111-111111111111"})
        data = answer.json()
        assert answer.status_code == 200 and data["token_set"] and data["enabled"]
        assert (data["bot_username"], data["status"]) == ("my_budget_bot", "running")
        assert data["token_changed_at"] == "2026-12-01T09:00:00+06:00"
        assert settle(lambda: len(fake_bot.starts()) == 1) and fake_bot.starts()[0][1] == TOKEN
        everything = answer.text + client.get(API + "/settings/telegram").text + client.get(API + "/meta").text \
            + client.get(API + "/settings").text
    for secret in (TOKEN, TOKEN.split(":")[1], TOKEN.split(":")[0]):
        assert secret not in everything and secret not in caplog.text
    with budget_db(client).read() as conn:
        dump = "\n".join(conn.iterdump())
    assert TOKEN not in dump and TOKEN.split(":")[1] not in dump


def test_token_lives_in_its_own_private_file_outside_backups(client, tmp_path):
    put_token(client)
    file = secret_store.path(tmp_path)
    assert json.loads(file.read_text(encoding="utf-8")) == {"tg_bot_token": TOKEN}
    if os.name == "posix":
        assert file.stat().st_mode & 0o777 == 0o600
    made = send(client, "POST", "/backups", status=201)
    import zipfile

    with zipfile.ZipFile(tmp_path / "backups" / made["name"]) as archive:
        assert not any("secret" in name for name in archive.namelist())
        assert all(TOKEN.encode() not in archive.read(name) for name in archive.namelist())


@pytest.mark.parametrize("bad", ["abc", "123:short", TOKEN + " x", "x" * 60])
def test_wrong_shape_is_refused_without_asking_telegram(db, tmp_path, fake_bot, bad, caplog):
    async def must_not_run(token):
        raise AssertionError("в Телеграм с таким идти незачем")

    with TestClient(build(db, tmp_path, verify=must_not_run)) as client:
        with caplog.at_level(logging.DEBUG, logger="budget"):
            answer = put_token(client, bad, 422)
    assert answer["error"]["code"] == "invalid_token" and bad not in json.dumps(answer) and bad not in caplog.text
    assert not secret_store.path(tmp_path).exists()


@pytest.mark.parametrize("body", [{"token": "y" * 500}, {"token": TOKEN, "extra": TOKEN}, {}])
def test_bad_request_does_not_echo_the_token(client, body):
    response = client.put(API + "/settings/telegram/token", json=body)
    assert response.status_code == 422 and TOKEN not in response.text and "y" * 100 not in response.text


@pytest.mark.parametrize("code,status", [(ErrorCode.INVALID_TOKEN, 422), (ErrorCode.TELEGRAM_UNAVAILABLE, 503)])
def test_rejected_or_unverified_token_is_not_saved(db, tmp_path, fake_bot, code, status):
    async def refuse(token):
        raise ApiError(code, "нет")

    with TestClient(build(db, tmp_path, verify=refuse)) as client:
        assert put_token(client, status=status)["error"]["code"] == code.value
        assert view(client)["token_set"] is False
    assert not secret_store.path(tmp_path).exists() and fake_bot.events == []


@pytest.mark.parametrize("failure,code", [("unauthorized", ErrorCode.INVALID_TOKEN),
                                          ("network", ErrorCode.TELEGRAM_UNAVAILABLE)])
def test_library_errors_never_carry_the_token_out(monkeypatch, caplog, failure, code):
    from aiogram import Bot
    from aiogram.exceptions import TelegramUnauthorizedError
    from aiogram.methods import GetMe

    async def broken(self, request_timeout=None):
        text = f"cannot reach https://api.telegram.org/bot{TOKEN}/getMe"
        if failure == "unauthorized":
            raise TelegramUnauthorizedError(method=GetMe(), message=text)
        raise OSError(text)

    monkeypatch.setattr(Bot, "get_me", broken)
    with pytest.raises(ApiError) as error:
        asyncio.run(routes_telegram.verify_with_telegram(TOKEN))
    assert error.value.code == code and TOKEN not in error.value.message
    assert error.value.__cause__ is None and TOKEN not in caplog.text


def test_log_filter_hides_a_token_it_was_not_told_about():
    record = logging.LogRecord("aiogram", logging.ERROR, __file__, 1, "bot%s/getMe failed", (OTHER,), None)
    assert bot_main.Redact(TOKEN).filter(record) and OTHER not in record.getMessage()


# ------------------------------------------------------------------ перезапуск бота
def test_changes_restart_the_bot_one_at_a_time(client, fake_bot):
    put_token(client)
    add_user(client, 42)
    add_user(client, 7)
    send(client, "PATCH", "/settings/telegram", {"miniapp_url": "https://example.org/budget/tg/"})
    data = put_token(client, OTHER)
    assert data["status"] == "running" and data["allowed_user_ids"] == [7, 42]
    assert settle(lambda: len(fake_bot.starts()) == 3)
    assert fake_bot.starts()[-1][1:] == (OTHER, (7, 42), "https://example.org/budget/tg/")
    assert fake_bot.most == 1                                   # никогда двух сразу: иначе Telegram — Conflict
    assert [e[0] for e in fake_bot.events] == ["start", "stop"] * 2 + ["start"]


def test_digest_does_not_restart_the_bot_and_is_the_same_setting(client, fake_bot):
    put_token(client)
    assert settle(lambda: len(fake_bot.starts()) == 1)
    digest = {"enabled": True, "period": "daily", "time": "20:30", "weekday": 7}
    assert send(client, "PATCH", "/settings/telegram", {"digest": digest})["digest"] == digest
    assert send(client, "GET", "/settings")["digest"] == digest
    assert len(fake_bot.starts()) == 1


def test_switching_off_and_on(client, fake_bot):
    put_token(client)
    off = send(client, "PATCH", "/settings/telegram", {"enabled": False})
    assert (off["status"], off["enabled"]) == ("disabled", False) and settle(lambda: fake_bot.alive == 0)
    assert send(client, "PATCH", "/settings/telegram", {"enabled": True})["status"] == "running"


def test_deleting_the_token_stops_the_bot(client, fake_bot):
    put_token(client)
    data = send(client, "DELETE", "/settings/telegram/token")
    assert (data["token_set"], data["bot_username"], data["status"], data["token_changed_at"]) == (
        False, None, "no_token", None)
    assert settle(lambda: fake_bot.alive == 0)


def test_crashed_bot_is_reported_without_details(db, tmp_path, monkeypatch, caplog):
    async def crash(state):
        raise RuntimeError(f"bad {TOKEN}")

    monkeypatch.setattr(bot_main, "start_polling", crash)
    with TestClient(build(db, tmp_path)) as client:
        with caplog.at_level(logging.DEBUG, logger="budget"):
            put_token(client)
            assert settle(lambda: view(client)["status"] == "error")
        assert view(client)["status_detail"] == "RuntimeError"
        assert client.get(API + "/health").status_code == 200
    assert TOKEN not in caplog.text


def test_server_can_forbid_the_bot(db, tmp_path, fake_bot):
    """TG_BOT_ENABLED=0: на компьютере разработчика бот не должен отбирать сообщения у боевого."""
    with TestClient(build(db, tmp_path, tg_bot_forced_off=True)) as client:
        data = put_token(client)
        assert (data["status"], data["enabled"], data["token_set"]) == ("disabled", False, True)
        assert "TG_BOT_ENABLED=0" in data["status_detail"]
        send(client, "PATCH", "/settings/telegram", {"enabled": True})
    assert fake_bot.events == []


@pytest.mark.parametrize("value,forced,enabled", [("0", True, False), ("false", True, False), ("", False, False),
                                                  ("1", False, True)])
def test_forced_off_only_when_written_as_off(tmp_path, value, forced, enabled):
    config = load_config(env={"TG_BOT_ENABLED": value}, env_file=tmp_path / "none")
    assert (config.tg_bot_forced_off, config.tg_bot_enabled) == (forced, enabled)


# ------------------------------------------------------------------ приложение главнее .env и помнит после перезапуска
def test_app_settings_override_env_and_survive_restart(db, tmp_path, fake_bot):
    env = dict(tg_bot_token=ENV_TOKEN, tg_bot_enabled=True, tg_allowed_user_ids=frozenset({1}))
    with TestClient(build(db, tmp_path, **env)) as client:
        assert view(client)["allowed_user_ids"] == [1] and view(client)["status"] == "running"
        put_token(client)
        add_user(client, 2)
    with TestClient(build(db, tmp_path, **env)) as client:
        assert view(client)["allowed_user_ids"] == [1, 2]
        assert client.app.state.config.tg_bot_token == TOKEN
        send(client, "DELETE", "/settings/telegram/token")
    with TestClient(build(db, tmp_path, **env)) as client:       # удалённое не воскресает из .env
        assert view(client)["token_set"] is False and client.app.state.config.tg_bot_token == ""


def test_general_settings_do_not_show_telegram_keys(client):
    put_token(client)
    assert not [k for k in send(client, "GET", "/settings") if k.startswith("tg_")]


@pytest.mark.parametrize("body", [{"allowed_user_ids": [0]}, {"allowed_user_ids": [-5]},
                                  {"allowed_user_ids": list(range(1, 30))}, {"miniapp_url": "http://example.org"},
                                  {"miniapp_url": "https://user:pass@example.org"}, {"miniapp_url": "javascript:1"},
                                  {"token": "x"}, {"digest": {"period": "never"}}])
def test_bad_values_are_refused(client, body):
    send(client, "PATCH", "/settings/telegram", body, 422)


# ------------------------------------------------------------------ Mini App
def init_data(user_id: int, token: str) -> str:
    fields = {"auth_date": str(int(time.time())), "query_id": "AAH",
              "user": json.dumps({"id": user_id, "first_name": "Тест"}, ensure_ascii=False)}
    fields["hash"] = telegram.sign(fields, token)
    return urlencode(fields)


def test_mini_app_login_follows_the_new_token_and_ids(client):
    put_token(client)
    add_user(client, 555)

    def me(user, token):
        return client.get("/tg/api/v1/me", headers={"X-Telegram-Init-Data": init_data(user, token)}).status_code

    assert (me(555, TOKEN), me(556, TOKEN), me(555, OTHER)) == (200, 403, 401)
    put_token(client, OTHER)
    assert (me(555, OTHER), me(555, TOKEN)) == (200, 401)


def test_mini_app_cannot_change_the_token_or_who_is_allowed(client):
    put_token(client)
    add_user(client, 555, admin=True)
    add_user(client, 556)
    inside = {"X-Telegram-Init-Data": init_data(555, TOKEN)}
    base = "/tg/api/v1/settings/telegram"
    assert client.get(base, headers=inside).status_code == 200
    assert client.put(base + "/token", json={"token": OTHER}, headers=inside).status_code == 403
    assert client.delete(base + "/token", headers=inside).status_code == 403
    assert client.patch(base, json={"allowed_user_ids": [1]}, headers=inside).status_code == 422
    assert client.patch(base, json={"enabled": True}, headers=inside).status_code == 200
    not_admin = client.get(base, headers={"X-Telegram-Init-Data": init_data(556, TOKEN)})
    assert not_admin.status_code == 403 and not_admin.json()["error"]["details"]["reason"] == "admin_only"
    assert view(client)["allowed_user_ids"] == [555, 556] and client.app.state.config.tg_bot_token == TOKEN


def test_foreign_site_cannot_set_the_token(client):
    response = client.put(API + "/settings/telegram/token", json={"token": TOKEN},
                          headers={"Origin": "https://evil.example"})
    assert response.status_code == 403 and view(client)["token_set"] is False
