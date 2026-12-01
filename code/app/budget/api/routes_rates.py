"""/rates, /rates/manual, /rates/refresh (§6.8)."""
from __future__ import annotations

from fastapi import APIRouter, Request

from budget import schemas as S, timeutil
from budget.access.policy import policy
from budget.api import common as api
from budget.services import common, rates

router = APIRouter()


def _date(value: str | None) -> str | None:
    if value:
        try:
            timeutil.parse_date(value)
        except ValueError as exc:
            raise common.invalid({"date": "нужна дата вида 2026-12-01"}) from exc
    return value


@router.get("/rates", dependencies=[policy("read")])
def get_rates(request: Request, date: str | None = None):
    on = _date(date)
    return api.respond(S.RatesOut, api.read(request, lambda c: rates.rates_out(c, on)))


@router.put("/rates/manual", dependencies=[policy("write")])
def set_manual(request: Request, body: S.ManualRateIn):
    _date(body.date)
    if not 10_000 <= body.rate_e4 <= 10_000_000:
        raise common.invalid({"rate_e4": "курс от 1 до 1000 сом за $"})
    return api.write(request, lambda c, a: rates.set_manual(c, body.date, body.rate_e4, a),
                     model=S.RatesOut, body=body)


@router.delete("/rates/manual", dependencies=[policy("write")])
def delete_manual(request: Request, date: str | None = None):
    on = _date(date)
    return api.write(request, lambda c, a: rates.delete_manual(c, on, a), model=S.RatesOut)


@router.post("/rates/refresh", dependencies=[policy("write")])
def refresh(request: Request):
    state = request.app.state
    with api.in_scope(request) as ctx:
        data = rates.refresh(ctx.db, state.config.nbkr_url, state.fetch_rate)
    return api.respond(S.RatesOut, data)
