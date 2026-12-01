"""Общее для маршрутов: ответы по моделям контракта и запись с идемпотентностью (§5.1, §5.5)."""
from __future__ import annotations

from typing import Callable

from fastapi import Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, TypeAdapter

from budget import timeutil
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


def db_of(request: Request):
    return request.app.state.db


def config_of(request: Request):
    return request.app.state.config


def actor_of(request: Request) -> str:
    return request.state.identity.actor


def read(request: Request, fn: Callable):
    with db_of(request).read() as conn:
        return fn(conn)


def ensure_months(request: Request, months: list[str]) -> None:
    """Ожидания из планов доходов создаются при первом обращении к месяцу (§4.7)."""
    db = db_of(request)
    with db.read() as conn:
        missing = plan.missing_plan_incomes(conn, months)
    if missing:
        with db.write() as conn:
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
    with db_of(request).write() as conn:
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


def sent(body: BaseModel) -> dict:
    """Поля PATCH, которые клиент действительно прислал (null отличается от «не менять»)."""
    return body.model_dump(exclude_unset=True)


def today_month() -> str:
    return timeutil.current_month()
