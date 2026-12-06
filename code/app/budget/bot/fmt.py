"""Деньги и даты в ответах бота — как в интерфейсе (web/js/format.js): «12 345 сом», «28.11»."""
from __future__ import annotations

from budget import money, timeutil

MINUS = "−"


def som(minor: int, *, sign: bool = False) -> str:
    """Точная сумма в сомах: копейки только если они есть."""
    plus = "+" if sign and minor > 0 else ""
    return f"{plus}{money.format_som(minor)} сом"


def som_round(minor: int) -> str:
    """Итоги — целыми сомами; половина округляется от нуля вверх, как в интерфейсе."""
    whole = (abs(minor) + 50) // 100 * 100
    return som(-whole if minor < 0 and whole else whole)


def amount(minor: int, currency: str = "KGS", *, sign: bool = False) -> str:
    if currency == "KGS":
        return som(minor, sign=sign)
    pre = MINUS if minor < 0 else ("+" if sign and minor > 0 else "")
    return f"{pre}${money.format_som(abs(minor))}"


MAX_MESSAGE = 4000


def _cut(line: str, limit: int) -> list[str]:
    """Строка длиннее limit — режем по пробелам (слово целиком), совсем без пробелов — по длине (T5-17)."""
    parts = []
    while len(line) > limit:
        at = line.rfind(" ", 1, limit + 1)
        if at <= 0:
            parts.append(line[:limit])
            line = line[limit:]
        else:
            parts.append(line[:at])
            line = line[at + 1:]
    return parts + [line]


def split_text(text: str, limit: int = MAX_MESSAGE) -> list[str]:
    """Telegram не принимает сообщение длиннее ~4096 знаков: режем по строкам, длинную строку — по словам."""
    parts, current = [], ""
    for raw in text.split("\n"):
        for line in _cut(raw, limit):
            if current and len(current) + len(line) + 1 > limit:
                parts.append(current)
                current = ""
            current = f"{current}\n{line}" if current else line
    return parts + [current] if current else parts


def day(value: str) -> str:
    return timeutil.ru_date(value)


def month_title(month: str) -> str:
    year, number = timeutil.parse_month(month)
    return f"{timeutil.MONTHS_ACC[number - 1].capitalize()} {year}"


def month_name(month: str) -> str:
    """«ноябрь 2026» — внутри фразы («Отчёт за ноябрь 2026»), без заглавной."""
    year, number = timeutil.parse_month(month)
    return f"{timeutil.MONTHS_ACC[number - 1]} {year}"
