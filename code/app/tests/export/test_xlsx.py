"""Выгрузка в Excel. Настоящим Excel книгу проверяет verify_excel.ps1; здесь — то, что видно без него."""
from __future__ import annotations

import re
from datetime import datetime

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from budget import timeutil
from budget.api.app import create_app
from budget.config import Config
from budget.export.style import mask_numbers
from budget.export.xlsx import build_workbook

CARD = "4169580000007128"  # выдуманные, те же, что в conftest.py
PHONE = "+996700123456"

SHEETS = ["Сводка", "На руках", "Итоги по категориям", "Операции", "Доходы", "Долги и возвраты", "Справочник"]


def export(db, tmp_path, month_from=None, month_to=None, **kwargs):
    with db.read() as conn:
        path = build_workbook(conn, month_from, month_to, tmp_path / "out" / "book.xlsx",
                              today=timeutil.today(), **kwargs)
    return load_workbook(path)


def table_rows(wb, sheet: str, name: str) -> list[dict]:
    ws = wb[sheet]
    rows = [[c.value for c in row] for row in ws[ws.tables[name].ref]]
    return [dict(zip(rows[0], r)) for r in rows[1:]]


def all_cells(wb):
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for cell in row:
                if cell.value is not None:
                    yield ws.title, cell


def test_sheets_tables_and_columns_like_book_a(db, tmp_path):
    wb = export(db, tmp_path)
    assert wb.sheetnames == SHEETS
    columns = {t.name: [c.name for c in t.tableColumns] for ws in wb.worksheets for t in ws.tables.values()}
    assert columns["Операции"][:12] == ["Дата", "Месяц", "Счёт", "Контрагент", "Сумма", "Тип", "Группа", "Категория",
                                        "Человек", "Комментарий", "Уточнить", "Детали из банка"]
    assert columns["Операции"][12:] == ["id", "client_id"]
    assert columns["Доходы"] == ["Дата", "Месяц", "Источник", "В $", "Курс", "Сом", "В сомах", "Как пришло",
                                 "Статус", "Запись", "Комментарий"]
    assert columns["Заем"] == ["ФИО", "Дата Займа", "Сумма Займа"]
    assert columns["Возврат"] == ["ФИО", "Дата возврата", "Сумма возврата", "Остаток"]
    for name in ("Остатки", "Поступления", "Возвраты_план", "Обязательные", "Покупки", "Категории", "Типы"):
        assert name in columns
    assert wb["Сводка"]["O1"].value.startswith("Данные для графиков")
    assert wb["Операции"].column_dimensions["L"].hidden


def test_every_structured_reference_exists(db, tmp_path):
    """Опечатка в имени таблицы или колонки в Excel стала бы «книга повреждена»."""
    wb = export(db, tmp_path)
    columns = {t.name: {c.name for c in t.tableColumns} for ws in wb.worksheets for t in ws.tables.values()}
    pattern = re.compile(r"([А-Яа-яЁё_]+)\[(?:\[#This Row\],\[((?:[^\]])+)\]\]|([^\[\]]+)\])")
    found = 0
    for _, cell in all_cells(wb):
        if cell.data_type == "f" and isinstance(cell.value, str):
            for table, this_row, whole in pattern.findall(cell.value):
                assert table in columns, cell.value
                assert (this_row or whole) in columns[table], cell.value
                found += 1
    assert found > 50


def test_operations_and_period(db, tmp_path):
    rows = table_rows(export(db, tmp_path), "Операции", "Операции")
    assert [r["id"] for r in rows] == [1, 2, 3, 4, 5]
    usd = rows[3]
    assert usd["Сумма"] == 43650 and usd["Счёт"] == "Долларовый счёт" and usd["Комментарий"].startswith("500 $ по курсу 87,3")
    assert rows[0]["Дата"] == datetime(2026, 10, 5, 12, 0) and rows[0]["Тип"] == "Расход"

    november = export(db, tmp_path, "2026-11", "2026-11")
    assert [r["id"] for r in table_rows(november, "Операции", "Операции")] == [3, 4, 5]
    assert november["Итоги по категориям"]["C6"].value == datetime(2026, 11, 1)
    assert november["Итоги по категориям"]["D6"].value == "Итого"
    assert len(table_rows(november, "Долги и возвраты", "Заем")) == 2  # журнал долгов — всегда весь


def test_bank_text_never_becomes_formula(db, tmp_path):
    cell = export(db, tmp_path)["Операции"]["D2"]
    assert cell.value.startswith("=HYPERLINK") and cell.data_type == "s"


def test_without_bank_details_numbers_are_masked(db, tmp_path):
    def text_of(wb):
        return " ".join(str(c.value) for _, c in all_cells(wb))

    assert CARD in text_of(export(db, tmp_path)) and PHONE in text_of(export(db, tmp_path))
    wb = export(db, tmp_path, bank_details=False)
    text = text_of(wb)
    assert CARD not in text and PHONE not in text and "…7128" in text and "долг 10 000" in text
    assert all(r["Детали из банка"] is None for r in table_rows(wb, "Операции", "Операции"))


@pytest.mark.parametrize("raw,masked", [("416958****7128", "…7128"), ("на 2200700012345678", "на …5678"),
                                        ("Банк А, кредитка *0000", "Банк А, кредитка *0000"),
                                        ("займ 200 000 от 23.03.2026", "займ 200 000 от 23.03.2026"),
                                        (None, None)])
def test_mask_numbers(raw, masked):
    assert mask_numbers(raw) == masked


def test_debts_like_owner_sheet_with_forgiven_mark(db, tmp_path):
    wb = export(db, tmp_path)
    ws = wb["Долги и возвраты"]
    back = table_rows(wb, "Долги и возвраты", "Возврат")
    assert [r["Сумма возврата"] for r in back] == [1000, 1500]  # прощённое стоит в «Возврат»
    assert ws["E3"].comment.text.startswith("Простил") and ws["E2"].comment is None
    assert [r["Сколько"] for r in table_rows(wb, "Долги и возвраты", "Простил")] == [1500]
    assert [r["Что"] for r in table_rows(wb, "Долги и возвраты", "МоиДолги")] == ["взял"]
    assert [ws["J2"].value, ws["J3"].value] == ["Тестов Тест", "Пример"]  # крупный долг сверху
    assert ws["K2"].value.startswith("=SUMIFS(Заем[Сумма Займа]") and ws["L1"].value == "=SUM(K2:K3)"
    assert ws["H3"].value.endswith("-SUMIFS($G$2:G3,$E$2:E3,E3))")


def test_forecast_uses_plan_incomes_without_writing(db, tmp_path):
    wb = export(db, tmp_path)
    incomes = table_rows(wb, "На руках", "Поступления")
    assert [(r["Источник"], r["Сом"], r["Статус"]) for r in incomes] == [("Работа — зарплата", 80000, "ждём")]
    with db.read() as conn:
        assert conn.execute("SELECT COUNT(*) FROM expected_incomes").fetchone()[0] == 0
    due = {r["Расход"]: r for r in table_rows(wb, "На руках", "Обязательные")}
    assert due["Домен"]["Месяц годового платежа"] == 10  # не декабрь: видно, но формула даст 0
    assert due["Кредитка *2222 — погасить целиком"]["Сом"] == 1200
    plan = table_rows(wb, "На руках", "Возвраты_план")
    assert [(r["Человек"], r["Учитывать"]) for r in plan] == [("Тестов Тест", "да"), ("Пример", "нет")]
    assert wb["На руках"]["C14"].value == "=C9+C10+C11-C12-C13"
    assert wb["Сводка"]["C3"].value == datetime(2026, 11, 1)  # последний полный месяц


def test_empty_database(empty_db, tmp_path):
    wb = export(empty_db, tmp_path)
    assert wb.sheetnames == SHEETS and wb["Долги и возвраты"]["J2"].value == "Долгов нет"


def test_no_temp_files_left(db, tmp_path):
    export(db, tmp_path)
    export(db, tmp_path)
    assert [p.name for p in (tmp_path / "out").iterdir()] == ["book.xlsx"]


def test_endpoint(db, tmp_path):
    config = Config(data_dir=tmp_path, extra_hosts=("testserver",), nbkr_auto=False, autobackup=False)
    with TestClient(create_app(config, db=db)) as client:
        response = client.get("/api/v1/export/xlsx", params={"from": "2026-10", "to": "2026-11"})
        assert response.status_code == 200, response.text
        assert response.content[:2] == b"PK"
        assert client.get("/api/v1/export/xlsx", params={"from": "2026-12", "to": "2026-01"}).status_code == 422
    assert load_workbook(tmp_path / "exports" / "budget-2026-12-01.xlsx").sheetnames == SHEETS
