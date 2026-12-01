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
    auth_mode: str              # local | lan_pin | cf_access | telegram
    actor: str                  # web | miniapp — кто пишется в audit_log
    name: str = "Владелец"
    email: str | None = None
    tg_user_id: int | None = None

    def me(self) -> dict:
        return {"auth_mode": self.auth_mode,
                "user": {"name": self.name, "email": self.email, "tg_user_id": self.tg_user_id}}


class Authenticator:
    def __init__(self, config: Config, verifier: cf_access.Verifier | None = None) -> None:
        self.config = config
        self.pins = lan_pin.PinGuard()
        self.verifier = verifier
        if config.auth_mode == "cf_access" and verifier is None:
            self.verifier = cf_access.Verifier(config.cf_team_domain, config.cf_aud)

    def authenticate(self, headers, cookies, *, miniapp_only: bool = False) -> Identity:
        """miniapp_only — путь Mini App ({BASE}/tg/api/…): там принимается только подпись Telegram."""
        init_data = headers.get(TG_HEADER)
        if init_data is not None:
            cfg = self.config
            user = telegram.verify_init_data(init_data, cfg.tg_bot_token, cfg.tg_initdata_max_age, time.time())
            telegram.check_user(user, cfg.tg_allowed_user_ids)
            name = " ".join(x for x in (user.get("first_name"), user.get("last_name")) if x) or "Владелец"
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
        return Identity("cf_access", "web", email=claims.get("email"))


__all__ = ["Authenticator", "Identity", "TG_HEADER", "cf_access", "lan_pin", "telegram"]
