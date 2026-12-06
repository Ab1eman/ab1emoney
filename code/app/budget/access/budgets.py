"""Бюджеты и участие: выбор бюджета запроса, роли, выдача и отзыв просмотра (docs/accounts.md §2.5, §4)."""
from __future__ import annotations

import secrets
import sqlite3
from dataclasses import dataclass

from budget import timeutil
from budget.access import core, users
from budget.access.registry import PUBLIC_ID_RE
from budget.access.users import User
from budget.errors import ApiError, ErrorCode

_B32 = "abcdefghijklmnopqrstuvwxyz234567"
MAX_HEADER = 64
DEFAULT_NAME = "Мой бюджет"


@dataclass(frozen=True)
class Budget:
    id: int
    public_id: str
    name: str
    status: str


def _budget(r) -> Budget | None:
    return None if r is None else Budget(r["id"], r["public_id"], r["name"], r["status"])


def new_public_id() -> str:
    return "b" + "".join(secrets.choice(_B32) for _ in range(12))


def not_found(public_id: str | None = None) -> ApiError:
    """Нет бюджета и нет доступа — один и тот же ответ: так не узнать, существует ли чужой бюджет (§2.5)."""
    shown = public_id if public_id and PUBLIC_ID_RE.fullmatch(public_id) else None
    return ApiError(ErrorCode.NOT_FOUND, "Этот бюджет недоступен.", {"entity": "budget", "id": shown})


def by_id(conn: sqlite3.Connection, budget_id: int | None) -> Budget | None:
    if budget_id is None:
        return None
    return _budget(conn.execute("SELECT * FROM budgets WHERE id=?", (budget_id,)).fetchone())


def by_public_id(conn: sqlite3.Connection, public_id: str) -> Budget | None:
    if not PUBLIC_ID_RE.fullmatch(public_id or ""):
        return None
    return _budget(conn.execute("SELECT * FROM budgets WHERE public_id=?", (public_id,)).fetchone())


def all_budgets(conn: sqlite3.Connection, status: str | None = None) -> list[Budget]:
    sql = "SELECT * FROM budgets" + (" WHERE status=?" if status else "") + " ORDER BY id"
    return [_budget(r) for r in conn.execute(sql, (status,) if status else ())]


def role_of(conn: sqlite3.Connection, user_id: int, budget_id: int) -> str | None:
    r = conn.execute("SELECT role FROM memberships WHERE user_id=? AND budget_id=?", (user_id, budget_id)).fetchone()
    return r[0] if r else None


def owner_of(conn: sqlite3.Connection, budget_id: int) -> int | None:
    r = conn.execute("SELECT user_id FROM memberships WHERE budget_id=? AND role='owner'", (budget_id,)).fetchone()
    return r[0] if r else None


def default_for(conn: sqlite3.Connection, user: User) -> Budget | None:
    """Бюджет без заголовка: свой по умолчанию, иначе первый, где есть участие (у приглашённого только смотреть)."""
    if user.default_budget_id is not None and role_of(conn, user.id, user.default_budget_id):
        return by_id(conn, user.default_budget_id)
    r = conn.execute("SELECT b.* FROM memberships m JOIN budgets b ON b.id=m.budget_id WHERE m.user_id=? "
                     "ORDER BY m.role='owner' DESC, m.id LIMIT 1", (user.id,)).fetchone()
    return _budget(r)


def resolve(conn: sqlite3.Connection, user: User, header: str | None) -> tuple[Budget, str]:
    """→ (бюджет, роль owner|viewer|admin_view). Чужой, несуществующий, мусор в заголовке → 404 (§2.5).

    Права берутся из memberships на каждый запрос: отзыв действует сразу, кэша нет.
    """
    if header is not None:
        header = header.strip()
        if not header or len(header) > MAX_HEADER or not PUBLIC_ID_RE.fullmatch(header):
            raise not_found()
        budget = by_public_id(conn, header)
        if budget is None:
            raise not_found(header)
    else:
        budget = default_for(conn, user)
        if budget is None:
            raise not_found()
    role = role_of(conn, user.id, budget.id)
    if role is None:
        if not user.is_admin:
            raise not_found(budget.public_id)
        role = "admin_view"                         # админ видит любой бюджет, но только на чтение (п. 28а)
    if budget.status != "ok":
        if budget.status == "archived":
            raise not_found(budget.public_id)
        raise unavailable(budget.public_id)
    return budget, role


def unavailable(public_id: str) -> ApiError:
    return ApiError(ErrorCode.FORBIDDEN, "Этот бюджет временно закрыт: не открылся файл или не обновилась схема "
                    "базы. Админ увидит причину в журнале сервера.", {"reason": "budget_unavailable",
                                                                       "budget": public_id})


def note_admin_view(core_db, user: User, budget: Budget, channel: str) -> None:
    """Просмотр чужого бюджета админом — в журнал, одна запись на (админ, бюджет, день) (§4.1)."""
    day = timeutil.today().isoformat()
    target = f"budget:{budget.public_id}"
    query = ("SELECT 1 FROM core_audit WHERE action='budget.admin_view' AND user_id=? AND target=? "
             "AND substr(ts, 1, 10)=? LIMIT 1")
    with core_db.read() as conn:                  # обычно уже записано сегодня: без блокировки записи (C1 п. 6)
        if conn.execute(query, (user.id, target, day)).fetchone():
            return
    with core_db.write() as conn:
        if not conn.execute(query, (user.id, target, day)).fetchone():
            core.audit(conn, user.id, channel, "budget.admin_view", target)


def list_for(conn: sqlite3.Connection, user: User) -> list[dict]:
    """Бюджеты в переключателе: свои участия; у админа — и все остальные как admin_view (§4.1)."""
    out, seen = [], set()
    default = default_for(conn, user)
    owners = {r["budget_id"]: r["name"] for r in conn.execute(
        "SELECT m.budget_id, u.name FROM memberships m JOIN users u ON u.id=m.user_id WHERE m.role='owner'")}
    for r in conn.execute("SELECT b.*, m.role FROM memberships m JOIN budgets b ON b.id=m.budget_id "
                          "WHERE m.user_id=? AND b.status<>'archived' ORDER BY m.role='owner' DESC, m.id", (user.id,)):
        seen.add(r["id"])
        out.append({"id": r["public_id"], "name": r["name"], "role": r["role"],
                    "is_default": default is not None and default.id == r["id"], "status": r["status"],
                    "owner_name": owners.get(r["id"])})
    if user.is_admin:
        for r in conn.execute("SELECT * FROM budgets WHERE status<>'archived' ORDER BY id"):
            if r["id"] not in seen:
                out.append({"id": r["public_id"], "name": r["name"], "role": "admin_view", "is_default": False,
                            "status": r["status"], "owner_name": owners.get(r["id"])})
    return out


def create_row(conn: sqlite3.Connection, name: str, owner_id: int | None, created_by: int | None, channel: str,
               public_id: str | None = None) -> Budget:
    public_id = public_id or new_public_id()
    cur = conn.execute("INSERT INTO budgets (public_id, name, created_by, created_at) VALUES (?,?,?,?)",
                       (public_id, users.clean_name(name, DEFAULT_NAME), created_by, timeutil.now_ts()))
    budget_id = cur.lastrowid
    if owner_id is not None:
        conn.execute("INSERT INTO memberships (budget_id, user_id, role, granted_by, created_at) VALUES (?,?,?,?,?)",
                     (budget_id, owner_id, "owner", created_by, timeutil.now_ts()))
        conn.execute("UPDATE users SET default_budget_id=coalesce(default_budget_id, ?) WHERE id=?", (budget_id, owner_id))
    core.audit(conn, created_by, channel, "budget.create", f"budget:{public_id}")
    return by_id(conn, budget_id)


def grant_view(conn: sqlite3.Connection, actor: User, budget: Budget, user_id: int, channel: str) -> int:
    """Выдать просмотр (только админ, §4). Уже участник — тот же id, роль не меняется.
    Админу — нет (T3-3): он и так видит все бюджеты, а участие viewer выводило бы его просмотры из журнала."""
    target = conn.execute("SELECT is_admin FROM users WHERE id=?", (user_id,)).fetchone()
    if target is not None and target["is_admin"]:
        raise ApiError(ErrorCode.VALIDATION_ERROR, "Проверь поля.",
                       {"fields": {"user_id": "админ и так видит все бюджеты"}, "reason": "admin_sees_all"})
    existing = conn.execute("SELECT id, role FROM memberships WHERE budget_id=? AND user_id=?",
                            (budget.id, user_id)).fetchone()
    if existing:
        return existing["id"]
    cur = conn.execute("INSERT INTO memberships (budget_id, user_id, role, granted_by, created_at) VALUES (?,?,?,?,?)",
                       (budget.id, user_id, "viewer", actor.id, timeutil.now_ts()))
    core.audit(conn, actor.id, channel, "membership.grant", f"budget:{budget.public_id}",
               {"user": user_id, "role": "viewer"})
    return cur.lastrowid


def revoke(conn: sqlite3.Connection, actor: User, membership_id: int, channel: str) -> None:
    r = conn.execute("SELECT m.*, b.public_id FROM memberships m JOIN budgets b ON b.id=m.budget_id WHERE m.id=?",
                     (membership_id,)).fetchone()
    if r is None:
        raise ApiError(ErrorCode.NOT_FOUND, "Нет такого доступа.", {"entity": "membership", "id": membership_id})
    if r["role"] == "owner":
        raise ApiError(ErrorCode.FORBIDDEN, "Владельца у бюджета не отнять.", {"reason": "owner_membership"})
    conn.execute("DELETE FROM memberships WHERE id=?", (membership_id,))
    conn.execute("UPDATE users SET default_budget_id=NULL WHERE id=? AND default_budget_id=?", (r["user_id"], r["budget_id"]))
    conn.execute("UPDATE users SET bot_budget_id=NULL WHERE id=? AND bot_budget_id=?", (r["user_id"], r["budget_id"]))
    core.audit(conn, actor.id, channel, "membership.revoke", f"budget:{r['public_id']}", {"user": r["user_id"]})


def rename(conn: sqlite3.Connection, actor: User, budget: Budget, name: str, channel: str) -> None:
    name = users.check_name(name, "название")          # без управляющих символов и RTL-override (T3-6)
    conn.execute("UPDATE budgets SET name=? WHERE id=?", (name, budget.id))
    core.audit(conn, actor.id, channel, "budget.rename", f"budget:{budget.public_id}")


def set_status(conn: sqlite3.Connection, budget_id: int, status: str) -> None:
    conn.execute("UPDATE budgets SET status=? WHERE id=?", (status, budget_id))
