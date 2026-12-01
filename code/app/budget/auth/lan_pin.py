"""Режим lan_pin (contract.md §3.1): PIN → подписанная кука на 30 дней, пауза после ошибок.

Кука — «<срок>.<HMAC-SHA256>»: подписаны срок и сам PIN, поэтому смена PIN или ключа выкидывает всех.
"""
from __future__ import annotations

import hashlib
import hmac
import threading
import time

from budget.errors import ApiError, ErrorCode

COOKIE_NAME = "budget_pin"
COOKIE_DAYS = 30
MAX_FAILS = 5            # с одного адреса
MAX_FAILS_TOTAL = 20     # со всех адресов вместе: перебор с нескольких устройств тоже останавливается
WINDOW = 600             # секунд
PAUSE = 600


def _mac(secret: str, pin: str, expires: int) -> str:
    return hmac.new(secret.encode(), f"{COOKIE_NAME}|{expires}|{pin}".encode(), hashlib.sha256).hexdigest()


def make_cookie(secret: str, pin: str, now: float | None = None) -> str:
    expires = int(now if now is not None else time.time()) + COOKIE_DAYS * 86400
    return f"{expires}.{_mac(secret, pin, expires)}"


def cookie_ok(value: str, secret: str, pin: str, now: float | None = None) -> bool:
    expires, _, mac = value.partition(".")
    if not expires.isdigit() or int(expires) < (now if now is not None else time.time()):
        return False
    return hmac.compare_digest(mac.encode(), _mac(secret, pin, int(expires)).encode())


class PinGuard:
    """Счётчик неверных PIN (в памяти процесса)."""

    def __init__(self, clock=time.monotonic) -> None:
        self.clock = clock
        self.lock = threading.Lock()
        self.fails: dict[str, list[float]] = {}
        self.blocked: dict[str, float] = {}

    def _wait(self, key: str, now: float) -> int:
        return max(0, int(self.blocked.get(key, 0) - now))

    def check(self, client: str, given: str, expected: str) -> None:
        """Проверить PIN. Ошибка — ApiError auth_invalid (в паузе — с details.retry_after)."""
        with self.lock:
            now = self.clock()
            wait = max(self._wait(client, now), self._wait("*", now))
            if wait:
                raise ApiError(ErrorCode.AUTH_INVALID, "Слишком много неверных попыток. Подожди.",
                               {"retry_after": wait})
            if hmac.compare_digest(given.encode(), expected.encode()):
                self.fails.pop(client, None)
                return
            for key, limit in ((client, MAX_FAILS), ("*", MAX_FAILS_TOTAL)):
                recent = [t for t in self.fails.get(key, []) if now - t < WINDOW] + [now]
                self.fails[key] = recent
                if len(recent) >= limit:
                    self.blocked[key] = now + PAUSE
                    self.fails[key] = []
            wait = max(self._wait(client, now), self._wait("*", now))
            details = {"retry_after": wait} if wait else {}
            raise ApiError(ErrorCode.AUTH_INVALID, "Неверный PIN.", details)
