"""Отчёт за месяц — Excel одного бюджета (волна 6, п. 6; contract.md §4.25). Функция для бота (B4): 1-го числа.

Та же книга, что GET /export/xlsx (build_workbook B5), только за один месяц и по умолчанию без строк из банка и
длинных номеров (файл уходит в Telegram). Только владелец бюджета: viewer и просмотр админом Excel не получают (п. 28а).
"""
from __future__ import annotations

from datetime import date
from pathlib import Path

from budget import scope, timeutil


def previous_month(today: date | None = None) -> str:
    return timeutil.add_months(timeutil.month_of(today or timeutil.today()), -1)


def month_report(ctx, month: str | None = None, *, bank_details: bool = False) -> Path:
    """→ путь к .xlsx в папке бюджета (exports/). Удалить после отправки — забота вызывающего."""
    from budget.export.xlsx import build_workbook

    if ctx.role not in ("owner", "system"):
        raise PermissionError("Excel — только владельцу бюджета")
    month = month or previous_month()
    timeutil.parse_month(month)
    suffix = "" if bank_details else "-no-details"
    target = ctx.folder / "exports" / f"report-{month}{suffix}.xlsx"
    target.parent.mkdir(parents=True, exist_ok=True)
    with scope.use(ctx), ctx.db.read() as conn:
        return build_workbook(conn, month, month, target, today=timeutil.today(), bank_details=bank_details)
