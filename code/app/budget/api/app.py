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

from budget import __version__, timeutil
from budget.api import (routes_accounts, routes_files, routes_imports, routes_operations, routes_people,
                        routes_places, routes_plan, routes_rates, routes_reports, routes_rules, routes_service,
                        routes_share, routes_telegram)
from budget.auth import TG_HEADER, Authenticator, Identity
from budget.bot_supervisor import BotSupervisor
from budget.config import Config, is_loopback, load_config
from budget.db import Database
from budget.errors import ERROR_STATUS, ApiError, ErrorCode
from budget.services import (accounts, backup, bootstrap, categories, debts, idempotency, imports, rates, settings,
                             telegram_settings)

log = logging.getLogger("budget.api")
SHARE_TOKEN_IN_PATH = re.compile(r"/s/[^/]{20,}")
ROUTERS = (routes_service, routes_accounts, routes_operations, routes_people, routes_plan, routes_reports,
           routes_rates, routes_rules, routes_imports, routes_files, routes_places, routes_telegram)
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
    path = SHARE_TOKEN_IN_PATH.sub("/s/***", path)      # токен ссылки должнику в журнал не попадает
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
    """Раз в день: просроченные обещания, старые ключи идемпотентности; после 9:00 — курс НБКР."""
    now = timeutil.now()
    state = app.state
    today = now.date().isoformat()
    if state.maintenance_day != today:
        state.maintenance_day = today
        try:
            with state.db.write() as conn:
                debts.mark_broken(conn)
                idempotency.purge(conn)
        except Exception:  # noqa: BLE001
            log.exception("ежедневное обслуживание не прошло")
    if state.config.nbkr_auto and _rate_due(state, now, today):

        def fetch() -> None:
            try:
                rates.refresh(state.db, state.config.nbkr_url, state.fetch_rate)
            except Exception as exc:  # noqa: BLE001 — нет сети: действует последний курс
                log.warning("курс НБКР не обновлён: %s", type(exc).__name__)

        threading.Thread(target=fetch, daemon=True).start()


def _rate_due(state, now, today: str) -> bool:
    """Раз в день после 9:00; а пока в базе нет ни одного курса НБКР — сразу, не дожидаясь утра."""
    if now.hour >= 9 and state.rate_day != today:
        state.rate_day = today
        state.rate_checked = True
        return True
    if state.rate_checked:
        return False
    state.rate_checked = True
    with state.db.read() as conn:
        return not conn.execute("SELECT 1 FROM rates WHERE source='nbkr' LIMIT 1").fetchone()


@asynccontextmanager
async def lifespan(app: FastAPI):
    config: Config = app.state.config
    if config.autobackup:
        try:
            with app.state.db.read() as conn:
                keep = settings.get(conn, "backup_keep")
            await run_in_threadpool(backup.auto_if_stale, app.state.db, config.data_dir, keep)
        except Exception:  # noqa: BLE001 — без копии сервер всё равно должен подняться
            log.exception("автокопия не получилась")
    app.state.bot.start()
    try:
        yield
    finally:
        await app.state.bot.stop()


def create_app(config: Config | None = None, *, db: Database | None = None,
               authenticator: Authenticator | None = None, fetch_rate=None) -> FastAPI:
    config = config or load_config()
    config.check_safety()
    config.data_dir.mkdir(parents=True, exist_ok=True)
    db = db or Database(config.db_path)
    db.init()
    bootstrap.ensure_defaults(db)                 # только на совсем пустой базе
    with db.write() as conn:                      # «как называю в тексте» из прежней версии — один раз
        accounts.seed_text_aliases(conn)
        categories.seed_icons(conn)
    telegram_settings.apply(config, db)           # заданное в приложении главнее .env

    app = FastAPI(title="Ab1emoney", version=__version__, docs_url=None, redoc_url=None, openapi_url=None,
                  lifespan=lifespan)
    app.state.config = config
    app.state.db = db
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
        else:
            response.headers.setdefault("Cache-Control", "no-cache")
            if not miniapp:       # Telegram Web открывает Mini App во фрейме
                response.headers.setdefault("Content-Security-Policy", "frame-ancestors 'none'")
        return response

    app.include_router(routes_share.router, prefix=base)     # раньше статики: под /s/ она не отвечает
    for module in ROUTERS:
        app.include_router(module.router, prefix=api_prefix)
        app.include_router(module.router, prefix=tg_api_prefix)

    @app.api_route(api_prefix + "/{rest:path}", methods=["GET", *UNSAFE_METHODS])
    @app.api_route(tg_api_prefix + "/{rest:path}", methods=["GET", *UNSAFE_METHODS])
    async def unknown_api(request: Request, rest: str):
        log_rejected(request.method, request.url.path, 404, ErrorCode.NOT_FOUND.value)
        return error_response(ErrorCode.NOT_FOUND, "Нет такого адреса API.", {"entity": "route", "id": rest})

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

    for prefix in (tg, config.base_path):
        app.get(f"{prefix}/")(index_for(prefix))
        app.get(f"{prefix}/index.html")(index_for(prefix))
        if prefix:
            async def redirect(prefix: str = prefix):
                return RedirectResponse(f"{prefix}/", status_code=307)

            app.get(prefix)(redirect)
    app.mount(tg, StaticFiles(directory=web), name="miniapp")
    app.mount(config.base_path or "/", StaticFiles(directory=web), name="web")
