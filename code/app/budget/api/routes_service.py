"""GET /health, GET /me, POST /auth/pin, GET /meta, GET|PATCH /settings (§5.2 «Служебное»)."""
from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Request

from budget import __version__, schemas as S, timeutil
from budget.api import common as api
from budget.auth import lan_pin
from budget.enums import CATEGORY_ICONS, OP_TYPE_LABELS
from budget.services import accounts, bootstrap, categories, common, people, rates, settings, templates

router = APIRouter()

# код → (обычный знак, нужна категория, нужен человек) — §4.6
TYPES = (
    ("expense", "-", True, False), ("income", "+", True, False), ("transfer", "±", False, False),
    ("loan_out", "-", False, True), ("loan_back", "+", False, True), ("my_debt", "±", False, True),
    ("for_other", "±", False, True), ("inflow", "+", False, False), ("saving", "-", False, False),
    ("found", "±", False, False),
)


@router.get("/health")
def health(request: Request):
    db = api.db_of(request)
    state = "missing"
    if db.path.is_file():
        try:
            with db.read() as conn:
                conn.execute("SELECT 1 FROM accounts LIMIT 1")
            state = "ok"
        except sqlite3.Error:
            state = "error"
    return api.respond(S.HealthOut, {"status": "ok", "version": __version__, "time": timeutil.now_ts(), "db": state})


@router.get("/me")
def me(request: Request):
    return api.respond(S.MeOut, request.state.identity.me())


@router.post("/auth/pin")
def pin(request: Request, body: S.PinIn):
    config = api.config_of(request)
    if config.auth_mode != "lan_pin":
        raise common.invalid({"pin": "вход по PIN выключен"}, "Вход по PIN не используется.")
    client = request.client.host if request.client else "?"
    request.app.state.auth.pins.check(client, body.pin, config.lan_pin)
    response = api.respond(S.MeOut, {"auth_mode": "lan_pin",
                                     "user": {"name": "Владелец", "email": None, "tg_user_id": None}})
    response.set_cookie(lan_pin.COOKIE_NAME, lan_pin.make_cookie(config.secret_key, config.lan_pin),
                        max_age=lan_pin.COOKIE_DAYS * 86400, httponly=True, samesite="strict",
                        path=f"{config.base_path}/")
    return response


@router.get("/meta")
def meta(request: Request):
    base_path = api.config_of(request).base_path
    has_token = bool(api.config_of(request).tg_bot_token)

    def build(conn):
        return {"category_icons": list(CATEGORY_ICONS),
            "setup": bootstrap.setup_state(conn, has_token),
                "api_version": "1", "app_version": __version__, "base_path": base_path, "tz": "Asia/Bishkek",
                "now": timeutil.now_ts(), "accounts": accounts.list_out(conn), "groups": categories.tree(conn),
                "types": [{"code": c, "label": OP_TYPE_LABELS[c], "sign": s, "needs_category": nc,
                           "needs_person": np} for c, s, nc, np in TYPES],
                "people": people.short_list(conn), "templates": templates.list_out(conn),
                "settings": settings.get_all(conn), "rate": rates.effective(conn)}

    return api.respond(S.MetaOut, api.read(request, build))


@router.get("/settings")
def get_settings(request: Request):
    return api.respond(S.SettingsOut, api.read(request, settings.get_all))


@router.patch("/settings")
def patch_settings(request: Request, body: S.SettingsPatch):
    return api.write(request, lambda c, actor: settings.patch(c, api.sent(body), actor), model=S.SettingsOut, body=body)
