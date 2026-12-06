"""Приглашения (docs/accounts.md §2.3): создаёт только админ; одноразовый токен, в базе только sha256.

Токен — 32 случайных байта base64url (43 символа; `inv_` + токен = 47 ≤ 64 — предел /start в Telegram).
Принятие — один UPDATE … WHERE used_at IS NULL AND revoked_at IS NULL AND expires_at > now с проверкой
rowcount=1 в той же транзакции, что создание пользователя и участия: два одновременных принятия — одно успешное.
"""
from __future__ import annotations

import hashlib
import re
import secrets
import sqlite3
import threading
import time
from collections import deque
from datetime import datetime, timedelta

from budget import timeutil
from budget.access import budgets, core, user_settings, users
from budget.access.budgets import Budget
from budget.access.users import User
from budget.errors import ApiError, ErrorCode

TOKEN_RE = re.compile(r"[A-Za-z0-9_-]{43}")
DEFAULT_DAYS = 3
LINK_TTL = timedelta(days=1)            # добавить недостающий вход обычному пользователю
LINK_TTL_SHORT = timedelta(hours=1)     # замена входа и любая ссылка админа (T3-8)
LINK_ADD = "Второй способ входа"
LINK_REPLACE = "Замена входа"           # метка = подтверждение владельца аккаунта: эта ссылка МОЖЕТ заменить вход
LOGINS = ("email", "tg")
REPLACE_MIN_AGE = timedelta(hours=72)   # T3-R1: вход моложе 72 ч ничего не заменяет


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def invalid() -> ApiError:
    """Неверный, просроченный, отозванный, использованный — один ответ."""
    return ApiError(ErrorCode.NOT_FOUND, "Ссылка недействительна, попроси новую.", {"entity": "invite"})


def _kind(r) -> str:
    if r["for_user_id"] is not None:
        return "link"
    return "new_user" if r["creates_budget"] else "viewer"


def out(conn: sqlite3.Connection, r, links: dict | None = None) -> dict:
    grant = budgets.by_id(conn, r["grant_budget_id"])
    return {"id": r["id"], "label": r["label"], "kind": _kind(r),
            "grant_budget": {"id": grant.public_id, "name": grant.name} if grant else None, "bind": r["bind"],
            "expires_at": r["expires_at"], "created_at": r["created_at"], "links": links,
            "shown_once": links is not None}


def create(conn: sqlite3.Connection, admin: User, *, label: str, kind: str, grant_budget: str | None,
           days: int = DEFAULT_DAYS, bind: str = "any", channel: str = "web") -> tuple[dict, str]:
    """→ (строка приглашения, токен). Токен возвращается один раз и больше нигде не хранится."""
    if not admin.is_admin:
        raise ApiError(ErrorCode.FORBIDDEN, "Это может только админ.", {"reason": "admin_only"})
    grant = None
    if grant_budget is not None:
        grant = budgets.by_public_id(conn, grant_budget)
        if grant is None or grant.status == "archived":
            raise ApiError(ErrorCode.VALIDATION_ERROR, "Проверь поля.", {"fields": {"grant_budget": "нет такого бюджета"}})
    if kind == "viewer" and grant is None:
        raise ApiError(ErrorCode.VALIDATION_ERROR, "Проверь поля.",
                       {"fields": {"grant_budget": "для просмотра нужен бюджет"}})
    token = secrets.token_urlsafe(32)
    now = timeutil.now()
    cur = conn.execute(
        "INSERT INTO invites (token_hash, label, created_by, creates_user, creates_budget, grant_budget_id, grant_role, "
        "bind, expires_at, created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (token_hash(token), users.clean_name(label), admin.id, 1, int(kind == "new_user"),
         grant.id if grant else None, "viewer" if grant else None, bind,
         timeutil.to_ts(now + timedelta(days=days)), timeutil.to_ts(now)))
    core.audit(conn, admin.id, channel, "invite.create", f"invite:{cur.lastrowid}",
               {"kind": kind, "grant_budget": grant.public_id if grant else None, "days": days})
    return conn.execute("SELECT * FROM invites WHERE id=?", (cur.lastrowid,)).fetchone(), token


def _has(user: User, kind: str):
    return user.email if kind == "email" else user.tg_user_id


def _since(conn: sqlite3.Connection, user: User, kind: str):
    """Когда вход этого вида привязан ссылкой; None — «старый» (был с создания аккаунта или до T3-R1)."""
    ts = user_settings.login_since(conn, user.id).get(kind)
    return datetime.fromisoformat(ts) if ts else None


def replace_refusal(conn: sqlite3.Connection, user: User, session: str | None, target: str) -> str | None:
    """T3-R1: можно ли из этого входа (session = "email"|"tg") выпустить «Заменить вход» target.
    → None — можно, иначе причина. Заменять может только вход не моложе 72 ч и не моложе заменяемого: вход,
    добавленный по утёкшей ссылке, не выбьет прежний. Админу — никогда (admin_relink)."""
    if user.is_admin:
        return "admin_relink"
    if session not in LOGINS or not _has(user, session):
        return "login_too_new"
    mine, theirs = _since(conn, user, session), _since(conn, user, target)
    if mine is not None and timeutil.now() - mine < REPLACE_MIN_AGE:
        return "login_too_new"
    if mine is not None and (theirs is None or mine > theirs):
        return "login_too_new"
    return None


REFUSALS = {
    "admin_relink": (ErrorCode.FORBIDDEN, "Вход админа заменяется только на сервере, не ссылкой."),
    "login_too_new": (ErrorCode.FORBIDDEN, "Заменить вход можно только с прежнего входа, которым пользуешься "
                      "не меньше 3 дней. Открой приложение там, где входил раньше."),
}


def create_link(conn: sqlite3.Connection, user: User, channel: str, replace: str | None = None,
                session: str | None = None) -> tuple[dict, str]:
    """Свой способ входа (§2.3): почта (ссылка на /join за Access) или Telegram (/start inv_ в боте).
    Это не раздача доступа — только свой способ входа. Защита от подмены входа (T3-8 = T5-6, T3-R1):

    * без replace — ссылка только на НЕДОСТАЮЩИЙ вход (bind = его вид); оба уже есть → 409 both_linked;
    * replace="tg"|"email" — владелец аккаунта сам подтверждает «заменить мой вход»; только с входа (session),
      которому не меньше 72 ч и который не моложе заменяемого (403 login_too_new); админу нельзя (403 admin_relink);
      любая попытка — плашка прочим входам и сообщение ботом;
    * новая ссылка гасит все прежние неиспользованные ссылки этого человека;
    * срок — сутки на добавление, час на замену и для админа.
    """
    if replace is not None:
        if replace not in LOGINS:
            raise ApiError(ErrorCode.VALIDATION_ERROR, "Проверь поля.", {"fields": {"replace": "email или tg"}})
        if user.is_admin:
            code, text = REFUSALS["admin_relink"]
            raise ApiError(code, text, {"reason": "admin_relink"})
        if not _has(user, replace):
            replace = None                                  # заменять нечего — это обычное добавление
    if replace is not None:
        refusal = replace_refusal(conn, user, session, replace)
        user_settings.note_replace_attempt(conn, user, replace, session, allowed=refusal is None)
        core.audit(conn, user.id, channel, "user.link", f"user:{user.id}",     # список действий — схема core
                   {"login": replace, "action": "replace_request", "from": session, "refused": refusal})
        if refusal is not None:
            code, text = REFUSALS[refusal]
            raise RefusedKeep(code, text, {"reason": refusal})
    if replace is not None:
        bind, label, ttl = replace, LINK_REPLACE, LINK_TTL_SHORT
    else:
        missing = [k for k in LOGINS if not _has(user, k)]
        if not missing:
            raise ApiError(ErrorCode.IN_USE, "У тебя уже есть и почта, и Telegram. Сменить один из них — «Заменить вход».",
                           {"reason": "both_linked"})
        bind = missing[0] if len(missing) == 1 else "any"
        label, ttl = LINK_ADD, (LINK_TTL_SHORT if user.is_admin else LINK_TTL)
    now = timeutil.now()
    gone = conn.execute("UPDATE invites SET revoked_at=? WHERE for_user_id=? AND used_at IS NULL AND revoked_at IS NULL",
                        (timeutil.to_ts(now), user.id)).rowcount
    token = secrets.token_urlsafe(32)
    cur = conn.execute(
        "INSERT INTO invites (token_hash, label, created_by, creates_user, bind, for_user_id, expires_at, created_at) "
        "VALUES (?,?,?,?,?,?,?,?)",
        (token_hash(token), label, user.id, 0, bind, user.id, timeutil.to_ts(now + ttl), timeutil.to_ts(now)))
    core.audit(conn, user.id, channel, "invite.create", f"invite:{cur.lastrowid}",
               {"kind": "link", "bind": bind, "replace": replace, "revoked_old": gone})
    return conn.execute("SELECT * FROM invites WHERE id=?", (cur.lastrowid,)).fetchone(), token


class RefusedKeep(ApiError):
    """Отказ, после которого запись в базу (плашка, журнал попытки) должна сохраниться: маршрут коммитит её."""


def find(conn: sqlite3.Connection, token: str):
    """Действующее приглашение по токену или None."""
    if not isinstance(token, str) or not TOKEN_RE.fullmatch(token):
        return None
    return conn.execute("SELECT * FROM invites WHERE token_hash=? AND used_at IS NULL AND revoked_at IS NULL "
                        "AND expires_at>?", (token_hash(token), timeutil.now_ts())).fetchone()


def preview(conn: sqlite3.Connection, token: str) -> dict:
    r = find(conn, token)
    if r is None:
        raise invalid()
    inviter = users.by_id(conn, r["created_by"])
    grant = budgets.by_id(conn, r["grant_budget_id"])
    return {"label": r["label"], "kind": _kind(r), "invited_by": inviter.name if inviter else "",
            "grant_budget": grant.name if grant else None, "expires_at": r["expires_at"]}


def revoke(conn: sqlite3.Connection, admin: User, invite_id: int, channel: str) -> None:
    r = conn.execute("SELECT * FROM invites WHERE id=?", (invite_id,)).fetchone()
    if r is None or r["used_at"] is not None or r["revoked_at"] is not None:
        raise ApiError(ErrorCode.NOT_FOUND, "Нет такого приглашения.", {"entity": "invite", "id": invite_id})
    conn.execute("UPDATE invites SET revoked_at=? WHERE id=?", (timeutil.now_ts(), invite_id))
    core.audit(conn, admin.id, channel, "invite.revoke", f"invite:{invite_id}")


def open_invites(conn: sqlite3.Connection) -> list:
    return conn.execute("SELECT * FROM invites WHERE used_at IS NULL AND revoked_at IS NULL AND expires_at>? "
                        "AND for_user_id IS NULL ORDER BY id", (timeutil.now_ts(),)).fetchall()


class Attempts:
    """Неудачные принятия (T5-21): 10 в час на личность, 200 на всех → 429 с понятным текстом, а не молчание.
    Свой счётчик у каждого приложения (hub), не глобальный: тесты и два сервера друг другу не мешают."""

    PER_WHO, TOTAL, WINDOW = 10, 200, 3600

    def __init__(self, clock=time.monotonic) -> None:
        self.clock = clock
        self.fails: dict[str, deque] = {}
        self.lock = threading.Lock()

    def _trim(self, key: str) -> deque:
        queue = self.fails.setdefault(key, deque())
        border = self.clock() - self.WINDOW
        while queue and queue[0] < border:
            queue.popleft()
        return queue

    def check(self, who: str) -> None:
        with self.lock:
            mine, everyone = self._trim(who), self._trim("*")
            if len(mine) >= self.PER_WHO or len(everyone) >= self.TOTAL:
                wait = int(self.WINDOW - (self.clock() - (mine or everyone)[0])) + 1
                raise ApiError(ErrorCode.RATE_LIMITED, "Слишком много неверных ссылок. Подожди час и попробуй снова.",
                               {"reason": "too_many_attempts", "retry_after": max(wait, 1)})

    def failed(self, who: str) -> None:
        with self.lock:
            now = self.clock()
            self._trim(who).append(now)
            self._trim("*").append(now)
            if len(self.fails) > 5000:                      # память не растёт от перебора с разных id
                for key in [k for k, q in self.fails.items() if not q][:2500]:
                    self.fails.pop(key, None)


def attempts_of(hub) -> Attempts:
    found = getattr(hub, "invite_attempts", None)
    if found is None:
        found = hub.invite_attempts = Attempts()
    return found


def _refuse_early(conn: sqlite3.Connection, r, existing: User | None) -> None:
    """Отказы, при которых приглашение НЕ сгорает: человеку нужно другое приглашение, а этим ещё может
    воспользоваться тот, кому оно предназначалось (T3-3, T3-4 = T5-12)."""
    if r["for_user_id"] is not None:
        return
    if existing is not None and r["creates_budget"] and existing.default_budget_id is not None:
        raise ApiError(ErrorCode.IN_USE, "У тебя уже есть свой бюджет. Это приглашение — для нового человека; "
                       "чтобы смотреть чужой бюджет, попроси у админа приглашение на просмотр.",
                       {"reason": "already_user"})
    if existing is not None and existing.is_admin and r["grant_budget_id"] is not None and not r["creates_budget"]:
        raise ApiError(ErrorCode.IN_USE, "Админ и так видит все бюджеты — приглашение на просмотр ему не нужно.",
                       {"reason": "admin_sees_all"})


def accept(hub, token: str, *, email: str | None = None, tg_user_id: int | None = None, name: str | None = None,
           channel: str = "web") -> tuple[User, Budget | None]:
    """Принять приглашение: личность подтверждена снаружи (почта из JWT Access или from.id Telegram).

    → (пользователь, созданный бюджет или None). Бюджет-файл создаётся после COMMIT core (init_budget).
    Неверный / просроченный / уже использованный → 404 entity=invite. Не тот способ входа (bind) → то же.
    Больше 10 неверных за час с одной личности → 429 too_many_attempts (T5-21).
    """
    if not email and not tg_user_id:
        raise ApiError(ErrorCode.FORBIDDEN, "Нужен вход по почте или через Telegram.", {"reason": "no_identity"})
    who = f"email:{email.strip().lower()}" if email else f"tg:{tg_user_id}"
    limiter = attempts_of(hub)
    limiter.check(who)
    try:
        return _accept(hub, token, email=email, tg_user_id=tg_user_id, name=name, channel=channel)
    except ApiError as exc:
        if exc.code == ErrorCode.NOT_FOUND:
            limiter.failed(who)
        raise


def _accept(hub, token: str, *, email: str | None, tg_user_id: int | None, name: str | None,
            channel: str) -> tuple[User, Budget | None]:
    created_budget = None
    with hub.core.write() as conn:
        r = find(conn, token)
        if r is None:
            raise invalid()
        if (r["bind"] == "tg" and not tg_user_id) or (r["bind"] == "email" and not email):
            raise invalid()
        existing = users.by_email(conn, email) if email else users.by_tg(conn, tg_user_id)
        _refuse_early(conn, r, existing)
        done = conn.execute("UPDATE invites SET used_at=? WHERE id=? AND used_at IS NULL AND revoked_at IS NULL "
                            "AND expires_at>?", (timeutil.now_ts(), r["id"], timeutil.now_ts()))
        if done.rowcount != 1:
            raise invalid()
        if r["for_user_id"] is not None:                       # привязка способа входа к себе (T3-8)
            target = users.by_id(conn, r["for_user_id"])
            if target is None or target.disabled or (existing and existing.id != target.id):
                raise invalid()
            kind = "email" if email else "tg"
            replace = r["label"] == LINK_REPLACE and not target.is_admin
            # отказ (409 login_taken_self) откатывает транзакцию: ссылка не сгорает, вход владельца цел
            changed = users.link(conn, target.id, email=email, tg_user_id=tg_user_id, replace=replace)
            user_id = target.id
            if kind in changed:
                old = changed[kind]
                user_settings.mark_login(conn, user_id, kind)
                core.audit(conn, user_id, channel, "user.link", f"user:{user_id}",
                           {"login": kind, "action": "replaced" if old else "added", "old": old,
                            "new": users.mask(kind, email.strip().lower() if email else tg_user_id)})
                user_settings.note_login_change(conn, target, kind, email.strip().lower() if email else tg_user_id,
                                                old)
        else:
            if existing is not None and existing.disabled:
                raise invalid()
            if existing is not None:
                user_id = existing.id                             # уже пользователь — только участие
            else:
                user_id = users.create(conn, name=name or r["label"], email=email, tg_user_id=tg_user_id)
            if r["creates_budget"] and (existing is None or existing.default_budget_id is None):
                created_budget = hub.create_budget(conn, budgets.DEFAULT_NAME, user_id, r["created_by"], channel)
            if r["grant_budget_id"] is not None:
                inviter = users.by_id(conn, r["created_by"])
                grant = budgets.by_id(conn, r["grant_budget_id"])
                if grant is not None and inviter is not None and not (existing is not None and existing.is_admin):
                    budgets.grant_view(conn, inviter, grant, user_id, channel)
        conn.execute("UPDATE invites SET used_by=? WHERE id=?", (user_id, r["id"]))
        core.audit(conn, user_id, channel, "invite.accept", f"invite:{r['id']}")
        user = users.by_id(conn, user_id)
    if created_budget is not None:
        hub.init_budget(created_budget)
    return user, created_budget
