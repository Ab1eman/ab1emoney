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
from datetime import timedelta

from budget import timeutil
from budget.access import budgets, core, users
from budget.access.budgets import Budget
from budget.access.users import User
from budget.errors import ApiError, ErrorCode

TOKEN_RE = re.compile(r"[A-Za-z0-9_-]{43}")
DEFAULT_DAYS = 3
LINK_DAYS = 1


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


def create_link(conn: sqlite3.Connection, user: User, channel: str) -> tuple[dict, str]:
    """Второй способ входа для себя (§2.3): почта (ссылка на /join за Access) или Telegram (/start inv_ в боте).
    Это не раздача доступа — только свой способ входа."""
    token = secrets.token_urlsafe(32)
    now = timeutil.now()
    cur = conn.execute(
        "INSERT INTO invites (token_hash, label, created_by, creates_user, bind, for_user_id, expires_at, created_at) "
        "VALUES (?,?,?,?,?,?,?,?)",
        (token_hash(token), "Второй способ входа", user.id, 0, "any", user.id,
         timeutil.to_ts(now + timedelta(days=LINK_DAYS)), timeutil.to_ts(now)))
    core.audit(conn, user.id, channel, "invite.create", f"invite:{cur.lastrowid}", {"kind": "link"})
    return conn.execute("SELECT * FROM invites WHERE id=?", (cur.lastrowid,)).fetchone(), token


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


def accept(hub, token: str, *, email: str | None = None, tg_user_id: int | None = None, name: str | None = None,
           channel: str = "web") -> tuple[User, Budget | None]:
    """Принять приглашение: личность подтверждена снаружи (почта из JWT Access или from.id Telegram).

    → (пользователь, созданный бюджет или None). Бюджет-файл создаётся после COMMIT core (init_budget).
    Неверный / просроченный / уже использованный → 404 entity=invite. Не тот способ входа (bind) → то же.
    """
    if not email and not tg_user_id:
        raise ApiError(ErrorCode.FORBIDDEN, "Нужен вход по почте или через Telegram.", {"reason": "no_identity"})
    created_budget = None
    with hub.core.write() as conn:
        r = find(conn, token)
        if r is None:
            raise invalid()
        if (r["bind"] == "tg" and not tg_user_id) or (r["bind"] == "email" and not email):
            raise invalid()
        done = conn.execute("UPDATE invites SET used_at=? WHERE id=? AND used_at IS NULL AND revoked_at IS NULL "
                            "AND expires_at>?", (timeutil.now_ts(), r["id"], timeutil.now_ts()))
        if done.rowcount != 1:
            raise invalid()
        existing = users.by_email(conn, email) if email else users.by_tg(conn, tg_user_id)
        if r["for_user_id"] is not None:                       # привязка способа входа к себе
            target = users.by_id(conn, r["for_user_id"])
            if target is None or target.disabled or (existing and existing.id != target.id):
                raise invalid()
            users.link(conn, target.id, email=email, tg_user_id=tg_user_id)
            user_id = target.id
            core.audit(conn, user_id, channel, "user.link", f"user:{user_id}", {"login": "email" if email else "tg"})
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
                if grant is not None and inviter is not None:
                    budgets.grant_view(conn, inviter, grant, user_id, channel)
        conn.execute("UPDATE invites SET used_by=? WHERE id=?", (user_id, r["id"]))
        core.audit(conn, user_id, channel, "invite.accept", f"invite:{r['id']}")
        user = users.by_id(conn, user_id)
    if created_budget is not None:
        hub.init_budget(created_budget)
    return user, created_budget
