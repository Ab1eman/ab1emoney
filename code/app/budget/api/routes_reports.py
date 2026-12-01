"""/reports/month, /reports/months, /reports/breakdown, /forecast, /calendar, /hints."""
from __future__ import annotations

from fastapi import APIRouter, Query, Request

from budget import schemas as S
from budget.api import common as api
from budget.services import backup, breakdown, calendar_events, forecast, hints, plan, reports

router = APIRouter()


@router.get("/reports/month")
def month_report(request: Request, month: str | None = None):
    month = plan.check_month(month or api.today_month())
    return api.respond(S.MonthReport, api.read(request, lambda c: reports.month_report(c, month)))


@router.get("/reports/months")
def months(request: Request, month_from: str | None = Query(None, alias="from"),
           month_to: str | None = Query(None, alias="to")):
    for value, field in ((month_from, "from"), (month_to, "to")):
        if value:
            plan.check_month(value, field)
    return api.respond(S.MonthsOut, api.read(request, lambda c: reports.months_series(c, month_from, month_to)))


@router.get("/reports/breakdown")
def get_breakdown(request: Request, month: str | None = None, month_from: str | None = Query(None, alias="from"),
                  month_to: str | None = Query(None, alias="to"), group: str | None = None,
                  category: str | None = None, place: str | None = None, person: int | None = None):
    focus, window = breakdown.resolve_window(month, month_from, month_to)
    return api.respond(S.BreakdownOut, api.read(request, lambda c: breakdown.breakdown(
        c, focus, window, group=group, category=category, place=place, person=person)))


@router.get("/forecast")
def get_forecast(request: Request, month: str | None = None):
    month = plan.check_month(month or api.today_month())
    api.ensure_months(request, [month])
    return api.respond(S.ForecastOut, api.read(request, lambda c: forecast.forecast(c, month)))


@router.get("/calendar")
def calendar(request: Request, date_from: str | None = Query(None, alias="from"),
             date_to: str | None = Query(None, alias="to")):
    first, last = calendar_events.parse_range(date_from, date_to)
    api.ensure_months(request, calendar_events.months_between(first, last))
    return api.respond(S.CalendarOut, api.read(request, lambda c: calendar_events.calendar(c, first, last)))


@router.get("/hints")
def get_hints(request: Request):
    api.ensure_months(request, [api.today_month()])
    last = backup.latest_ts(api.config_of(request).backups_dir)
    data = api.read(request, lambda c: hints.hints(c, last, check_backup=True))
    return api.respond(S.HintsOut, data)
