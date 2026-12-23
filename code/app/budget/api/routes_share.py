"""Публичная зона {BASE}/s/ — страница должника (п. 24, contract.md §4.16). Без входа, только чтение.

Единственная запись — POST /s/<токен>/paid, «Я перевёл» (§4.28): кладёт вопрос владельцу, долга не меняет.

Это единственные адреса приложения без входа (на сервере Access пропускает только их), поэтому всё,
что начинается с /s/, обслуживается здесь и никуда дальше не проваливается: неизвестное — 404.
"""
from __future__ import annotations

import asyncio
import time
from collections import deque

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, Response
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from budget import schemas as S, scope
from budget.access import shares as access_shares
from budget.api import common as api
from budget.errors import ERROR_STATUS, ApiError, ErrorCode
from budget.services import pay, shares

router = APIRouter()

# что отдаётся под /s/: адрес → файл в web/. Только это, поимённо
ASSETS = {"share/share.css": "share/share.css", "share/share.js": "share/share.js", "js/charts.js": "js/charts.js",
          "js/chartfx.js": "js/chartfx.js", "js/format.js": "js/format.js",
          # значок вкладки: без него браузер просит /favicon.ico, а это вне /s/ (на сервере — за входом)
          "share/icon.svg": "share/icon.svg", "share/qr.js": "share/qr.js"}
PAGE = "share/index.html"
HEADERS = {
    "X-Robots-Tag": "noindex, nofollow, noarchive", "Referrer-Policy": "no-referrer", "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    # без 'unsafe-inline': ни инлайн-скриптов, ни атрибутов style — странице должника они не нужны
    "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; "
                               "form-action 'none'",
}
MAX_BODY = 200           # {"amount": …} — больше в «Я перевёл» ничего нет
BAD_DELAY = 0.4          # пауза перед ответом на чужой токен: перебор и так безнадёжен (256 бит), но не бесплатен


class Limiter:
    """Скользящая минута в памяти (процесс один). Считает все запросы адреса и отдельно — неудачные."""

    def __init__(self, per_ip: int = 120, bad_per_ip: int = 20, bad_total: int = 200, clock=time.monotonic):
        self.per_ip, self.bad_per_ip, self.bad_total, self.clock = per_ip, bad_per_ip, bad_total, clock
        self._hits: dict[str, deque] = {}
        self._bad: dict[str, deque] = {}
        self._all_bad: deque = deque()

    def _recent(self, queue: deque) -> int:
        border = self.clock() - 60
        while queue and queue[0] <= border:
            queue.popleft()
        return len(queue)

    def _of(self, table: dict[str, deque], key: str) -> deque:
        if len(table) > 5000:           # чтобы поток разных адресов не занял память
            for stale in [k for k, q in table.items() if not self._recent(q)] or list(table):
                del table[stale]
        return table.setdefault(key, deque())

    def hit(self, ip: str) -> bool:
        """Учесть запрос. False — этот адрес пора притормозить."""
        queue = self._of(self._hits, ip)
        if self._recent(queue) >= self.per_ip or self._recent(self._of(self._bad, ip)) >= self.bad_per_ip:
            return False
        queue.append(self.clock())
        return True

    def miss(self, ip: str) -> bool:
        """Учесть неверный токен. False — неверных слишком много в сумме по всем адресам."""
        self._of(self._bad, ip).append(self.clock())
        allowed = self._recent(self._all_bad) < self.bad_total
        self._all_bad.append(self.clock())
        return allowed                  # действующие ссылки этот общий счётчик не задевает


def client_ip(request: Request) -> str:
    # на сервере запрос приходит из туннеля: настоящий адрес Cloudflare кладёт в CF-Connecting-IP
    if api.config_of(request).auth_mode == "cf_access":
        forwarded = request.headers.get("cf-connecting-ip")
        if forwarded:
            return forwarded[:64]
    return request.client.host if request.client else "?"


def _error(code: ErrorCode, message: str) -> Response:
    from budget.api.app import error_response

    return error_response(code, message, status=ERROR_STATUS[code])


def _gone() -> Response:
    """Неизвестная, отозванная, просроченная ссылка и любой посторонний адрес под /s/ — один и тот же ответ."""
    return _error(ErrorCode.SHARE_NOT_FOUND, "Ссылка недействительна.")


def _too_often() -> Response:
    return _error(ErrorCode.RATE_LIMITED, "Слишком много запросов. Подожди минуту.")


def _budget_ctx(request: Request, token: str):
    """Токен → бюджет по core.share_routes → контекст системы этого бюджета. Нет маршрута — None (§3.5)."""
    hub = request.app.state.access
    budget = access_shares.budget_for(hub, token)
    if budget is None:
        return None
    try:
        return hub.system_ctx(budget, "web")
    except ApiError:
        return None


def _data(request: Request, token: str) -> dict | None:
    ctx = _budget_ctx(request, token)
    if ctx is None:
        return None
    with scope.use(ctx):
        with ctx.db.read() as conn:
            link = shares.find(conn, token)
            if not link:
                return None
            page = shares.public_page(conn, link)
        with ctx.db.write() as conn:          # счётчик просмотров — отдельной короткой записью
            shares.mark_opened(conn, link["id"])
    return page


def _valid(request: Request, token: str) -> bool:
    ctx = _budget_ctx(request, token)
    if ctx is None:
        return False
    with scope.use(ctx), ctx.db.read() as conn:
        return shares.find(conn, token) is not None


def _paid(request: Request, token: str, amount: int) -> dict | None:
    ctx = _budget_ctx(request, token)
    if ctx is None:
        return None
    with scope.use(ctx), ctx.db.write() as conn:
        link = shares.find(conn, token)
        if not link:
            return None
        pay.claim(conn, link, amount)
        return shares.public_page(conn, link)


async def _amount(request: Request) -> int | None:
    """Тело «Я перевёл». Читаем не больше MAX_BODY: зона открыта всем."""
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_BODY:
            return None
    try:
        return S.SharedPaidIn.model_validate_json(body).amount
    except ValidationError:
        return None


@router.api_route("/s/{rest:path}", methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"])
async def public(request: Request, rest: str):
    limiter: Limiter = request.app.state.share_limiter
    ip = client_ip(request)
    if not limiter.hit(ip):
        return _too_often()
    token, _, tail = rest.partition("/")
    if request.method == "POST" and tail == "paid" and shares.TOKEN_RE.fullmatch(token):
        return await _paid_answer(request, limiter, ip, token)
    if request.method not in ("GET", "HEAD"):
        return _gone()
    web = api.config_of(request).web_dir
    if rest in ASSETS:
        path = web / ASSETS[rest]
        return FileResponse(path) if path.is_file() else _gone()

    if tail not in ("", "data") or not shares.TOKEN_RE.fullmatch(token):
        return _gone()
    if tail == "data" and request.method != "GET":
        return _gone()
    if tail == "data":
        page = await run_in_threadpool(_data, request, token)
        if page is not None:
            return api.respond(S.SharedSpacePageOut if page.get("view") == "shared" else S.SharedPageOut, page)
    elif not tail:
        if await run_in_threadpool(_valid, request, token):
            path = web / PAGE                   # открытие самой страницы просмотром не считается:
            return FileResponse(path) if path.is_file() else _gone()   # её грабят и роботы мессенджеров
    refused = await _refuse(request, limiter, ip)
    if refused:
        return refused
    if not tail and (web / PAGE).is_file():     # та же страница, но 404: она сама покажет «недействительна»
        return FileResponse(web / PAGE, status_code=404)
    return _gone()


async def _refuse(request: Request, limiter: Limiter, ip: str) -> Response | None:
    """Неверный токен: учесть и выждать. Ответ — если неверных уже слишком много."""
    allowed = limiter.miss(ip)
    await asyncio.sleep(request.app.state.share_delay)
    return None if allowed else _too_often()


async def _paid_answer(request: Request, limiter: Limiter, ip: str, token: str) -> Response:
    amount = await _amount(request)
    if amount is None:
        return _error(ErrorCode.VALIDATION_ERROR, "Проверьте сумму.")
    try:
        page = await run_in_threadpool(_paid, request, token, amount)
    except ApiError as exc:
        return _error(exc.code, exc.message)
    if page is None:
        return await _refuse(request, limiter, ip) or _gone()
    return api.respond(S.SharedPageOut, page)
