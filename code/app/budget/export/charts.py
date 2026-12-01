"""Данные для графиков «Сводки» (колонки O:AI, формулами) и сами графики openpyxl."""
from __future__ import annotations

from openpyxl.chart import BarChart, LineChart, Reference
from openpyxl.chart.label import DataLabelList
from openpyxl.chart.text import RichText, Text
from openpyxl.chart.title import Title
from openpyxl.chart.axis import ChartLines
from openpyxl.chart.data_source import StrRef
from openpyxl.chart.shapes import GraphicalProperties
from openpyxl.drawing.spreadsheet_drawing import AnchorMarker, TwoCellAnchor
from openpyxl.drawing.text import CharacterProperties, Paragraph, ParagraphProperties
from openpyxl.utils.cell import coordinate_from_string, column_index_from_string

from budget.export.data import Export, month_date
from budget.export.style import MONTH, MUTED, SOM, col_letter, font, formula, muted, put, quoted

_SHORT = ["янв", "фев", "мар", "апр", "май", "июн", "июл", "авг", "сен", "окт", "ноя", "дек"]
MAX_MONTHS = 12
SERIES_COLORS = ["4472C4", "ED7D31", "A5A5A5", "70AD47", "7030A0"]
DEBTS_REF = "'Долги и возвраты'"


def _label_formula(date_ref: str) -> str:
    months = ",".join(quoted(m) for m in _SHORT)
    return f'CHOOSE(MONTH({date_ref}),{months})&" "&RIGHT(YEAR({date_ref}),2)'


def _title(ref: str) -> Title:
    """Заголовок графика, связанный с ячейкой: меняется вместе с выбранным месяцем."""
    properties = CharacterProperties(sz=1200, b=True)
    return Title(tx=Text(strRef=StrRef(ref)), overlay=False,
                 txPr=RichText(p=[Paragraph(pPr=ParagraphProperties(defRPr=properties), endParaRPr=properties)]))


def _place(ws, chart, area: str) -> None:
    """Растянуть график на диапазон вида «B13:F32»."""
    corners = []
    for ref in area.split(":"):
        letter, row = coordinate_from_string(ref)
        corners.append((column_index_from_string(letter), row))
    (c1, r1), (c2, r2) = corners
    anchor = TwoCellAnchor()
    anchor._from = AnchorMarker(col=c1 - 1, row=r1 - 1)
    anchor.to = AnchorMarker(col=c2, row=r2)
    chart.anchor = anchor
    ws.add_chart(chart)


def _axes(chart) -> None:
    chart.x_axis.delete = False  # иначе новые версии Excel прячут оси
    chart.y_axis.delete = False
    chart.y_axis.number_format = "#,##0"
    chart.x_axis.tickLblPos = "low"  # подписи месяцев внизу, даже если есть отрицательные значения
    grid = GraphicalProperties()
    grid.line.solidFill = "D9D9D9"
    chart.y_axis.majorGridlines = ChartLines(spPr=grid)


def _paint(series, color: str) -> None:
    series.graphicalProperties.solidFill = color
    series.graphicalProperties.line.solidFill = color


def _horizontal(ws, title_ref: str, label_col: int, value_col: int, count: int, color: str) -> BarChart:
    chart = BarChart()
    chart.type = "bar"
    chart.title = _title(title_ref)
    chart.add_data(Reference(ws, min_col=value_col, min_row=5, max_row=5 + count), titles_from_data=True)
    chart.set_categories(Reference(ws, min_col=label_col, min_row=6, max_row=5 + count))
    _paint(chart.series[0], color)
    chart.legend = None
    chart.gapWidth = 50
    chart.dataLabels = DataLabelList()
    chart.dataLabels.showVal = True
    for flag in ("showSerName", "showCatName", "showLegendKey", "showPercent"):
        setattr(chart.dataLabels, flag, False)
    chart.dataLabels.numFmt = "#,##0"
    _axes(chart)
    chart.x_axis.scaling.orientation = "maxMin"  # крупные сверху
    chart.y_axis.delete = True                   # значения подписаны на столбцах
    chart.y_axis.majorGridlines = None
    return chart


def build(ws, data: Export, groups: list[str], months: list[str], chosen: str, debts: dict) -> None:
    muted(put(ws, "O1", "Данные для графиков (считаются сами, не трогать)"))

    # 1. расходы по группам за выбранный месяц: порядок — по убыванию в месяце, выбранном при выгрузке
    def total(group: str, month: str | None = None) -> int:
        return -sum(o["amount_kgs"] for o in data.operations
                    if o["type"] == "expense" and o["group_name"] == group and (month is None or o["month"] == month))

    used = sorted((g for g in groups if total(g)), key=lambda g: (-total(g, chosen), -total(g)))
    shown = [g for g in used if total(g, chosen) > 0] or used[:1] or ["нет расходов"]
    hidden_groups = [g for g in used if g not in shown]
    group_rows = shown + hidden_groups
    months_full = ",".join(quoted(m) for m in ["Январь", "Февраль", "Март", "Апрель", "Май", "Июнь", "Июль",
                                               "Август", "Сентябрь", "Октябрь", "Ноябрь", "Декабрь"])
    formula(ws, "O3", f'"Расходы по группам — "&CHOOSE(MONTH($C$3),{months_full})&" "&YEAR($C$3)&" (всего "'
                      f'&FIXED(-SUMIFS(Операции[Сумма],Операции[Тип],"Расход",Операции[Месяц],$C$3),0)&" сом)"')
    put(ws, "O5", "Группа")
    put(ws, "P5", "Сумма")
    for i, group in enumerate(group_rows or ["нет расходов"]):
        row = 6 + i
        put(ws, f"O{row}", group)
        formula(ws, f"P{row}", f'-SUMIFS(Операции[Сумма],Операции[Тип],"Расход",Операции[Группа],O{row},'
                               f'Операции[Месяц],$C$3)', SOM)

    # 2. доход и расходы по месяцам
    series_months = months[-MAX_MONTHS:]
    count = len(series_months)
    put(ws, "R3", "Доход и реальные расходы по месяцам")
    for ref, text in (("R5", "Месяц"), ("S5", "Доход"), ("T5", "Реальные расходы"), ("U5", "дата")):
        put(ws, ref, text)
    for i, month in enumerate(series_months):
        row = 6 + i
        put(ws, f"U{row}", month_date(month), MONTH)
        formula(ws, f"R{row}", _label_formula(f"U{row}"))
        formula(ws, f"S{row}", f'SUMIFS(Операции[Сумма],Операции[Тип],"Доход",Операции[Месяц],U{row})', SOM)
        formula(ws, f"T{row}", f'-SUMIFS(Операции[Сумма],Операции[Тип],"Расход",Операции[Месяц],U{row})', SOM)

    # 3. топ-5 групп за весь период по месяцам
    top = sorted(used, key=lambda g: -total(g))[:5]
    put(ws, "W3", "Топ-5 групп расходов по месяцам")
    put(ws, "W5", "Месяц")
    for k, group in enumerate(top):
        put(ws, (5, 24 + k), group)
    for i in range(count):
        row = 6 + i
        formula(ws, f"W{row}", f"R{row}")
        for k in range(len(top)):
            letter = col_letter(24 + k)
            formula(ws, f"{letter}{row}", f'-SUMIFS(Операции[Сумма],Операции[Тип],"Расход",Операции[Группа],'
                                          f'{letter}$5,Операции[Месяц],$U{row})', SOM)

    # 4. кто сколько должен
    formula(ws, "AD3", f'"Кто сколько должен — всего "&FIXED({DEBTS_REF}!$L$1,0)&" сом"')
    put(ws, "AD5", "Кто")
    put(ws, "AE5", "Долг")
    debtors = max(debts["count"], 1)
    for i in range(debtors):
        formula(ws, f"AD{6 + i}", f"{DEBTS_REF}!J{2 + i}")
        formula(ws, f"AE{6 + i}", f"{DEBTS_REF}!K{2 + i}", SOM)

    for letter, width in {"O": 22, "P": 12, "Q": 2, "R": 11, "S": 12, "T": 14, "U": 15, "V": 2, "W": 11, "X": 13,
                          "Y": 13, "Z": 13, "AA": 13, "AB": 13, "AC": 2, "AD": 24, "AE": 13}.items():
        ws.column_dimensions[letter].width = width
    for row in ws.iter_rows(min_row=1, max_row=max(40, 6 + debtors), min_col=15, max_col=31):
        for cell in row:
            cell.font = font(color=MUTED, size=9)

    _place(ws, _horizontal(ws, "'Сводка'!$O$3", 15, 16, len(shown), "4472C4"), "B13:F32")

    columns = BarChart()
    columns.type = "col"
    columns.title = _title("'Сводка'!$R$3")
    columns.add_data(Reference(ws, min_col=19, max_col=20, min_row=5, max_row=5 + count), titles_from_data=True)
    columns.set_categories(Reference(ws, min_col=18, min_row=6, max_row=5 + count))
    for series, color in zip(columns.series, ("2E7D32", "E06666")):
        _paint(series, color)
    columns.gapWidth = 60
    columns.legend.position = "t"
    columns.legend.overlay = False
    _axes(columns)
    _place(ws, columns, "H13:L32")

    if top:
        lines = LineChart()
        lines.title = _title("'Сводка'!$W$3")
        lines.add_data(Reference(ws, min_col=24, max_col=23 + len(top), min_row=5, max_row=5 + count),
                       titles_from_data=True)
        lines.set_categories(Reference(ws, min_col=23, min_row=6, max_row=5 + count))
        for series, color in zip(lines.series, SERIES_COLORS):
            series.graphicalProperties.line.solidFill = color
            series.graphicalProperties.line.width = 28575
            series.marker.symbol = "circle"
            series.marker.size = 6
            dot = GraphicalProperties(solidFill=color)
            dot.line.solidFill = color
            series.marker.graphicalProperties = dot
            series.smooth = False
        lines.legend.position = "t"
        lines.legend.overlay = False
        _axes(lines)
        _place(ws, lines, "B34:F53")

    _place(ws, _horizontal(ws, "'Сводка'!$AD$3", 30, 31, debtors, "ED7D31"), "H34:L53")
