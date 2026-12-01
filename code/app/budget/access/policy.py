"""Политика каждого маршрута /api/v1 (docs/accounts.md §3.2). Маршрут без политики приложение не запустит.

    @router.get("/people", dependencies=[policy("read")])

open  — все (health, вход по PIN);
invitee — вход подтверждён, но пользователем человек может ещё не быть (/join, /setup);
user  — любой приглашённый, бюджет не выбирается (/me, /join);
read  — owner, viewer, admin_view;  write, owner — только владелец бюджета;  admin — только админ сервера.

Зависимость строит BudgetCtx и кладёт его в request.state.ctx. contextvar current_budget здесь НЕ ставится:
синхронные зависимость и маршрут FastAPI выполняются в разных потоках — его ставят api/common.read()/write().
"""
from __future__ import annotations

from fastapi import Depends, FastAPI, Request
from fastapi.routing import APIRoute

from budget.access import budgets, users
from budget.errors import ApiError, ErrorCode

POLICIES = ("open", "invitee", "user", "read", "write", "owner", "admin")
ALLOWS = {"owner": frozenset({"read", "write", "owner"}), "viewer": frozenset({"read"}),
          "admin_view": frozenset({"read"})}
BUDGET_HEADER = "x-budget-id"
REASONS = {"write": "read_only", "owner": "owner_only"}
MESSAGES = {"read_only": "Это чужой бюджет — тут только просмотр.",
            "owner_only": "Это может только владелец бюджета.",
            "admin_only": "Это может только админ."}


def forbidden(reason: str, **details) -> ApiError:
    return ApiError(ErrorCode.FORBIDDEN, MESSAGES[reason], {"reason": reason, **details})


def current_user(request: Request):
    """Пользователь запроса (после проверки входа). Права — по core.sqlite на каждый запрос, без кэша."""
    user = getattr(request.state, "user", None)
    if user is not None:
        return user
    identity = getattr(request.state, "identity", None)
    if identity is None:
        raise ApiError(ErrorCode.AUTH_REQUIRED, "Нужен вход.")
    hub = request.app.state.access
    with hub.core.read() as conn:
        user = users.resolve(conn, identity, hub.config.cf_service_token_ids)
    users.touch_seen(hub.core, user)
    request.state.user = user
    return user


def budget_ctx(request: Request, user, *, required: bool = True):
    hub = request.app.state.access
    header = request.headers.get(BUDGET_HEADER)
    try:
        with hub.core.read() as conn:
            budget, role = budgets.resolve(conn, user, header)
    except ApiError:
        if required:
            raise
        return None
    channel = getattr(getattr(request.state, "identity", None), "actor", "web")
    ctx = hub.ctx(user, budget, role, channel)
    if role == "admin_view":
        budgets.note_admin_view(hub.core, user, budget, channel)
    request.state.ctx = ctx
    return ctx


def _make(name: str):
    def dependency(request: Request):
        if name == "open":
            return None
        if name == "invitee":
            if getattr(request.state, "identity", None) is None:
                raise ApiError(ErrorCode.AUTH_REQUIRED, "Нужен вход.")
            return None
        user = current_user(request)
        if name == "user":
            return user
        if name == "admin":
            if not user.is_admin:
                raise forbidden("admin_only")
            budget_ctx(request, user, required=False)      # настройки бота показывают сводку своего бюджета
            return user
        ctx = budget_ctx(request, user)
        if name not in ALLOWS[ctx.role]:
            raise forbidden(REASONS[name], budget=ctx.public_id)
        return ctx

    dependency.policy_name = name
    dependency.__name__ = f"policy_{name}"
    return dependency


_DEPENDENCIES = {name: _make(name) for name in POLICIES}


def policy(name: str):
    if name not in POLICIES:
        raise ValueError(f"нет политики {name!r}")
    return Depends(_DEPENDENCIES[name])


def route_policies(route: APIRoute, extra=()) -> list[str]:
    deps = [*extra, *(d.call for d in route.dependant.dependencies)]
    return [getattr(call, "policy_name") for call in deps if hasattr(call, "policy_name")]


def iter_api_routes(app: FastAPI):
    """(полный путь, методы, политики) всех маршрутов FastAPI, включая подключённые include_router.

    FastAPI ≥ 0.16x хранит подключённый роутер одной ленивой записью (_IncludedRouter) — в app.routes самих
    APIRoute нет, поэтому обходим вложенные роутеры сами: префикс и зависимости подключения складываются.
    """
    def walk(routes, prefix: str, extra: tuple):
        for route in routes:
            if isinstance(route, APIRoute):
                yield prefix + route.path, set(route.methods), route_policies(route, extra)
            elif hasattr(route, "original_router") and hasattr(route, "include_context"):
                ctx = route.include_context
                deps = tuple(getattr(d, "dependency", None) for d in (ctx.dependencies or ()))
                yield from walk(route.original_router.routes, prefix + (ctx.prefix or ""), extra + deps)

    yield from walk(app.routes, "", ())


def check_routes(app: FastAPI, prefixes: tuple[str, ...]) -> int:
    """Каждый маршрут API — ровно одна политика. Иначе RuntimeError: сервер не стартует (§3.2, тест I1).
    → сколько маршрутов проверено (0 — значит, обход сломался: тоже отказ)."""
    bad, checked = [], 0
    for path, methods, found in iter_api_routes(app):
        if any(path.startswith(p + "/") for p in prefixes):
            checked += 1
            if len(found) != 1:
                bad.append(f"{','.join(sorted(methods))} {path} → {found or 'нет политики'}")
    if bad:
        raise RuntimeError("маршруты без политики доступа: " + "; ".join(bad))
    if checked < 10:
        raise RuntimeError(f"проверка политик не нашла маршрутов API ({checked}) — обход маршрутов сломан")
    return checked
