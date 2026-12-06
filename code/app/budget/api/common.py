"""Общее для маршрутов: ответы по моделям контракта и запись с идемпотентностью (§5.1, §5.5)."""
from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from typing import Callable

from fastapi import Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, TypeAdapter

from budget import scope, timeutil
from budget.scope import BudgetCtx
from budget.services import common, idempotency, plan

REPLAY_HEADER = "Idempotent-Replay"
_adapters: dict = {}


def dump(model, data) -> object:
    """Проверить ответ моделью контракта и превратить в JSON-совместимый объект."""
    adapter = _adapters.get(model)
    if adapter is None:
        adapter = _adapters[model] = TypeAdapter(model)
    return adapter.dump_python(adapter.validate_python(data), mode="json", by_alias=True)


def respond(model, data, status: int = 200, headers: dict | None = None) -> JSONResponse:
    return JSONResponse(dump(model, data), status_code=status, headers=headers)


def page(items: list, total: int | None = None) -> dict:
    return {"items": items, "next_cursor": None, "total": len(items) if total is None else total}


def ctx_of(request: Request) -> BudgetCtx:
    """Контекст бюджета, построенный политикой маршрута (budget.access.policy). Глобальной базы нет:
    без контекста — ошибка программы (500 и строка в журнал), но никогда не «база по умолчанию»."""
    ctx = getattr(request.state, "ctx", None)
    if ctx is None:
        raise RuntimeError("маршрут без контекста бюджета")
    return ctx


def db_of(request: Request):
    return ctx_of(request).db


def folder_of(request: Request) -> Path:
    """Папка бюджета: фото, импорты, выгрузки, копии (то, что раньше лежало прямо в DATA_DIR)."""
    return ctx_of(request).folder


def config_of(request: Request):
    return request.app.state.config


def actor_of(request: Request) -> str:
    return request.state.identity.actor


PERSON_PRIVATE = {"phone": None, "telegram": None, "notes": None, "aliases": []}
# В-2 (решение мозга 2026-12-06): обычный зритель не видит и свободных текстов владельца — комментарии записей и
# событий долга, заметки обязательных/доходов/покупок/целей/мест, «как называю в тексте» у счетов, тексты обещаний
VIEWER_PRIVATE = {"comment": None, "note": None, "text_aliases": []}
PROMISE_PLAIN = "обещал вернуть"


def _promise_title(data: dict) -> str | None:
    """Строки прогноза и календаря из обещания: «Имя — <текст обещания>» / «Имя: <текст>» (services.forecast,
    services.calendar_events) → без текста. None — это не строка обещания."""
    ref = data.get("ref")
    if not isinstance(ref, dict) or ref.get("entity") != "promise" or not isinstance(data.get("title"), str):
        return None
    sep = ": " if "kind" in data else " — "
    return f"{data['title'].split(sep, 1)[0]}{sep}{PROMISE_PLAIN}"


def _hide(data, contacts: bool):
    """Чужой бюджет на чтение (accounts.md §3.2): фото людей не отдаются никому, кроме владельца;
    viewer (решение мозга по ревью C1) не получает и контакты людей — телефон, Telegram, заметки, алиасы,
    а с В-2 — и тексты владельца (VIEWER_PRIVATE, тексты обещаний). Админ в чужом бюджете (contacts=False) видит
    всё, кроме фото (В-1). Человек в ответе узнаётся по display_name (PersonOut, PersonShort, DebtRow);
    долги, история, рейтинг остаются."""
    if isinstance(data, dict):
        person = contacts and "display_name" in data
        promise = contacts and "trigger" in data and "text" in data          # PromiseOut
        title = _promise_title(data) if contacts else None
        out = {}
        for k, v in data.items():
            if k == "photo_url":
                out[k] = None
            elif person and k in PERSON_PRIVATE:
                out[k] = PERSON_PRIVATE[k]
            elif contacts and k in VIEWER_PRIVATE:
                out[k] = VIEWER_PRIVATE[k]
            elif promise and k == "text":
                out[k] = None
            elif title is not None and k == "title":
                out[k] = title
            else:
                out[k] = _hide(v, contacts)
        return out
    if isinstance(data, list):
        return [_hide(v, contacts) for v in data]
    return data


def read(request: Request, fn: Callable):
    ctx = ctx_of(request)
    with scope.use(ctx), ctx.db.read() as conn:
        data = fn(conn)
    return _hide(data, contacts=ctx.role == "viewer") if ctx.readonly else data


def ensure_months(request: Request, months: list[str]) -> None:
    """Ожидания из планов доходов создаются при первом обращении к месяцу (§4.7).
    Для viewer/admin_view не делается (соединение только на чтение): это сделает фоновая задача или владелец."""
    ctx = ctx_of(request)
    if ctx.readonly:
        return
    with scope.use(ctx):
        with ctx.db.read() as conn:
            missing = plan.missing_plan_incomes(conn, months)
        if missing:
            with ctx.db.write() as conn:
                plan.create_plan_incomes(conn, months)


def _idempotency_key(request: Request, payload) -> str | None:
    client_id = payload.get("client_id") if isinstance(payload, dict) else None
    key = client_id or request.headers.get("Idempotency-Key")
    if key and len(key) > idempotency.MAX_KEY:
        raise common.invalid({"Idempotency-Key": "слишком длинный ключ"})
    return key


def write(request: Request, fn: Callable, *, model=None, body: BaseModel | None = None, status: int = 200) -> Response:
    """Одна транзакция записи. fn(conn, actor) → данные или (данные, replay).

    Ключ — client_id тела или заголовок Idempotency-Key: повтор отдаёт сохранённый ответ
    (200 + Idempotent-Replay: true), тот же ключ с другим телом — 409. model=None → 204 без тела.
    """
    payload = body.model_dump(mode="json", exclude_unset=True, by_alias=True) if body is not None else None
    key = _idempotency_key(request, payload)
    path = request.url.path
    digest = idempotency.request_hash(request.method, path, payload) if key else ""
    replayed = False
    ctx = ctx_of(request)
    with scope.use(ctx), ctx.db.write() as conn:
        if key:
            hit = idempotency.lookup(conn, key, digest)
            if hit:
                stored_status, stored = hit
                headers = {REPLAY_HEADER: "true"}
                if stored_status == 204:
                    return Response(status_code=204, headers=headers)
                return JSONResponse(stored, status_code=200, headers=headers)
        result = fn(conn, actor_of(request))
        if isinstance(result, tuple):
            result, replayed = result
        if model is None:
            content, status = None, 204
        else:
            content = dump(model, result)
        if key and not replayed:
            idempotency.save(conn, key, request.method, path, digest, status, content)
    headers = {REPLAY_HEADER: "true"} if replayed else None
    if model is None:
        return Response(status_code=204, headers=headers)
    return JSONResponse(content, status_code=200 if replayed else status, headers=headers)


@contextmanager
def in_scope(request: Request):
    """Сервис, который сам открывает транзакции (импорт, копия, курс), — в контексте бюджета запроса."""
    ctx = ctx_of(request)
    with scope.use(ctx):
        yield ctx


@contextmanager
def writing(request: Request):
    """Транзакция записи без идемпотентности (ответ с секретом, файлы) — в контексте бюджета запроса."""
    ctx = ctx_of(request)
    with scope.use(ctx), ctx.db.write() as conn:
        yield conn


@contextmanager
def reading(request: Request):
    ctx = ctx_of(request)
    with scope.use(ctx), ctx.db.read() as conn:
        yield conn


def sent(body: BaseModel) -> dict:
    """Поля PATCH, которые клиент действительно прислал (null отличается от «не менять»)."""
    return body.model_dump(exclude_unset=True)


def today_month() -> str:
    return timeutil.current_month()
