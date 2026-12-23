"""GET /health, GET /me, POST /auth/pin, GET /meta, GET|PATCH /settings (§5.2 «Служебное»)."""
from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Request

from budget import __version__, schemas as S, timeutil
from budget.access import users
from budget.access.policy import policy
from budget.api import common as api
from budget.auth import lan_pin
from budget.enums import CATEGORY_ICONS, OP_TYPE_LABELS
from budget.services import accounts, bootstrap, categories, common, pay, people, rates, settings, templates

router = APIRouter()

# код → (обычный знак, нужна категория, нужен человек) — §4.6
TYPES = (
    ("expense", "-", True, False), ("income", "+", True, False), ("transfer", "±", False, False),
    ("loan_out", "-", False, True), ("loan_back", "+", False, True), ("my_debt", "±", False, True),
    ("for_other", "±", False, True), ("inflow", "+", False, False), ("saving", "-", False, False),
    ("found", "±", False, False),
)


@router.get("/health", dependencies=[policy("open")])
def health(request: Request):
    """Без входа: только «сервер жив и core.sqlite читается». Ни бюджетов, ни их числа здесь нет."""
    core_db = request.app.state.access.core
    state = "missing"
    if core_db.path.is_file():
        try:
            with core_db.read() as conn:
                conn.execute("SELECT 1 FROM budgets LIMIT 1")
            state = "ok"
        except sqlite3.Error:
            state = "error"
    return api.respond(S.HealthOut, {"status": "ok", "version": __version__, "time": timeutil.now_ts(), "db": state})


@router.post("/auth/pin", dependencies=[policy("open")])
def pin(request: Request, body: S.PinIn):
    config = api.config_of(request)
    if config.auth_mode != "lan_pin":
        raise common.invalid({"pin": "вход по PIN выключен"}, "Вход по PIN не используется.")
    client = request.client.host if request.client else "?"
    request.app.state.auth.pins.check(client, body.pin, config.lan_pin)
    # имя — из core (единственный источник, B7): вход по PIN = первый админ, а не слово «Владелец» из кода
    with request.app.state.access.core.read() as conn:
        admin = users.first_admin(conn)
    response = api.respond(S.MeOut, {"auth_mode": "lan_pin",
                                     "user": {"id": admin.id if admin else None,
                                              "name": admin.name if admin else "Владелец",
                                              "email": admin.email if admin else None,
                                              "tg_user_id": admin.tg_user_id if admin else None,
                                              "is_admin": bool(admin and admin.is_admin)}})
    response.set_cookie(lan_pin.COOKIE_NAME, lan_pin.make_cookie(config.secret_key, config.lan_pin),
                        max_age=lan_pin.COOKIE_DAYS * 86400, httponly=True, samesite="strict",
                        path=f"{config.base_path}/")
    return response


@router.get("/meta", dependencies=[policy("read")])
def meta(request: Request):
    base_path = api.config_of(request).base_path
    has_token = bool(api.config_of(request).tg_bot_token)
    readonly = api.ctx_of(request).readonly

    def build(conn):
        return {"category_icons": list(CATEGORY_ICONS),
            "setup": bootstrap.setup_state(conn, has_token),
                "api_version": "1", "app_version": __version__, "base_path": base_path, "tz": "Asia/Bishkek",
                "now": timeutil.now_ts(), "accounts": accounts.list_out(conn), "groups": categories.tree(conn),
                "types": [{"code": c, "label": OP_TYPE_LABELS[c], "sign": s, "needs_category": nc,
                           "needs_person": np} for c, s, nc, np in TYPES],
                "people": people.short_list(conn), "templates": templates.list_out(conn),
                "settings": _visible_settings(conn, readonly), "rate": rates.effective(conn)}

    return api.respond(S.MetaOut, api.read(request, build))


def _visible_settings(conn, readonly: bool) -> dict:
    """viewer и просмотр админом настроек бюджета не видят (accounts.md §4; ревью C1 п. 4): в meta — только то,
    что нужно для показа; подпись владельца в банке, сводка, копии — значения по умолчанию."""
    values = settings.get_all(conn)
    if readonly:
        values.update(anonymous_counterparties=[], digest=dict(settings.DEFAULTS["digest"]),
                      backup_keep=settings.DEFAULTS["backup_keep"], hints_enabled=False)
    return values


@router.get("/settings", dependencies=[policy("owner")])
def get_settings(request: Request):
    return api.respond(S.SettingsOut, api.read(request, settings.get_all))


@router.get("/settings/pay", dependencies=[policy("owner")])
def get_pay(request: Request):
    return api.respond(S.PaySettingsOut, api.read(request, pay.state))


@router.patch("/settings/pay", dependencies=[policy("owner")])
def patch_pay(request: Request, body: S.PaySettingsPatch):
    """QR для возврата долга (§4.28). Не через api.write: реквизиты не должны остаться в ключах повторов."""
    with api.writing(request) as conn:
        out = pay.save(conn, api.sent(body), api.actor_of(request))
    return api.respond(S.PaySettingsOut, out)


@router.patch("/settings", dependencies=[policy("owner")])
def patch_settings(request: Request, body: S.SettingsPatch):
    return api.write(request, lambda c, actor: settings.patch(c, api.sent(body), actor), model=S.SettingsOut, body=body)
