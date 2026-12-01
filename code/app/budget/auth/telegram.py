"""Проверка подписи initData Telegram Mini App (contract.md §3.3).

Алгоритм сверен с официальной документацией 2026-12-01:
https://core.telegram.org/bots/webapps#validating-data-received-via-the-mini-app
  data_check_string — все полученные поля (кроме самого hash; signature входит), отсортированные
  по алфавиту, «key=<value>», разделитель — перевод строки;
  secret_key = HMAC_SHA256(key="WebAppData", message=<токен бота>);
  hex(HMAC_SHA256(key=secret_key, message=data_check_string)) == hash;
  плюс проверка свежести auth_date (Unix-время).
Токен бота нигде не печатается.
"""
from __future__ import annotations

import hashlib
import hmac
import json
from urllib.parse import parse_qsl

from budget.errors import ApiError, ErrorCode

CLOCK_SKEW = 60


def _invalid(reason: str) -> ApiError:
    return ApiError(ErrorCode.AUTH_INVALID, f"Вход через Telegram не прошёл: {reason}.")


def data_check_string(fields: dict[str, str]) -> str:
    return "\n".join(f"{k}={fields[k]}" for k in sorted(fields) if k != "hash")


def sign(fields: dict[str, str], bot_token: str) -> str:
    secret = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    return hmac.new(secret, data_check_string(fields).encode(), hashlib.sha256).hexdigest()


def verify_init_data(init_data: str, bot_token: str, max_age: int, now_unix: float) -> dict:
    """→ объект user из initData. ApiError auth_invalid — подпись неверна или устарела."""
    if not bot_token:
        raise _invalid("бот не настроен")
    if not init_data or len(init_data) > 8192:
        raise _invalid("пустые или слишком длинные данные")
    try:
        pairs = parse_qsl(init_data, keep_blank_values=True, strict_parsing=True)
    except ValueError as exc:
        raise _invalid("данные не разобрать") from exc
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise _invalid("поле повторяется")
    received = fields.get("hash", "")
    if not received or not hmac.compare_digest(sign(fields, bot_token).encode(), received.encode()):
        raise _invalid("подпись неверна")
    try:
        auth_date = int(fields["auth_date"])
    except (KeyError, ValueError) as exc:
        raise _invalid("нет даты входа") from exc
    if now_unix - auth_date > max_age or auth_date - now_unix > CLOCK_SKEW:
        raise _invalid("данные устарели — открой приложение заново")
    try:
        user = json.loads(fields["user"])
        int(user["id"])
    except (KeyError, ValueError, TypeError) as exc:
        raise _invalid("нет пользователя") from exc
    return user


def is_allowed(user_id: int, allowed: frozenset[int]) -> bool:
    """Общая с ботом проверка: пустой список — не пускаем никого."""
    return user_id in allowed


def check_user(user: dict, allowed: frozenset[int]) -> None:
    if not is_allowed(int(user["id"]), allowed):
        raise ApiError(ErrorCode.FORBIDDEN, "Этот Telegram-аккаунт не в списке разрешённых.",
                       {"tg_user_id": int(user["id"])})
