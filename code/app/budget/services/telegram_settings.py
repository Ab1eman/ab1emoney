"""Настройки Телеграма из приложения (п. 25, contract.md §4.17).

Что задано в приложении, главнее .env: токен — в secret_store, остальное — в таблице settings (в обычные
/settings не показывается). apply() переносит это в Config — из него читают бот и проверка подписи Mini App.
"""
from __future__ import annotations

import json
import re
import sqlite3
from urllib.parse import urlsplit

from budget import timeutil
from budget.config import Config
from budget.errors import ApiError, ErrorCode
from budget.services import common, secret_store, settings

TOKEN_KEY = "tg_bot_token"
TOKEN_RE = re.compile(r"\d{5,20}:[A-Za-z0-9_-]{30,100}")
MAX_IDS = 20


def _stored(conn: sqlite3.Connection) -> dict:
    rows = conn.execute("SELECT key, value FROM settings WHERE key LIKE 'tg\\_%' ESCAPE '\\'")
    return {r["key"]: json.loads(r["value"]) for r in rows}


def apply(config: Config, db) -> None:
    """Наложить сделанное в приложении на настройки из окружения. Чего в приложении не задавали — остаётся."""
    secrets = secret_store.read(config.data_dir)
    with db.read() as conn:
        stored = _stored(conn)
    if TOKEN_KEY in secrets:
        config.tg_bot_token = secrets[TOKEN_KEY]
    if "tg_allowed_user_ids" in stored:
        config.tg_allowed_user_ids = frozenset(stored["tg_allowed_user_ids"])
    if "tg_miniapp_url" in stored:
        config.tg_webapp_url = stored["tg_miniapp_url"]
    if "tg_enabled" in stored:
        config.tg_bot_enabled = bool(stored["tg_enabled"])
    if config.tg_bot_forced_off:
        config.tg_bot_enabled = False


def view(conn: sqlite3.Connection, config: Config, status: tuple[str, str | None]) -> dict:
    """TelegramSettingsOut. Ни токена, ни его частей здесь нет и быть не должно."""
    stored = _stored(conn)
    return {"token_set": bool(config.tg_bot_token), "token_changed_at": stored.get("tg_token_changed_at"),
            "bot_username": stored.get("tg_bot_username") if config.tg_bot_token else None,
            "status": status[0], "status_detail": status[1], "enabled": config.tg_bot_enabled,
            "allowed_user_ids": sorted(config.tg_allowed_user_ids),
            "miniapp_url": config.tg_webapp_url or None, "digest": settings.get(conn, "digest")}


def check_token_format(token: str) -> str:
    token = token.strip()
    if not TOKEN_RE.fullmatch(token):
        raise ApiError(ErrorCode.INVALID_TOKEN, "Это не похоже на токен бота. Скопируй его из @BotFather целиком.")
    return token


def save_token(conn: sqlite3.Connection, config: Config, token: str, username: str | None, actor: str) -> None:
    """Проверенный токен. Пустая строка — удалить."""
    secret_store.write(config.data_dir, {TOKEN_KEY: token})
    settings.put(conn, "tg_token_changed_at", timeutil.now_ts() if token else None)
    settings.put(conn, "tg_bot_username", username)
    if token and "tg_enabled" not in _stored(conn) and not config.tg_bot_enabled:
        settings.put(conn, "tg_enabled", True)       # первый токен из приложения — значит, бот нужен
    common.audit(conn, actor, "settings", 0, "update", {"tg_bot_token": "заменён" if token else "удалён"})


def _miniapp_url(value: str) -> str:
    value = value.strip()
    if not value:
        return ""
    parts = urlsplit(value)
    if parts.scheme != "https" or not parts.netloc or "@" in parts.netloc or len(value) > 300:
        raise common.invalid({"miniapp_url": "нужен адрес вида https://…"})
    return value


def patch(conn: sqlite3.Connection, changes: dict, actor: str) -> None:
    """changes — только присланные поля TelegramSettingsPatch."""
    if changes.get("enabled") is not None:
        settings.put(conn, "tg_enabled", bool(changes["enabled"]))
    ids = changes.get("allowed_user_ids")
    if ids is not None:
        if len(ids) > MAX_IDS or any(not 0 < i < 10**16 for i in ids):
            raise common.invalid({"allowed_user_ids": f"числовые Telegram id, не больше {MAX_IDS}"})
        settings.put(conn, "tg_allowed_user_ids", sorted(set(ids)))
    if "miniapp_url" in changes:
        settings.put(conn, "tg_miniapp_url", _miniapp_url(changes["miniapp_url"] or ""))
    if changes.get("digest") is not None:
        settings.patch(conn, {"digest": changes["digest"]}, actor)
    shown = {k: v for k, v in changes.items() if k in ("enabled", "miniapp_url") and v is not None}
    common.audit(conn, actor, "settings", 0, "update", {"telegram": sorted(changes), **shown})
