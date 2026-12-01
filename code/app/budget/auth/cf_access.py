"""Проверка заголовка Cf-Access-Jwt-Assertion (contract.md §3.2): RS256, ключи команды, aud, iss, exp/nbf ±60 с."""
from __future__ import annotations

import json
import logging
import threading
import time

from budget.errors import ApiError, ErrorCode

HEADER = "cf-access-jwt-assertion"
CACHE_SECONDS = 3600
MIN_REFRESH_SECONDS = 60    # неизвестный kid не должен заставлять ходить за ключами на каждый запрос
LEEWAY = 60
log = logging.getLogger("budget.auth")


def _fetch_certs(url: str) -> dict:
    import httpx

    with httpx.Client(timeout=8.0) as client:
        response = client.get(url)
        response.raise_for_status()
        return response.json()


class Verifier:
    def __init__(self, team_domain: str, aud: str | tuple[str, ...] | list[str], fetch=_fetch_certs,
                 clock=time.monotonic) -> None:
        self.issuer = f"https://{team_domain}"
        self.certs_url = f"{self.issuer}/cdn-cgi/access/certs"
        # несколько AUD — на время переключения на отдельное Access-приложение /budget (accounts.md §2.2)
        self.aud = [a for a in ([aud] if isinstance(aud, str) else list(aud)) if a]
        self.fetch = fetch
        self.clock = clock
        self.keys: dict[str, object] = {}
        self.fetched_at: float | None = None
        self.lock = threading.Lock()

    def _refresh(self) -> None:
        from jwt.algorithms import RSAAlgorithm

        try:
            data = self.fetch(self.certs_url)
            keys = {k["kid"]: RSAAlgorithm.from_jwk(json.dumps(k)) for k in data.get("keys", [])}
        except Exception as exc:  # noqa: BLE001 — сеть или формат: остаёмся на старых ключах
            log.warning("ключи Cloudflare Access не получены: %s", type(exc).__name__)
            keys = {}
        if keys:
            self.keys = keys
        self.fetched_at = self.clock()

    def _key(self, kid: str):
        with self.lock:
            age = None if self.fetched_at is None else self.clock() - self.fetched_at
            if age is None or age > CACHE_SECONDS or (kid not in self.keys and age > MIN_REFRESH_SECONDS):
                self._refresh()
            return self.keys.get(kid)

    def verify(self, token: str) -> dict:
        import jwt

        try:
            header = jwt.get_unverified_header(token)
            key = self._key(header.get("kid", ""))
            if key is None:
                raise jwt.InvalidTokenError("неизвестный ключ")
            return jwt.decode(token, key, algorithms=["RS256"], audience=self.aud, issuer=self.issuer,
                              leeway=LEEWAY, options={"require": ["exp", "aud", "iss"]})
        except jwt.PyJWTError as exc:
            log.info("JWT Access отклонён: %s", type(exc).__name__)
            raise ApiError(ErrorCode.AUTH_INVALID, "Вход через Cloudflare Access не прошёл.") from exc
