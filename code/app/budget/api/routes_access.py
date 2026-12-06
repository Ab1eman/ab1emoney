"""Аккаунты (docs/accounts.md §2–§4, contract.md §4.18): /me, /join, /setup, /access*.

Доступ раздаёт только админ (п. 28а): приглашения, выдача и отзыв просмотра, список людей, журнал.
Остальные видят только себя (/me) и могут сменить своё имя и привязать недостающий вход к себе (/me/link).
Заменить вход сам человек не может (FA2): прежний вход отвязывает админ (DELETE /access/users/{id}/login/{вид}).
"""
from __future__ import annotations

import json
from typing import Annotated, Literal

from fastapi import APIRouter, Request, Response
from pydantic import Field, StrictBool

from budget import schemas as S
from budget.access import budgets, core, invites, setup, user_settings, users
from budget.access.policy import BUDGET_HEADER, current_user, policy
from budget.api import common as api
from budget.errors import ApiError, ErrorCode

router = APIRouter()


class LinkIn(S.In):
    """POST /me/link (T3-8): без тела — добавить недостающий вход. {"replace": …} принимается только ради понятного
    отказа: 403 replace_via_admin (FA2 — заменить вход может только админ), у админа 403 admin_relink."""
    replace: Literal["tg", "email"] | None = None


Time = Annotated[str, Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")]


class ReminderPatchStrict(S.In):
    """PATCH /me/reminders без приведения типов (T5-24): "yes", 1, null → 422, а не молча true / «без изменений»."""
    enabled: StrictBool = None
    time: Time = None
    promises: StrictBool = None
    incomes: StrictBool = None
    obligations: StrictBool = None
    credit: StrictBool = None
    month_report: StrictBool = None
    weekly_backup: StrictBool = None
    repeat_hint: StrictBool = None


def _hub(request: Request):
    return request.app.state.access


def _channel(request: Request) -> str:
    return api.actor_of(request)


def _session_login(request: Request) -> str | None:
    """Каким входом пришёл запрос: "tg" (Mini App), "email" (Access) или None (local / сервисный токен)."""
    identity = request.state.identity
    if identity.auth_mode == "telegram" and identity.tg_user_id:
        return "tg"
    if identity.auth_mode == "cf_access" and identity.email:
        return "email"
    return None


def _link_options(user) -> dict:
    """Что даст «Вход с другого устройства» (T3-8): add — какой вход добавится ссылкой (None — оба уже есть).
    replace — всегда [] (FA2: заменить вход может только админ); поле оставлено, чтобы интерфейс v62 не сломался."""
    missing = invites.missing_logins(user)
    return {"add": None if not missing else (missing[0] if len(missing) == 1 else "any"), "replace": []}


def _me(request: Request, user) -> dict:
    hub = _hub(request)
    with hub.core.read() as conn:
        items = budgets.list_for(conn, user)
        default = budgets.default_for(conn, user)
        notice = user_settings.login_notice(conn, user.id)
        session = _session_login(request)
        options = _link_options(user)
        if notice is not None:
            notice["can_dismiss"] = any(user_settings.can_dismiss(i, session, user.login)
                                        for i in user_settings._notices(conn, user.id))
    current = request.headers.get(BUDGET_HEADER)
    if current is None or current not in {b["id"] for b in items}:
        current = default.public_id if default else (items[0]["id"] if items else None)
    # режим «только чтение» для интерфейса (T2-3 / T3-1): роль в текущем бюджете и можно ли в нём писать
    role = next((b["role"] for b in items if b["id"] == current), None)
    return {"auth_mode": request.state.identity.auth_mode,
            "user": {"id": user.id, "name": user.name, "email": user.email, "tg_user_id": user.tg_user_id,
                     "is_admin": user.is_admin, "login_notice": notice, "link_options": options,
                     "current_role": role, "can_write": role == "owner"},
            "budgets": items, "current_budget": current}


def _links(request: Request, token: str, telegram: bool = True) -> dict:
    """Ссылки приглашения. Адрес веба — от адреса запроса (за туннелем это публичный хост)."""
    config = api.config_of(request)
    base = str(request.base_url).rstrip("/") + config.base_path
    with _hub(request).core.read() as conn:
        bot = core.get_setting(conn, "tg_bot_username")
    return {"telegram": f"https://t.me/{bot}?start=inv_{token}" if telegram and bot else None,
            "web": f"{base}/join/{token}"}


# ------------------------------------------------------------------ я
@router.get("/me", dependencies=[policy("user")])
def me(request: Request):
    return api.respond(S.MeOut, _me(request, current_user(request)))


@router.patch("/me", dependencies=[policy("user")])
def patch_me(request: Request, body: S.MePatch):
    user = current_user(request)
    with _hub(request).core.write() as conn:
        users.rename(conn, user.id, body.name, _channel(request))
        user = users.by_id(conn, user.id)
    return api.respond(S.MeOut, _me(request, user))


@router.get("/me/reminders", dependencies=[policy("user")])
def get_reminders(request: Request):
    user = current_user(request)
    with _hub(request).core.read() as conn:
        return api.respond(S.ReminderSettings, user_settings.reminders(conn, user.id))


@router.patch("/me/reminders", dependencies=[policy("user")])
def patch_reminders(request: Request, body: ReminderPatchStrict):
    user = current_user(request)
    with _hub(request).core.write() as conn:
        data = user_settings.patch_reminders(conn, user.id, api.sent(body), _channel(request))
    return api.respond(S.ReminderSettings, data)


@router.post("/me/link", dependencies=[policy("user")])
def link_me(request: Request, body: LinkIn | None = None):
    """«Вход с другого устройства»: одноразовая ссылка для себя. Добавляет только НЕДОСТАЮЩИЙ вход; заменить
    имеющийся нельзя (403 replace_via_admin — FA2). Новая ссылка гасит прежние (T3-8 = T5-6)."""
    user = current_user(request)
    with _hub(request).core.write() as conn:
        row, token = invites.create_link(conn, user, _channel(request), replace=body.replace if body else None)
    return api.respond(S.LinkOut, {"links": _links(request, token, telegram=row["bind"] != "email"),
                                   "expires_at": row["expires_at"]}, status=201)


@router.delete("/me/login-notice", dependencies=[policy("user")])
def dismiss_login_notice(request: Request):
    """Закрыть плашки о входах (user.login_notice в /me). Закрывает только другой вход: плашку о новом входе сам
    этот вход не снимет — 403 notice_needs_old_login (T3-R1)."""
    user = current_user(request)
    with _hub(request).core.write() as conn:
        closed, left = user_settings.dismiss_login_notice(conn, user.id, _session_login(request), user.login)
    if left and not closed:
        raise ApiError(ErrorCode.FORBIDDEN, "Эту плашку закрывает прежний вход — открой приложение там, где входил "
                       "раньше. Если новый вход не твой — напиши администратору.", {"reason": "notice_needs_old_login"})
    return Response(status_code=204)


@router.get("/access/budgets", dependencies=[policy("user")])
def my_budgets(request: Request):
    return api.respond(S.Page[S.MeBudgetOut], api.page(_me(request, current_user(request))["budgets"]))


@router.patch("/access/budgets/{public_id}", dependencies=[policy("user")])
def rename_budget(request: Request, public_id: str, body: S.BudgetPatch):
    """Переименовать бюджет: его владелец или админ. Чужой бюджет без прав — 404, как везде."""
    user = current_user(request)
    with _hub(request).core.write() as conn:
        budget, role = budgets.resolve(conn, user, public_id)
        if role != "owner" and not user.is_admin:
            raise ApiError(ErrorCode.FORBIDDEN, "Это может только владелец бюджета.", {"reason": "owner_only"})
        budgets.rename(conn, user, budget, body.name, _channel(request))
    return api.respond(S.MeOut, _me(request, user))


# ------------------------------------------------------------------ приглашение и первый запуск
def _identity(request: Request):
    identity = request.state.identity
    if identity.auth_mode == "cf_access" and identity.email:
        return {"email": identity.email}
    if identity.auth_mode == "telegram" and identity.tg_user_id:
        return {"tg_user_id": identity.tg_user_id}
    raise ApiError(ErrorCode.FORBIDDEN, "Принять приглашение можно, войдя по почте или через Telegram.",
                   {"reason": "no_identity"})


@router.get("/join/{token}", dependencies=[policy("invitee")])
def join_preview(request: Request, token: str):
    with _hub(request).core.read() as conn:
        return api.respond(S.JoinPreviewOut, invites.preview(conn, token))


@router.post("/join", dependencies=[policy("invitee")])
def join(request: Request, body: S.JoinIn):
    who = _identity(request)
    user, _ = invites.accept(_hub(request), body.token, name=request.state.identity.name
                             if request.state.identity.auth_mode == "telegram" else None,
                             channel=_channel(request), **who)
    request.state.user = user
    return api.respond(S.MeOut, _me(request, user))


@router.post("/setup", dependencies=[policy("invitee")])
def claim_setup(request: Request, body: S.SetupIn):
    who = _identity(request)
    user, _ = setup.claim(_hub(request), body.code, name=body.name, channel=_channel(request), **who)
    request.state.user = user
    return api.respond(S.MeOut, _me(request, user))


# ------------------------------------------------------------------ админ: «Настройки → Доступ»
def _access(request: Request) -> dict:
    with _hub(request).core.read() as conn:
        people = users.all_users(conn)
        names = {u.id: u.name for u in people}
        own = {r["user_id"]: {"id": r["public_id"], "name": r["name"]} for r in conn.execute(
            "SELECT m.user_id, b.public_id, b.name FROM memberships m JOIN budgets b ON b.id=m.budget_id "
            "WHERE m.role='owner'")}
        created = {r["id"]: r["created_at"] for r in conn.execute("SELECT id, created_at FROM users")}
        linked = users.linked_at(conn)              # T3-R12: какой вход новый — видно до отвязки
        out_users = [{"id": u.id, "name": u.name, "login": u.login, "email": u.email, "tg_user_id": u.tg_user_id,
                      "is_admin": u.is_admin, "disabled": u.disabled, "last_seen_at": u.last_seen_at,
                      "created_at": created[u.id], "budget": own.get(u.id), "linked_at": linked.get(u.id, {})}
                     for u in people]
        out_budgets = []
        for b in conn.execute("SELECT * FROM budgets ORDER BY id"):
            owner = budgets.owner_of(conn, b["id"])
            viewers = [{"membership_id": m["id"], "user": {"id": m["user_id"], "name": names.get(m["user_id"], "")},
                        "since": m["created_at"]}
                       for m in conn.execute("SELECT * FROM memberships WHERE budget_id=? AND role='viewer' ORDER BY id",
                                             (b["id"],))]
            out_budgets.append({"id": b["public_id"], "name": b["name"], "status": b["status"],
                                "owner": {"id": owner, "name": names.get(owner, "")} if owner else None,
                                "viewers": viewers, "created_at": b["created_at"]})
        out_invites = [invites.out(conn, r) for r in invites.open_invites(conn)]
    return {"users": out_users, "budgets": out_budgets, "invites": out_invites}


@router.get("/access", dependencies=[policy("admin")])
def get_access(request: Request):
    return api.respond(S.AccessOut, _access(request))


@router.post("/access/invites", dependencies=[policy("admin")])
def create_invite(request: Request, body: S.InviteIn):
    # не через api.write: в ответе токен, ему в базе (и в ключах повторов) не место
    user = current_user(request)
    with _hub(request).core.write() as conn:
        row, token = invites.create(conn, user, label=body.label, kind=body.kind, grant_budget=body.grant_budget,
                                    days=body.expires_days, bind=body.bind, channel=_channel(request))
        data = invites.out(conn, row, _links(request, token, telegram=body.bind != "email"))
    return api.respond(S.InviteOut, data, status=201)


@router.delete("/access/invites/{invite_id}", dependencies=[policy("admin")])
def revoke_invite(request: Request, invite_id: int):
    with _hub(request).core.write() as conn:
        invites.revoke(conn, current_user(request), invite_id, _channel(request))
    return Response(status_code=204)


@router.post("/access/memberships", dependencies=[policy("admin")])
def grant(request: Request, body: S.MembershipIn):
    """Выдать просмотр бюджета существующему пользователю — без ссылки (§4)."""
    admin = current_user(request)
    with _hub(request).core.write() as conn:
        budget = budgets.by_public_id(conn, body.budget)
        target = users.by_id(conn, body.user_id)
        if budget is None or budget.status == "archived":
            raise ApiError(ErrorCode.VALIDATION_ERROR, "Проверь поля.", {"fields": {"budget": "нет такого бюджета"}})
        if target is None:
            raise ApiError(ErrorCode.VALIDATION_ERROR, "Проверь поля.", {"fields": {"user_id": "нет такого человека"}})
        if budgets.role_of(conn, target.id, budget.id) == "owner":
            raise ApiError(ErrorCode.VALIDATION_ERROR, "Проверь поля.", {"fields": {"user_id": "это владелец бюджета"}})
        ident = budgets.grant_view(conn, admin, budget, target.id, _channel(request))
    return api.respond(S.MembershipOut, {"membership_id": ident, "budget": budget.public_id, "user_id": target.id,
                                         "role": "viewer"}, status=201)


@router.delete("/access/memberships/{membership_id}", dependencies=[policy("admin")])
def revoke_membership(request: Request, membership_id: int):
    with _hub(request).core.write() as conn:
        budgets.revoke(conn, current_user(request), membership_id, _channel(request))
    return Response(status_code=204)


@router.patch("/access/users/{user_id}", dependencies=[policy("admin")])
def patch_user(request: Request, user_id: int, body: S.AccessUserPatch):
    admin = current_user(request)
    changes = api.sent(body)
    with _hub(request).core.write() as conn:
        if users.by_id(conn, user_id) is None:
            raise ApiError(ErrorCode.NOT_FOUND, "Нет такого пользователя.", {"entity": "user", "id": user_id})
        if changes.get("disabled") is not None:
            users.set_disabled(conn, admin, user_id, bool(changes["disabled"]), _channel(request))
        if changes.get("name"):
            users.rename(conn, user_id, changes["name"], _channel(request), actor_id=admin.id)
    return api.respond(S.AccessOut, _access(request))


@router.delete("/access/users/{user_id}/login/{kind}", dependencies=[policy("admin")])
def unlink_login(request: Request, user_id: int, kind: Literal["tg", "email"]):
    """Отвязать вход другого пользователя (FA2): только админ, не себе, не последний вход. Дальше человек привязывает
    недостающий вход обычной ссылкой «Вход с другого устройства»."""
    with _hub(request).core.write() as conn:
        users.unlink(conn, current_user(request), user_id, kind, _channel(request))
    return api.respond(S.AccessOut, _access(request))


@router.get("/access/audit", dependencies=[policy("admin")])
def access_audit(request: Request, limit: int = 200):
    limit = max(1, min(limit, 1000))
    with _hub(request).core.read() as conn:
        names = {u.id: u.name for u in users.all_users(conn)}
        rows = conn.execute("SELECT * FROM core_audit ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    items = [{"id": r["id"], "ts": r["ts"], "channel": r["channel"], "action": r["action"], "target": r["target"],
              "user": {"id": r["user_id"], "name": names.get(r["user_id"], "")} if r["user_id"] else None,
              "details": json.loads(r["details"]) if r["details"] else None} for r in rows]
    return api.respond(S.Page[S.AccessAuditOut], api.page(items))

