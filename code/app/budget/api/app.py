"""create_app(): API на {BASE}/api/v1, статика web/ на {BASE}/, вход, ошибки, защита браузера.

Mini App: те же маршруты и статика под {BASE}{TG_MINIAPP_PREFIX}/ — там API принимает только
подпись Telegram. root_path не используется.
"""
from __future__ import annotations

import asyncio
import logging
import mimetypes
import re
import threading
import uuid
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as StarletteHTTPException

from budget import __version__, personal, scope, timeutil
from budget.access import budgets, core, setup, telegram_settings, users
from budget.access.hub import Hub
from budget.access.policy import check_routes, policy
from budget.api import (routes_access, routes_accounts, routes_files, routes_imports, routes_operations,
                        routes_people, routes_places, routes_plan, routes_rates, routes_reports, routes_rules,
                        routes_service, routes_share, routes_shared, routes_telegram)
from budget.auth import TG_HEADER, Authenticator, Identity
from budget.bot_supervisor import BotSupervisor
from budget.config import Config, ConfigError, is_loopback, load_config
from budget.db import Database, ReadOnlyDatabase
from budget.errors import ERROR_STATUS, ApiError, ErrorCode
from budget.services import backup, debts, idempotency, imports, plan, rates, settings

log = logging.getLogger("budget.api")
# токены в адресах (ссылка должнику, приглашение) в журнал не попадают
SECRET_IN_PATH = re.compile(r"/(s|join)/[^/]{20,}")
ROUTERS = (routes_service, routes_access, routes_accounts, routes_operations, routes_people, routes_plan,
           routes_reports, routes_rates, routes_rules, routes_imports, routes_files, routes_places, routes_telegram,
           routes_shared)
OPEN_PATHS = ("/health", "/auth/pin")
UNSAFE_METHODS = ("POST", "PUT", "PATCH", "DELETE")
MAX_BODY = imports.MAX_FILE_BYTES + 1024 * 1024
LOCAL_HOSTS = ("127.0.0.1", "localhost", "::1")
VALIDATION_RU = {"missing": "обязательное поле", "extra_forbidden": "лишнее поле",
                 "int_parsing": "нужно целое число", "int_type": "нужно целое число",
                 "string_pattern_mismatch": "неверный формат", "enum": "недопустимое значение",
                 "literal_error": "недопустимое значение", "greater_than": "слишком маленькое значение"}

# на Windows типы берутся из реестра и бывают text/plain — тогда браузер не запускает ES-модули
for ext, media in ((".js", "text/javascript"), (".mjs", "text/javascript"), (".css", "text/css"),
                   (".json", "application/json"), (".webmanifest", "application/manifest+json"),
                   (".svg", "image/svg+xml"), (".png", "image/png"), (".webp", "image/webp")):
    mimetypes.add_type(media, ext)


def error_response(code: ErrorCode, message: str, details: dict | None = None,
                   status: int | None = None) -> JSONResponse:
    return JSONResponse({"error": {"code": code.value, "message": message, "details": details or {}}},
                        status_code=status or ERROR_STATUS[code], headers={"Cache-Control": "no-store"})


def log_rejected(method: str, path: str, status: int, code: str, details: dict | None = None) -> None:
    """Отклонённый запрос — одна строка в журнал, чтобы было что разбирать, когда запись «застряла».

    Без параметров адреса и без значений: только путь, код ошибки и имена полей.
    """
    details = details or {}
    fields = details.get("fields")
    extra = f" поля: {', '.join(sorted(fields))}" if isinstance(fields, dict) else ""
    path = SECRET_IN_PATH.sub(lambda m: f"/{m.group(1)}/***", path)   # токены ссылок в журнал не попадают
    log.warning("отклонено: %s %s → %s %s%s", method, path, status, code, extra)


def host_name(host_header: str) -> str:
    """'127.0.0.1:8077' → '127.0.0.1', '[::1]:8077' → '::1'."""
    return urlsplit(f"//{host_header}").hostname or ""


def browser_guard(request: Request, config: Config) -> str | None:
    """Защита от чужих сайтов в браузере владельца. → причина отказа или None.

    * режим local без входа: Host только «этот компьютер» — иначе чужой сайт может подменить DNS
      (rebinding) и читать деньги;
    * запись: Origin (если есть) должен совпадать с Host — иначе чужая страница шлёт запросы сама.
    Подписанный запрос Mini App проверяется подписью Telegram.
    """
    if TG_HEADER in request.headers:
        return None
    host = request.headers.get("host", "")
    if config.auth_mode == "local":
        name = host_name(host)
        if name not in LOCAL_HOSTS and name not in config.extra_hosts and not is_loopback(name):
            return "Этот адрес не разрешён в режиме без входа. Открой http://127.0.0.1."
    if request.method in UNSAFE_METHODS:
        origin = request.headers.get("origin")
        if origin is not None and urlsplit(origin).netloc.lower() != host.lower():
            return "Запрос с чужого сайта отклонён."
        if request.headers.get("sec-fetch-site") == "cross-site":
            return "Запрос с чужого сайта отклонён."
    return None


def _maintenance(app: FastAPI) -> None:
    """Раз в день по всем бюджетам (accounts.md §3.7): просроченные обещания, старые ключи идемпотентности;
    после 9:00 — курс НБКР. Ошибка в одном бюджете не останавливает остальные (в журнал — public_id и вид ошибки)."""
    now = timeutil.now()
    state = app.state
    today = now.date().isoformat()
    if state.maintenance_day != today:
        state.maintenance_day = today
        for ctx in state.access.each_budget():
            try:
                with scope.use(ctx), ctx.db.write() as conn:
                    debts.mark_broken(conn)
                    idempotency.purge(conn)
                    # ожидания из планов доходов на текущий месяц: viewer их сам не создаст (§3.1)
                    plan.create_plan_incomes(conn, [timeutil.current_month()])
            except Exception as exc:  # noqa: BLE001
                log.error("ежедневное обслуживание бюджета %s не прошло: %s", ctx.public_id, type(exc).__name__)
    if state.config.nbkr_auto and _rate_due(state, now, today):
        threading.Thread(target=refresh_rates_everywhere, args=(state,), daemon=True).start()


def refresh_rates_everywhere(state) -> None:
    """Курс НБКР один раз из сети → в каждый рабочий бюджет (ручной курс у каждого свой, §1.5)."""
    try:
        on, value = (state.fetch_rate or rates.fetch_nbkr)(state.config.nbkr_url)
    except Exception as exc:  # noqa: BLE001 — нет сети: действует последний курс
        log.warning("курс НБКР не обновлён: %s", type(exc).__name__)
        return
    for ctx in state.access.each_budget():
        try:
            with scope.use(ctx), ctx.db.write() as conn:
                rates.save_nbkr(conn, on, value)
        except Exception as exc:  # noqa: BLE001
            log.warning("курс не записан в бюджет %s: %s", ctx.public_id, type(exc).__name__)


def _rate_due(state, now, today: str) -> bool:
    """Раз в день после 9:00; а пока хоть в одном бюджете нет ни одного курса НБКР — сразу, не дожидаясь утра."""
    if now.hour >= 9 and state.rate_day != today:
        state.rate_day = today
        state.rate_checked = True
        return True
    if state.rate_checked:
        return False
    state.rate_checked = True
    for ctx in state.access.each_budget():
        with ctx.db.read() as conn:
            if not conn.execute("SELECT 1 FROM rates WHERE source='nbkr' LIMIT 1").fetchone():
                return True
    return False


def autobackup_everywhere(state) -> None:
    """При старте: копия каждого бюджета, если его последней копии больше суток (в папке бюджета)."""
    for ctx in state.access.each_budget():
        try:
            with scope.use(ctx):
                with ctx.db.read() as conn:
                    keep = settings.get(conn, "backup_keep")
                backup.auto_if_stale(ctx.db, ctx.folder, keep)
        except Exception as exc:  # noqa: BLE001 — без копии сервер всё равно должен подняться
            log.error("автокопия бюджета %s не получилась: %s", ctx.public_id, type(exc).__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    config: Config = app.state.config
    if config.autobackup:
        await run_in_threadpool(autobackup_everywhere, app.state)
    app.state.bot.start()
    try:
        yield
    finally:
        await app.state.bot.stop()


def _adopt_single_db(hub: Hub, db: Database) -> None:
    """create_app(db=…): готовый файл — бюджет №1 админа (тесты и прежние вызовы с одной базой).

    Админ — из BUDGET_ADMIN_EMAIL / BUDGET_ADMIN_TG_ID (или единственного TG_ALLOWED_USER_IDS), как при переносе.
    personal.json этого бюджета — прежний общий файл (personal.legacy_path()), как у владельца после переноса.
    """
    config = hub.config
    with hub.core.write() as conn:
        public_id = core.get_setting(conn, "pinned_budget")
        if public_id is None:
            admin = users.first_admin(conn)
            if admin is None:
                ids = sorted(config.tg_allowed_user_ids)
                tg = config.admin_tg_id or (ids[0] if len(ids) == 1 else None)
                admin_id = users.create(conn, name="Владелец", email=config.admin_email or None, tg_user_id=tg,
                                        is_admin=True)
            else:
                admin_id = admin.id
            budget = budgets.create_row(conn, budgets.DEFAULT_NAME, admin_id, admin_id, "system")
            public_id = budget.public_id
            core.put_setting(conn, "pinned_budget", public_id)
    hub.registry.pin(public_id, db, db.path.parent, personal.legacy_path())


def build_hub(config: Config, db: Database | None = None) -> Hub:
    """core.sqlite + все бюджеты: миграции, умолчания. Без молчаливой автомиграции старой базы на проде (§6.1)."""
    hub = Hub(config)
    if db is None and config.legacy_db_path.is_file() and not hub.core.path.is_file():
        raise ConfigError(f"Найдена база до аккаунтов ({config.legacy_db_path.name}), а core.sqlite нет. "
                          "Перенеси её: python -m budget accounts migrate")
    hub.core.init()
    if db is not None:
        _adopt_single_db(hub, db)
    else:
        code = setup.ensure_admin(hub)
        if code:
            log.warning("ПЕРВЫЙ ЗАПУСК: админа ещё нет. Код первого запуска: %s — введи его в приложении "
                        "или отправь боту /start setup_%s", code, code)
    with hub.core.read() as conn:
        items = budgets.all_budgets(conn, "ok")
    for budget in items:
        hub.init_budget(budget)
    return hub


def create_app(config: Config | None = None, *, db: Database | None = None,
               authenticator: Authenticator | None = None, fetch_rate=None) -> FastAPI:
    config = config or load_config()
    config.check_safety()
    config.data_dir.mkdir(parents=True, exist_ok=True)
    hub = build_hub(config, db)
    telegram_settings.apply(config, hub.core)     # заданное в приложении главнее .env

    app = FastAPI(title="Ab1emoney", version=__version__, docs_url=None, redoc_url=None, openapi_url=None,
                  lifespan=lifespan)
    app.state.config = config
    app.state.access = hub                        # глобальной базы нет: данные — только через BudgetCtx (§3.1)
    app.state.auth = authenticator or Authenticator(config)
    app.state.fetch_rate = fetch_rate
    app.state.maintenance_day = None
    app.state.rate_day = None
    app.state.rate_checked = False
    app.state.bot = BotSupervisor(app.state)
    app.state.verify_token = routes_telegram.verify_with_telegram     # в тестах подменяется: без сети
    app.state.share_limiter = routes_share.Limiter()
    app.state.share_delay = routes_share.BAD_DELAY

    base = config.base_path
    tg = f"{base}{config.tg_miniapp_prefix}"
    api_prefix, tg_api_prefix = f"{base}/api/v1", f"{tg}/api/v1"
    share_prefix = f"{base}/s/"       # единственная зона без входа: страница должника (п. 24)

    # ------------------------------------------------------------ ошибки
    @app.exception_handler(ApiError)
    async def on_api_error(request: Request, exc: ApiError):
        response = error_response(exc.code, exc.message, exc.details)
        log_rejected(request.method, request.url.path, response.status_code, exc.code.value, exc.details)
        return response

    @app.exception_handler(ReadOnlyDatabase)
    async def on_read_only(request: Request, exc: ReadOnlyDatabase):
        # страховка под политикой: запись через соединение только на чтение (viewer, просмотр админом)
        ctx = getattr(request.state, "ctx", None)
        details = {"reason": "read_only", "budget": getattr(ctx, "public_id", None)}
        log_rejected(request.method, request.url.path, 403, ErrorCode.FORBIDDEN.value)
        return error_response(ErrorCode.FORBIDDEN, "Это чужой бюджет — тут только просмотр.", details)

    @app.exception_handler(RequestValidationError)
    async def on_validation(request: Request, exc: RequestValidationError):
        errors = exc.errors()
        if any(e["type"] == "json_invalid" for e in errors):
            log_rejected(request.method, request.url.path, 400, ErrorCode.BAD_REQUEST.value)
            return error_response(ErrorCode.BAD_REQUEST, "Тело запроса — не JSON.")
        fields = {}
        for e in errors:
            where = ".".join(str(x) for x in e["loc"] if x not in ("body", "query", "path"))
            fields[where or "body"] = VALIDATION_RU.get(e["type"], e["msg"])
        response = error_response(ErrorCode.VALIDATION_ERROR, "Проверь поля.", {"fields": fields})
        log_rejected(request.method, request.url.path, response.status_code,
                     ErrorCode.VALIDATION_ERROR.value, {"fields": fields})
        return response

    @app.exception_handler(StarletteHTTPException)
    async def on_http(request: Request, exc: StarletteHTTPException):
        if request.method in UNSAFE_METHODS:
            log_rejected(request.method, request.url.path, exc.status_code, "http")
        if exc.status_code == 404:
            return error_response(ErrorCode.NOT_FOUND, "Нет такой страницы.")
        return error_response(ErrorCode.BAD_REQUEST, "Так обратиться нельзя.", status=exc.status_code)

    def internal_error() -> JSONResponse:
        trace_id = uuid.uuid4().hex[:12]
        log.exception("внутренняя ошибка %s", trace_id)
        return error_response(ErrorCode.INTERNAL, "Что-то пошло не так.", {"trace_id": trace_id})

    # ------------------------------------------------------------ вход и заголовки
    @app.middleware("http")
    async def guard(request: Request, call_next):
        path = request.url.path
        miniapp = path == tg or path.startswith(tg + "/")
        is_api = path.startswith(api_prefix + "/") or path.startswith(tg_api_prefix + "/")
        shared = path.startswith(share_prefix)
        try:
            reason = browser_guard(request, config)
            if reason:
                log_rejected(request.method, path, 403, ErrorCode.FORBIDDEN.value)
                return error_response(ErrorCode.FORBIDDEN, reason)
            length = request.headers.get("content-length", "")
            if length.isdigit() and int(length) > MAX_BODY:
                log_rejected(request.method, path, 413, ErrorCode.FILE_TOO_LARGE.value)
                return error_response(ErrorCode.FILE_TOO_LARGE, "Слишком большой запрос.", {"max_bytes": MAX_BODY})
            if shared:
                # без входа: всё под этим префиксом обслуживает только routes_share (там же 404 на постороннее)
                response = await call_next(request)
                response.headers.update(routes_share.HEADERS)
                return response
            if is_api:
                sub = path[len(tg_api_prefix if path.startswith(tg_api_prefix + "/") else api_prefix):]
                if sub not in OPEN_PATHS:
                    request.state.identity = await run_in_threadpool(
                        app.state.auth.authenticate, request.headers, request.cookies, miniapp_only=miniapp)
                    await run_in_threadpool(_maintenance, app)
                else:
                    request.state.identity = Identity(config.auth_mode, "web")
            elif config.auth_mode == "cf_access" and not miniapp:
                # на сервере Access закрывает всё, включая статику (кроме путей Mini App)
                await run_in_threadpool(app.state.auth.authenticate, request.headers, request.cookies)
            response = await call_next(request)
        except ApiError as exc:
            response = error_response(exc.code, exc.message, exc.details)
            log_rejected(request.method, path, response.status_code, exc.code.value, exc.details)
            return response
        except Exception:  # noqa: BLE001
            return internal_error()
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        if is_api:
            response.headers.setdefault("Cache-Control", "no-store")
            ctx = getattr(request.state, "ctx", None)
            if ctx is not None:
                response.headers["X-Budget-Id"] = ctx.public_id     # чей ответ — ключ кэша клиента (§3.6)
                if ctx.readonly:
                    response.headers["X-Budget-Cache"] = "no"       # чужой бюджет на устройстве не кэшируется
        else:
            response.headers.setdefault("Cache-Control", "no-cache")
            if not miniapp:       # Telegram Web открывает Mini App во фрейме
                response.headers.setdefault("Content-Security-Policy", "frame-ancestors 'none'")
        return response

    app.include_router(routes_share.router, prefix=base)     # раньше статики: под /s/ она не отвечает
    for module in ROUTERS:
        app.include_router(module.router, prefix=api_prefix)
        app.include_router(module.router, prefix=tg_api_prefix)

    @app.api_route(api_prefix + "/{rest:path}", methods=["GET", *UNSAFE_METHODS], dependencies=[policy("open")])
    @app.api_route(tg_api_prefix + "/{rest:path}", methods=["GET", *UNSAFE_METHODS], dependencies=[policy("open")])
    async def unknown_api(request: Request, rest: str):
        log_rejected(request.method, request.url.path, 404, ErrorCode.NOT_FOUND.value)
        return error_response(ErrorCode.NOT_FOUND, "Нет такого адреса API.", {"entity": "route", "id": rest})

    check_routes(app, (api_prefix, tg_api_prefix))     # маршрут без политики — сервер не стартует (§3.2)
    _mount_web(app, config, tg)
    return app


def _mount_web(app: FastAPI, config: Config, tg: str) -> None:
    web = config.web_dir
    if not (web / "index.html").is_file():
        log.warning("нет папки интерфейса %s — отдаю только API", web)
        return

    def index_for(prefix: str):
        async def index():
            html = (web / "index.html").read_text(encoding="utf-8")
            return HTMLResponse(html.replace('<base href="./">', f'<base href="{prefix}/">', 1))

        return index

    # страница приглашения {BASE}/join/<токен> (accounts.md §2.3): то же приложение, оно само читает адрес.
    # На сервере — за Access, как вся статика (почту приглашённого подтверждает Access)
    app.get(f"{config.base_path}/join/{{token}}")(index_for(config.base_path))
    for prefix in (tg, config.base_path):
        app.get(f"{prefix}/")(index_for(prefix))
        app.get(f"{prefix}/index.html")(index_for(prefix))
        if prefix:
            async def redirect(prefix: str = prefix):
                return RedirectResponse(f"{prefix}/", status_code=307)

            app.get(prefix)(redirect)
    app.mount(tg, StaticFiles(directory=web), name="miniapp")
    app.mount(config.base_path or "/", StaticFiles(directory=web), name="web")
