"""Первый админ новой установки (docs/accounts.md §7).

* local / lan_pin — кто открыл с этого компьютера (или знает PIN), тот и владелец: админ и «Мой бюджет»
  создаются сами при первом запуске;
* BUDGET_ADMIN_EMAIL / BUDGET_ADMIN_TG_ID — то же для автоматического развёртывания;
* иначе (cf_access, только Telegram) сервер печатает в журнал **код первого запуска**: в базе только хэш, новый при
  каждом старте, пока админа нет. Веб — POST /setup {code}; бот — /start setup_<код> (B4: setup.claim()).
  «Кто первый зашёл» админом не становится.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import secrets
import threading
import time
from collections import deque

from budget.access import budgets, core, users
from budget.access.budgets import Budget
from budget.access.users import User
from budget.errors import ApiError, ErrorCode

log = logging.getLogger("budget.access")
CODE_KEY = "setup_code_hash"
_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"          # без 0/O и 1/I
CODE_LEN = 8


def _hash(code: str) -> str:
    return hashlib.sha256(code.strip().upper().encode()).hexdigest()


def needed(hub) -> bool:
    with hub.core.read() as conn:
        return users.count(conn) == 0


def ensure_admin(hub) -> str | None:
    """При старте. → новый код первого запуска (его надо показать в журнале) или None, если админ есть/создан."""
    config = hub.config
    with hub.core.read() as conn:
        if users.count(conn) > 0:
            return None
    auto = config.auth_mode in ("local", "lan_pin")
    ids = sorted(config.tg_allowed_user_ids)
    # Telegram админа: BUDGET_ADMIN_TG_ID, иначе единственный TG_ALLOWED_USER_IDS (как при переносе, §6.1);
    # позже — «второй способ входа» (POST /me/link → /start inv_… в боте)
    email, tg = config.admin_email or None, config.admin_tg_id or (ids[0] if len(ids) == 1 else None)
    if auto or email or tg:
        _create_admin(hub, name="Владелец", email=email, tg_user_id=tg, channel="system")
        return None
    code = "".join(secrets.choice(_ALPHABET) for _ in range(CODE_LEN))
    with hub.core.write() as conn:
        core.put_setting(conn, CODE_KEY, _hash(code))
    return code


def _create_admin(hub, *, name: str, email: str | None, tg_user_id: int | None, channel: str) -> tuple[User, Budget]:
    with hub.core.write() as conn:
        if users.count(conn) > 0:                      # второй «первый запуск» невозможен
            raise _bad_code()
        user_id = users.create(conn, name=name, email=email, tg_user_id=tg_user_id, is_admin=True)
        budget = hub.create_budget(conn, budgets.DEFAULT_NAME, user_id, user_id, channel)
        core.delete_setting(conn, CODE_KEY)
        core.audit(conn, user_id, channel, "admin.setup", f"user:{user_id}")
        user = users.by_id(conn, user_id)
    hub.init_budget(budget)
    return user, budget


MAX_FAILS_PER_HOUR = 10          # на личность (почта / Telegram id); ревью C1 п. 7
MAX_FAILS_TOTAL = 50             # со всех вместе
_fails: dict[str, deque] = {}
_lock = threading.Lock()


def _limited(who: str) -> None:
    """Перебор кода: 10 неверных в час на личность, 50 на всех → 429 (код ~40 бит, но не бесплатно)."""
    border = time.monotonic() - 3600
    with _lock:
        for key in (who, "*"):
            queue = _fails.setdefault(key, deque())
            while queue and queue[0] < border:
                queue.popleft()
        if len(_fails[who]) >= MAX_FAILS_PER_HOUR or len(_fails["*"]) >= MAX_FAILS_TOTAL:
            raise ApiError(ErrorCode.RATE_LIMITED, "Слишком много неверных попыток. Подожди час.")


def _failed(who: str) -> None:
    with _lock:
        now = time.monotonic()
        _fails.setdefault(who, deque()).append(now)
        _fails.setdefault("*", deque()).append(now)


def _bad_code() -> ApiError:
    return ApiError(ErrorCode.FORBIDDEN, "Код первого запуска не подошёл. Он в журнале сервера.",
                    {"reason": "bad_setup_code"})


def claim(hub, code: str, *, email: str | None = None, tg_user_id: int | None = None, name: str | None = None,
          channel: str = "web") -> tuple[User, Budget]:
    """Стать первым админом по коду из журнала сервера. После этого код не работает."""
    if not email and not tg_user_id:
        raise ApiError(ErrorCode.FORBIDDEN, "Нужен вход по почте или через Telegram.", {"reason": "no_identity"})
    who = f"email:{email}" if email else f"tg:{tg_user_id}"
    _limited(who)
    with hub.core.read() as conn:
        stored = core.get_setting(conn, CODE_KEY)
        if users.count(conn) > 0 or not stored:
            _failed(who)
            raise _bad_code()
    if not hmac.compare_digest(stored, _hash(code or "")):
        _failed(who)
        raise _bad_code()
    return _create_admin(hub, name=users.clean_name(name, "Владелец"), email=email, tg_user_id=tg_user_id,
                         channel=channel)
