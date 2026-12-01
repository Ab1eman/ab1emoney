"""Настройки Телеграма — уровень сервера (п. 25, docs/accounts.md §1.5, §5). Меняет только админ.

Были в settings бюджета владельца (`tg_*`), теперь в core.instance_settings; старые ключи в файле бюджета не
удаляются (нужны для отката) и новым кодом не читаются. Токен — в secrets.json (secret_store), ни в базе,
ни в ответах, ни в журналах его нет. Кого пускать, решает core.users (§2.1): список «разрешённых id» больше
не настраивается — он выводится из пользователей. Сводка (digest) — настройка бюджета, не сервера.
"""
from __future__ import annotations

import re
import sqlite3
from urllib.parse import urlsplit

from budget import timeutil
from budget.access import core, users
from budget.config import Config
from budget.errors import ApiError, ErrorCode
from budget.services import common, secret_store, settings

TOKEN_KEY = "tg_bot_token"
TOKEN_RE = re.compile(r"\d{5,20}:[A-Za-z0-9_-]{30,100}")
KEYS = ("tg_enabled", "tg_miniapp_url", "tg_bot_username", "tg_token_changed_at")


def stored(conn: sqlite3.Connection) -> dict:
    return core.all_settings(conn, "tg_")


def apply(config: Config, core_db) -> None:
    """Наложить сделанное в приложении на настройки из окружения. Чего в приложении не задавали — остаётся.

    tg_allowed_user_ids в Config — Telegram id включённых пользователей: из него до перехода бота на Gate по
    users (B4) берут меню и сводки. Решает всё равно core.users на каждый запрос.
    """
    secrets = secret_store.read(config.data_dir)
    with core_db.read() as conn:
        values = stored(conn)
        config.tg_allowed_user_ids = users.active_tg_ids(conn)
    if TOKEN_KEY in secrets:
        config.tg_bot_token = secrets[TOKEN_KEY]
    if "tg_miniapp_url" in values:
        config.tg_webapp_url = values["tg_miniapp_url"]
    if "tg_enabled" in values:
        config.tg_bot_enabled = bool(values["tg_enabled"])
    if config.tg_bot_forced_off:
        config.tg_bot_enabled = False


def view(core_conn: sqlite3.Connection, budget_conn: sqlite3.Connection | None, config: Config,
         status: tuple[str, str | None]) -> dict:
    """TelegramSettingsOut. Ни токена, ни его частей здесь нет и быть не должно."""
    values = stored(core_conn)
    digest = settings.get(budget_conn, "digest") if budget_conn is not None else dict(settings.DEFAULTS["digest"])
    return {"token_set": bool(config.tg_bot_token), "token_changed_at": values.get("tg_token_changed_at"),
            "bot_username": values.get("tg_bot_username") if config.tg_bot_token else None,
            "status": status[0], "status_detail": status[1], "enabled": config.tg_bot_enabled,
            "allowed_user_ids": sorted(users.active_tg_ids(core_conn)),
            "miniapp_url": config.tg_webapp_url or None, "digest": digest}


def check_token_format(token: str) -> str:
    token = token.strip()
    if not TOKEN_RE.fullmatch(token):
        raise ApiError(ErrorCode.INVALID_TOKEN, "Это не похоже на токен бота. Скопируй его из @BotFather целиком.")
    return token


def save_token(conn: sqlite3.Connection, config: Config, token: str, username: str | None, user_id: int | None,
               channel: str) -> None:
    """Проверенный токен. Пустая строка — удалить. conn — core."""
    secret_store.write(config.data_dir, {TOKEN_KEY: token})
    core.put_setting(conn, "tg_token_changed_at", timeutil.now_ts() if token else None)
    core.put_setting(conn, "tg_bot_username", username)
    if token and "tg_enabled" not in stored(conn) and not config.tg_bot_enabled:
        core.put_setting(conn, "tg_enabled", True)       # первый токен из приложения — значит, бот нужен
    core.audit(conn, user_id, channel, "settings.telegram", None, {"tg_bot_token": "заменён" if token else "удалён"})


def _miniapp_url(value: str) -> str:
    value = value.strip()
    if not value:
        return ""
    parts = urlsplit(value)
    if parts.scheme != "https" or not parts.netloc or "@" in parts.netloc or len(value) > 300:
        raise common.invalid({"miniapp_url": "нужен адрес вида https://…"})
    return value


def patch(conn: sqlite3.Connection, changes: dict, user_id: int | None, channel: str) -> None:
    """changes — присланные поля TelegramSettingsPatch, кроме digest (он пишется в бюджет). conn — core."""
    if changes.get("allowed_user_ids") is not None:
        raise common.invalid({"allowed_user_ids": "кого пускать, теперь решают приглашения: «Настройки → Доступ»"},
                             "Список Telegram id больше не настраивается — пригласи человека ссылкой.")
    if changes.get("enabled") is not None:
        core.put_setting(conn, "tg_enabled", bool(changes["enabled"]))
    if "miniapp_url" in changes:
        core.put_setting(conn, "tg_miniapp_url", _miniapp_url(changes["miniapp_url"] or ""))
    shown = {k: v for k, v in changes.items() if k in ("enabled", "miniapp_url") and v is not None}
    core.audit(conn, user_id, channel, "settings.telegram", None, {"telegram": sorted(changes), **shown})


def copy_from_budget(core_conn: sqlite3.Connection, budget_conn: sqlite3.Connection) -> list[str]:
    """Перенос (§6.1 п. 5): tg_* из settings бюджета владельца → instance_settings. Сами строки в бюджете остаются."""
    import json

    moved = []
    for r in budget_conn.execute("SELECT key, value FROM settings WHERE key LIKE 'tg\\_%' ESCAPE '\\'"):
        if r[0] in KEYS:
            core.put_setting(core_conn, r[0], json.loads(r[1]))
            moved.append(r[0])
    return moved
