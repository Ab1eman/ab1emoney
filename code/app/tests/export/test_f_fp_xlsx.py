"""Поток T, волна 2, часть FP: Excel — управляющие символы в комментариях (T3-9), «Отложил» / «Можно тратить» как в
приложении (T4-3), текст отчёта (T5-10)."""
from __future__ import annotations

import re

from openpyxl import load_workbook

from budget import timeutil
from budget.export.data import som
from budget.export.xlsx import build_workbook, month_text
from budget.services import forecast as forecast_service

ILLEGAL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def build(db, tmp_path):
    with db.read() as conn:
        path = build_workbook(conn, None, None, tmp_path / "out" / "book.xlsx", today=timeutil.today())
    return path


def test_control_characters_in_debt_comments_do_not_break_the_book(db, tmp_path):
    with db.write() as conn:
        conn.execute("UPDATE debt_events SET comment='вернул\x01 часть\x0b и\x1f всё'")
    path = build(db, tmp_path)                               # раньше: IllegalCharacterError или битый файл
    wb = load_workbook(path)
    comments = [c.comment.text for ws in wb.worksheets for row in ws.iter_rows() for c in row if c.comment]
    assert comments and not any(ILLEGAL.search(text) for text in comments)
    assert any("вернул часть и всё" in " ".join(text.split()) for text in comments)
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for cell in row:
                if isinstance(cell.value, str):
                    assert not ILLEGAL.search(cell.value), (ws.title, cell.coordinate)


def test_on_hand_sheet_takes_saved_and_goals_from_the_forecast(db, tmp_path):
    with db.read() as conn:
        f = forecast_service.forecast(conn, "2026-12")
    ws = load_workbook(build(db, tmp_path))["На руках"]
    assert str(som(f["saved"])) in ws["C18"].value                       # по умолчанию — как в приложении
    assert ws["F19"].value == som(f["goals"])                            # цели месяца — отдельной ячейкой
    assert "цели" in ws["B19"].value and ws["C19"].value == "=C14-C18-N(F19)"
    assert ws["C21"].value == "=C17-C18-N(F19)"


def test_month_text_is_for_humans():
    assert month_text("2026-12") == "Декабрь 2026"
    assert month_text("2026-12", inline=True) == "декабрь 2026"      # внутри фразы — со строчной
