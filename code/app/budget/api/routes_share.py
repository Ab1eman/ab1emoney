"""Публичная зона {BASE}/s/ — страница должника (п. 24, contract.md §4.16). Без входа, только чтение.

Это единственные адреса приложения без входа (на сервере Access пропускает только их), поэтому всё,
что начинается с /s/, обслуживается здесь и никуда дальше не проваливается: неизвестное — 404.
"""
from __future__ import annotations

import asyncio
import time
from collections import deque

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, Response
from starlette.concurrency import run_in_threadpool

from budget import schemas as S
from budget.api import common as api
from budget.errors import ERROR_STATUS, ErrorCode
from budget.services import shares

router = APIRouter()

# что отдаётся под /s/: адрес → файл в web/. Только это, поимённо
ASSETS = {"share/share.css": "share/share.css", "share/share.js": "share/share.js", "js/charts.js": "js/charts.js",
          "js/chartfx.js": "js/chartfx.js", "js/format.js": "js/format.js",
          # значок вкладки: без него браузер просит /favicon.ico, а это вне /s/ (на сервере — за входом)
          "share/icon.svg": "share/icon.svg"}
PAGE = "share/index.html"
HEADERS = {
    "X-Robots-Tag": "noindex, nofollow, noarchive", "Referrer-Policy": "no-referrer", "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    # без 'unsafe-inline': ни инлайн-скриптов, ни атрибутов style — странице должника они не нужны
    "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; "
                               "form-action 'none'",
}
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


def _data(request: Request, token: str) -> dict | None:
    with api.db_of(request).write() as conn:
        link = shares.find(conn, token)
        if not link:
            return None
        shares.mark_opened(conn, link["id"])
        return shares.public_page(conn, link)


@router.api_route("/s/{rest:path}", methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"])
async def public(request: Request, rest: str):
    limiter: Limiter = request.app.state.share_limiter
    ip = client_ip(request)
    if not limiter.hit(ip):
        return _too_often()
    if request.method not in ("GET", "HEAD"):
        return _gone()
    web = api.config_of(request).web_dir
    if rest in ASSETS:
        path = web / ASSETS[rest]
        return FileResponse(path) if path.is_file() else _gone()

    token, _, tail = rest.partition("/")
    if tail not in ("", "data") or not shares.TOKEN_RE.fullmatch(token):
        return _gone()
    if tail == "data" and request.method != "GET":
        return _gone()
    if tail == "data":
        page = await run_in_threadpool(_data, request, token)
        if page is not None:
            return api.respond(S.SharedPageOut, page)
    elif not tail:
        def valid() -> bool:
            with api.db_of(request).read() as conn:
                return shares.find(conn, token) is not None

        if await run_in_threadpool(valid):
            path = web / PAGE                   # открытие самой страницы просмотром не считается:
            return FileResponse(path) if path.is_file() else _gone()   # её грабят и роботы мессенджеров
    allowed = limiter.miss(ip)
    await asyncio.sleep(request.app.state.share_delay)
    if not allowed:
        return _too_often()
    if not tail and (web / PAGE).is_file():     # та же страница, но 404: она сама покажет «недействительна»
        return FileResponse(web / PAGE, status_code=404)
    return _gone()
