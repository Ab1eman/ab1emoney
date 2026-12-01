"""Вход (contract.md §3). Заголовок X-Telegram-Init-Data → Mini App; иначе режим BUDGET_AUTH_MODE."""
from __future__ import annotations

import time
from dataclasses import dataclass

from budget.auth import cf_access, lan_pin, telegram
from budget.config import Config
from budget.errors import ApiError, ErrorCode

TG_HEADER = "x-telegram-init-data"


@dataclass(frozen=True)
class Identity:
    """Подтверждённая личность (кто пришёл), ещё не пользователь. Кого пускать, решает core.users
    (budget.access.users.resolve, docs/accounts.md §2.1): здесь списков разрешённых нет."""
    auth_mode: str              # local | lan_pin | cf_access | telegram
    actor: str                  # web | miniapp — канал, пишется в audit_log
    name: str = "Владелец"
    email: str | None = None
    tg_user_id: int | None = None
    service_token: str | None = None    # common_name сервисного токена Access (JWT без почты)


class Authenticator:
    def __init__(self, config: Config, verifier: cf_access.Verifier | None = None) -> None:
        self.config = config
        self.pins = lan_pin.PinGuard()
        self.verifier = verifier
        if config.auth_mode == "cf_access" and verifier is None:
            self.verifier = cf_access.Verifier(config.cf_team_domain, config.cf_auds)

    def authenticate(self, headers, cookies, *, miniapp_only: bool = False) -> Identity:
        """miniapp_only — путь Mini App ({BASE}/tg/api/…): там принимается только подпись Telegram."""
        init_data = headers.get(TG_HEADER)
        if init_data is not None:
            cfg = self.config
            user = telegram.verify_init_data(init_data, cfg.tg_bot_token, cfg.tg_initdata_max_age, time.time())
            name = " ".join(x for x in (user.get("first_name"), user.get("last_name")) if x) or "Без имени"
            return Identity("telegram", "miniapp", name=name, tg_user_id=int(user["id"]))
        if miniapp_only:
            raise ApiError(ErrorCode.AUTH_REQUIRED, "Открой приложение из Телеграма.")
        mode = self.config.auth_mode
        if mode == "local":
            return Identity("local", "web")
        if mode == "lan_pin":
            cookie = cookies.get(lan_pin.COOKIE_NAME)
            if not cookie:
                raise ApiError(ErrorCode.AUTH_REQUIRED, "Нужен PIN.")
            if not lan_pin.cookie_ok(cookie, self.config.secret_key, self.config.lan_pin):
                raise ApiError(ErrorCode.AUTH_INVALID, "Вход устарел — введи PIN ещё раз.")
            return Identity("lan_pin", "web")
        token = headers.get(cf_access.HEADER)
        if not token:
            raise ApiError(ErrorCode.AUTH_REQUIRED, "Нужен вход.")
        claims = self.verifier.verify(token)
        email = claims.get("email")
        if isinstance(email, str) and email.strip():
            return Identity("cf_access", "web", email=email.strip().lower())
        service = claims.get("common_name")       # сервисный токен: почты нет (§2.1)
        return Identity("cf_access", "web", service_token=service if isinstance(service, str) else None)


__all__ = ["Authenticator", "Identity", "TG_HEADER", "cf_access", "lan_pin", "telegram"]
