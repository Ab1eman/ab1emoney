"""Время Бишкека (UTC+6, без переходов).

Любое входящее время переводится в +06:00. Часы подменяемы для тестов: set_clock().
"""
from __future__ import annotations

import calendar
from datetime import date, datetime, timedelta, timezone
from typing import Callable

TZ = timezone(timedelta(hours=6), "Asia/Bishkek")

_clock: Callable[[], datetime] | None = None


def set_clock(fn: Callable[[], datetime] | None) -> None:
    """Подменить «сейчас» (тесты). None — настоящее время."""
    global _clock
    _clock = fn


def now() -> datetime:
    dt = _clock() if _clock else datetime.now(TZ)
    return dt.astimezone(TZ).replace(microsecond=0)


def today() -> date:
    return now().date()


def to_ts(dt: datetime) -> str:
    """datetime → 'YYYY-MM-DDTHH:MM:SS+06:00'. Наивное время считается бишкекским."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=TZ)
    return dt.astimezone(TZ).strftime("%Y-%m-%dT%H:%M:%S+06:00")


def now_ts() -> str:
    return to_ts(now())


def normalize_ts(value: str) -> str:
    """ISO-строка с любым поясом → строка в +06:00. ValueError — не дата."""
    return to_ts(datetime.fromisoformat(value.replace("Z", "+00:00")))


def parse_date(value: str) -> date:
    return date.fromisoformat(value)


def month_of(d: date) -> str:
    return f"{d.year:04d}-{d.month:02d}"


def current_month() -> str:
    return month_of(today())


def parse_month(m: str) -> tuple[int, int]:
    """'YYYY-MM' → (год, месяц). ValueError — неверный месяц."""
    if len(m) != 7 or m[4] != "-":
        raise ValueError(m)
    y, mm = int(m[:4]), int(m[5:])
    if not 1 <= mm <= 12 or y < 1970:
        raise ValueError(m)
    return y, mm


def add_months(m: str, n: int) -> str:
    y, mm = parse_month(m)
    total = y * 12 + (mm - 1) + n
    return f"{total // 12:04d}-{total % 12 + 1:02d}"


def days_in(m: str) -> int:
    return calendar.monthrange(*parse_month(m))[1]


def month_bounds(m: str) -> tuple[date, date]:
    y, mm = parse_month(m)
    return date(y, mm, 1), date(y, mm, days_in(m))


def clamp_day(m: str, day: int) -> date:
    """День месяца с учётом длины месяца: 31 в феврале → 28/29."""
    y, mm = parse_month(m)
    return date(y, mm, min(day, days_in(m)))


def months_before(m: str, n: int) -> list[str]:
    """n месяцев перед m (m не входит), по возрастанию."""
    return [add_months(m, -i) for i in range(n, 0, -1)]


def days_left(month: str, ref: date) -> int:
    """Дней до конца месяца, включая сегодня (§6.4). Будущий месяц — весь, прошлый — 0."""
    cur = month_of(ref)
    if month == cur:
        return days_in(month) - ref.day + 1
    return days_in(month) if month > cur else 0


def ru_date(d: date | str) -> str:
    """'2026-11-28' → '28.11'."""
    if isinstance(d, str):
        d = date.fromisoformat(d[:10])
    return f"{d.day:02d}.{d.month:02d}"


MONTHS_GEN = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября",
              "октября", "ноября", "декабря"]
MONTHS_PREP = ["январе", "феврале", "марте", "апреле", "мае", "июне", "июле", "августе", "сентябре",
               "октябре", "ноябре", "декабре"]
MONTHS_ACC = ["январь", "февраль", "март", "апрель", "май", "июнь", "июль", "август", "сентябрь",
              "октябрь", "ноябрь", "декабрь"]
