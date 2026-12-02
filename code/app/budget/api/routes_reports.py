"""/reports/month, /reports/months, /reports/breakdown, /forecast, /calendar, /hints."""
from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Query, Request

from budget import schemas as S, timeutil
from budget.access.policy import policy
from budget.api import common as api
from budget.services import (backup, breakdown, calendar_events, common, forecast, hints, plan, repeat, reports,
                             schedule)

router = APIRouter()


@router.get("/reports/month", dependencies=[policy("read")])
def month_report(request: Request, month: str | None = None):
    month = plan.check_month(month or api.today_month())
    return api.respond(S.MonthReport, api.read(request, lambda c: reports.month_report(c, month)))


@router.get("/reports/months", dependencies=[policy("read")])
def months(request: Request, month_from: str | None = Query(None, alias="from"),
           month_to: str | None = Query(None, alias="to")):
    for value, field in ((month_from, "from"), (month_to, "to")):
        if value:
            plan.check_month(value, field)
    return api.respond(S.MonthsOut, api.read(request, lambda c: reports.months_series(c, month_from, month_to)))


@router.get("/reports/breakdown", dependencies=[policy("read")])
def get_breakdown(request: Request, month: str | None = None, month_from: str | None = Query(None, alias="from"),
                  month_to: str | None = Query(None, alias="to"), group: str | None = None,
                  category: str | None = None, place: str | None = None, person: int | None = None):
    focus, window = breakdown.resolve_window(month, month_from, month_to)
    return api.respond(S.BreakdownOut, api.read(request, lambda c: breakdown.breakdown(
        c, focus, window, group=group, category=category, place=place, person=person)))


@router.get("/forecast", dependencies=[policy("read")])
def get_forecast(request: Request, month: str | None = None):
    month = plan.check_month(month or api.today_month())
    api.ensure_months(request, [month])
    return api.respond(S.ForecastOut, api.read(request, lambda c: forecast.forecast(c, month)))


@router.get("/calendar", dependencies=[policy("read")])
def calendar(request: Request, date_from: str | None = Query(None, alias="from"),
             date_to: str | None = Query(None, alias="to")):
    first, last = calendar_events.parse_range(date_from, date_to)
    api.ensure_months(request, calendar_events.months_between(first, last))
    return api.respond(S.CalendarOut, api.read(request, lambda c: calendar_events.calendar(c, first, last)))


@router.get("/hints", dependencies=[policy("write")])
def get_hints(request: Request):
    api.ensure_months(request, [api.today_month()])
    last = backup.latest_ts(api.folder_of(request) / "backups")
    data = api.read(request, lambda c: hints.hints(c, last, check_backup=True))
    return api.respond(S.HintsOut, data)


@router.get("/suggestions/repeat", dependencies=[policy("write")])
def repeat_suggestions(request: Request, at: str | None = None, limit: int = 5):
    """«Как вчера» (волна 6): привычные траты на это время дня. at — момент (ISO, по умолчанию сейчас)."""
    try:
        moment = datetime.fromisoformat(timeutil.normalize_ts(at)) if at else timeutil.now()
    except ValueError:
        raise common.invalid({"at": "время ISO 8601"}) from None
    items = api.read(request, lambda c: repeat.suggestions(c, moment, max(1, min(limit, 20))))
    return api.respond(S.RepeatOut, {"at": timeutil.to_ts(moment), "items": items})


@router.get("/reminders/today", dependencies=[policy("read")])
def reminders_today(request: Request, all_kinds: bool = Query(False, alias="all")):
    """Что напомнить сегодня и завтра в выбранном бюджете (волна 6). По умолчанию — только включённые у человека
    виды (GET /me/reminders); all=true — все."""
    from budget.access import user_settings

    kinds = schedule.KINDS
    if not all_kinds:
        with request.app.state.access.core.read() as conn:
            kinds = user_settings.kinds(user_settings.reminders(conn, request.state.user.id))
    return api.respond(S.ScheduleOut, api.read(request, lambda c: schedule.events(c, kinds=kinds)))
