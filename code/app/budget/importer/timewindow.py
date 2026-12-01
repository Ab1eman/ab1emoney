"""Условие правила по дню недели и времени (Бишкек, по времени операции).

Записывается прямо в начале шаблона комментарием регулярного выражения:
    (?#when days=12345 time=09:00-19:00)^Азия      — пн–пт, с 09:00 включительно до 19:00 не включая
    (?#when not days=12345 time=09:00-19:00)^Азия  — всё остальное время
Для re это пустой комментарий, поэтому схема базы и API не меняются. Условие проверяет
только rule_matches — правила надо проверять им, а не голым re.search.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import date

PREFIX = "(?#when"
_MARKER = re.compile(r"^\(\?#when( not)? days=([1-7]+) time=(\d\d:\d\d)-(\d\d:\d\d)\)")


@dataclass(frozen=True)
class TimeWindow:
    days: str            # дни ISO: 1 — понедельник … 7 — воскресенье
    start: str           # 'HH:MM' включительно
    end: str             # 'HH:MM' не включая
    negate: bool = False

    def marker(self) -> str:
        word = " not" if self.negate else ""
        return f"{PREFIX}{word} days={self.days} time={self.start}-{self.end})"

    def allows(self, ts: str) -> bool:
        """ts — ISO с +06:00: день и время берутся из строки как есть."""
        inside = str(date.fromisoformat(ts[:10]).isoweekday()) in self.days and self.start <= ts[11:16] < self.end
        return inside != self.negate

    def base(self) -> TimeWindow:
        return replace(self, negate=False)

    def opposite(self) -> TimeWindow:
        return replace(self, negate=not self.negate)


def window_of(pattern: str) -> TimeWindow | None:
    """Условие из шаблона или None. Испорченная пометка → ValueError: такое правило не должно
    молча превратиться в правило без условия."""
    if not pattern.startswith(PREFIX):
        return None
    m = _MARKER.match(pattern)
    if not m:
        raise ValueError(f"не разобрано условие по времени: {pattern[:60]}")
    return TimeWindow(m.group(2), m.group(3), m.group(4), bool(m.group(1)))


WORK_HOURS = TimeWindow("12345", "09:00", "19:00")
