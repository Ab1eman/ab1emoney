"""Оформление книги и мелкие помощники openpyxl — тот же вид, что у части A (findings/A.md, раздел 3)."""
from __future__ import annotations

import re

from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.formatting.rule import Rule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.styles.differential import DifferentialStyle
from openpyxl.styles.numbers import NumberFormat
from openpyxl.utils import get_column_letter as col_letter
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.worksheet.table import Table, TableColumn, TableFormula, TableStyleInfo

SOM = '#,##0 "сом";-#,##0 "сом";"–"'
SOM_SIGNED = '[Color10]+#,##0 "сом";-#,##0 "сом";"–"'
SOM_SIGNED2 = '[Color10]+#,##0.00 "сом";-#,##0.00 "сом";"–"'
SOM_PM = '+#,##0 "сом";-#,##0 "сом";"–"'
SOM_DAY = '#,##0 "сом в день"'
USD = '#,##0.00 "$";-#,##0.00 "$";""'
RATE = "0.00##"
DATE = "dd.mm.yyyy"
MONTH = "[$-419]mmmm yyyy"
PCT = "0%"
DAYS = '0 "дн."'
UP_GOOD = '[Color10]▲ #,##0 "сом";[Red]▼ #,##0 "сом";"= как в прошлом"'
UP_BAD = '[Red]▲ #,##0 "сом";[Color10]▼ #,##0 "сом";"= как в прошлом"'

NAVY, BLUE, LIGHT, ZEBRA, INPUT, MUTED, GREEN = "1F3864", "4472C4", "DCE6F1", "F5F8FC", "FFF4CC", "808080", "2E7D32"
TABS = {"Сводка": NAVY, "На руках": GREEN, "Итоги по категориям": "2F75B5", "Операции": "7F7F7F",
        "Доходы": "70AD47", "Долги и возвраты": "ED7D31", "Справочник": "A6A6A6"}
TABLE_STYLE = "TableStyleMedium2"
BASE_FONT = "Aptos Narrow"

_thin = Side(style="thin", color="BFBFBF")
_gold = Side(style="thin", color="D6B656")
INPUT_BORDER = Border(left=_gold, right=_gold, top=_gold, bottom=_gold)
HAIR = Border(bottom=Side(style="hair", color="D9D9D9"))

THIS_ROW = "[#This Row]"


def fill(color: str) -> PatternFill:
    return PatternFill("solid", fgColor=color)


def font(**kwargs) -> Font:
    kwargs.setdefault("name", BASE_FONT)
    return Font(**kwargs)


def clean(value):
    """Убрать символы, недопустимые в XML."""
    return ILLEGAL_CHARACTERS_RE.sub("", value) if isinstance(value, str) else value


def put(ws, ref, value=None, fmt: str | None = None):
    """Записать ДАННЫЕ. Строка, начинающаяся с «=», остаётся текстом: названия из выписок — не формулы."""
    cell = ws[ref] if isinstance(ref, str) else ws.cell(*ref)
    value = clean(value)
    cell.value = value
    if isinstance(value, str):
        cell.data_type = "s"
    if fmt:
        cell.number_format = fmt
    return cell


def formula(ws, ref, text: str, fmt: str | None = None):
    cell = ws[ref] if isinstance(ref, str) else ws.cell(*ref)
    cell.value = text if text.startswith("=") else "=" + text
    if fmt:
        cell.number_format = fmt
    return cell


def quoted(text: str) -> str:
    """Строка для вставки внутрь формулы."""
    return '"' + text.replace('"', '""') + '"'


def head(cell, align: str = "left"):
    cell.font = font(bold=True, color="FFFFFF")
    cell.fill = fill(BLUE)
    cell.alignment = Alignment(vertical="center", horizontal=align, wrap_text=True)


def title(ws, text: str, sub: str | None = None):
    put(ws, "B2", text).font = font(bold=True, size=20, color=NAVY)
    ws.row_dimensions[2].height = 30
    if sub:
        muted(put(ws, "B3", sub))


def section(ws, row: int, text: str, c1: int = 2, c2: int = 9):
    for c in range(c1, c2 + 1):
        ws.cell(row, c).fill = fill(NAVY)
    put(ws, (row, c1), text).font = font(bold=True, color="FFFFFF", size=12)


def caption(ws, ref, text: str):
    put(ws, ref, text).font = font(bold=True, size=12, color=NAVY)


def muted(cell, text: str | None = None):
    if text is not None:
        cell.value = clean(text)
        cell.data_type = "s"
    cell.font = font(italic=True, color=MUTED)
    return cell


def as_input(cell, fmt: str | None = None):
    cell.fill = fill(INPUT)
    cell.border = INPUT_BORDER
    if fmt:
        cell.number_format = fmt
    return cell


def widths(ws, spec: dict):
    for letter, width in spec.items():
        ws.column_dimensions[letter].width = width


def add_table(ws, name: str, headers: list[str], first_row: int, first_col: int, rows: int,
              calculated: dict[str, str] | None = None) -> int:
    """Оформить диапазон таблицей Excel. → номер последней строки (минимум одна строка данных)."""
    last_row = first_row + max(rows, 1)
    ref = f"{col_letter(first_col)}{first_row}:{col_letter(first_col + len(headers) - 1)}{last_row}"
    table = Table(displayName=name, ref=ref)
    table.tableStyleInfo = TableStyleInfo(name=TABLE_STYLE, showRowStripes=True)
    columns = []
    for i, header in enumerate(headers, 1):
        column = TableColumn(id=i, name=header)
        if calculated and header in calculated:  # новая строка в Excel получит формулу сама
            column.calculatedColumnFormula = TableFormula(attr_text=calculated[header].lstrip("="))
        columns.append(column)
    table.tableColumns = columns
    from openpyxl.worksheet.filters import AutoFilter
    table.autoFilter = AutoFilter(ref=ref)
    ws.add_table(table)
    return last_row


def write_table(ws, name: str, first_row: int, first_col: int, headers: list[str], rows: list[list],
                formats: dict[str, str] | None = None, calculated: dict[str, str] | None = None,
                inputs: set[str] | None = None) -> int:
    """Шапка + строки + таблица. В rows значения расчётных колонок игнорируются."""
    formats, calculated, inputs = formats or {}, calculated or {}, inputs or set()
    for j, header in enumerate(headers):
        head(put(ws, (first_row, first_col + j), header))
    for i, row in enumerate(rows, 1):
        for j, header in enumerate(headers):
            ref = (first_row + i, first_col + j)
            if header in calculated:
                cell = formula(ws, ref, calculated[header])
            else:
                cell = put(ws, ref, row[j] if j < len(row) else None)
            if header in formats:
                cell.number_format = formats[header]
            if header in inputs:
                as_input(cell)
    return add_table(ws, name, headers, first_row, first_col, len(rows), calculated)


def cond(ws, rng: str, expr: str, *, bold=False, color: str | None = None, italic=False,
         background: str | None = None, numfmt: str | None = None, stop=False):
    kwargs = {}
    if bold or color or italic:
        kwargs["font"] = font(bold=bold, italic=italic, color=color)
    if background:  # для условного формата Excel берёт bgColor
        kwargs["fill"] = PatternFill(start_color=background, end_color=background, fill_type="solid")
    style = DifferentialStyle(**kwargs)
    if numfmt:
        style.numFmt = NumberFormat(numFmtId=200 + len(ws.conditional_formatting) % 50, formatCode=numfmt)
    ws.conditional_formatting.add(rng, Rule(type="expression", dxf=style, formula=[expr], stopIfTrue=stop))


def dropdown(ws, rng: str, source: str):
    """source — '"да,нет"' или ссылка / имя без «=»."""
    rule = DataValidation(type="list", formula1=source, allow_blank=True)
    ws.add_data_validation(rule)
    rule.add(rng)


def print_setup(ws):
    ws.page_setup.orientation = "landscape"
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0


_LONG_NUMBER = re.compile(r"\+?\d(?:[\d*•]{5,})\d")


def mask_numbers(text: str | None) -> str | None:
    """Номера карт, телефонов и счетов (7+ знаков подряд) → «…1234». Суммы и «*0000» не трогаются."""
    if not text:
        return text
    return _LONG_NUMBER.sub(lambda m: "…" + m.group(0)[-4:], text)
