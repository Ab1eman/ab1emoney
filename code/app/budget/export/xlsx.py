"""Выгрузка в Excel (contract.md §9) — книга того же вида, что у части A (findings/A.md, раздел 3).

build_workbook(conn, month_from, month_to, out_path, *, today, bank_details=True) → Path.

Строит openpyxl, Excel не нужен. Суммы — обычные формулы (SUMIFS по таблицам), книга пересчитывается
после правок. Динамические массивы openpyxl надёжно записать не умеет, поэтому набор строк и столбцов
(месяцы, источники, должники) фиксируется в момент выгрузки.
"""
from __future__ import annotations

import os
import sqlite3
import tempfile
from datetime import date
from pathlib import Path

from openpyxl import Workbook
from openpyxl.comments import Comment
from openpyxl.styles import Alignment, Border, Side
from openpyxl.workbook.defined_name import DefinedName

from budget import timeutil
from budget.export import charts
from budget.export.data import TYPE_HELP, TYPE_NAMES, Export, as_date, collect, month_date, som
from budget.export.style import (
    BASE_FONT, BLUE, DATE, DAYS, GREEN, HAIR, LIGHT, MONTH, NAVY, PCT, RATE, SOM, SOM_DAY, SOM_PM, SOM_SIGNED,
    SOM_SIGNED2, TABS, UP_BAD, UP_GOOD, USD, ZEBRA, as_input, caption, col_letter, cond, dropdown, fill, font,
    clean, formula, head, muted, print_setup, put, quoted, section, title, widths, write_table,
)

SHEETS = ["Сводка", "На руках", "Итоги по категориям", "Операции", "Доходы", "Долги и возвраты", "Справочник"]
DEBTS_REF = "'Долги и возвраты'"
MONTH_NAMES = ["Январь", "Февраль", "Март", "Апрель", "Май", "Июнь", "Июль", "Август", "Сентябрь", "Октябрь",
               "Ноябрь", "Декабрь"]
OUTSIDE_TREE = "Вне дерева категорий (должно быть 0)"


def partner_group(data: Export) -> str:
    """Название группы «близкого человека» (код partner) — из базы, не из кода."""
    return next((c["group_name"] for c in data.categories if c.get("group_code") == "partner"),
                "Группа «близкий человек»")


def month_text(month: str, *, inline: bool = False) -> str:
    """«Ноябрь 2026»; inline — внутри фразы: «ноябрь 2026»."""
    year, number = timeutil.parse_month(month)
    name = MONTH_NAMES[number - 1]
    return f"{name.lower() if inline else name} {year}"


def build_workbook(conn: sqlite3.Connection, month_from: str | None, month_to: str | None, out_path: Path, *,
                   today: date, bank_details: bool = True) -> Path:
    """month_from / month_to — 'YYYY-MM'; None — без границы (вся история).

    Период действует на «Операции», «Доходы», «Итоги» и «Сводку». Журнал долгов и «На руках» — всегда
    целиком и на текущий месяц. bank_details=False убирает сырые строки выписок и длинные номера.
    """
    data = collect(conn, month_from, month_to, today=today, bank_details=bank_details)
    wb = Workbook()
    wb.remove(wb.active)
    wb._fonts[0] = font(size=11)  # шрифт книги по умолчанию, как у A
    sheets = {name: wb.create_sheet(name) for name in SHEETS}
    for name, ws in sheets.items():
        ws.sheet_properties.tabColor = TABS[name]

    reference = _reference_sheet(wb, sheets["Справочник"], data)
    _operations_sheet(sheets["Операции"], data)
    _income_sheet(sheets["Доходы"], data)
    debts = _debts_sheet(sheets["Долги и возвраты"], data)
    _on_hand_sheet(sheets["На руках"], data, reference, debts)
    _totals_sheet(sheets["Итоги по категориям"], data, reference)
    _summary_sheet(sheets["Сводка"], data, reference, debts)

    _define(wb, "ТипыСписок", "Типы[Тип]")
    _define(wb, "КатСписок", "Категории[Категория]")
    for ws in wb.worksheets:
        print_setup(ws)
    wb.calculation.fullCalcOnLoad = True
    return _save(wb, Path(out_path))


def _save(wb: Workbook, target: Path) -> Path:
    """Сначала во временный файл рядом: прерванная выгрузка не оставит половину книги."""
    target.parent.mkdir(parents=True, exist_ok=True)
    handle, temp = tempfile.mkstemp(prefix=".export-", suffix=".xlsx", dir=target.parent)
    os.close(handle)
    try:
        wb.save(temp)
        os.replace(temp, target)
    finally:
        if os.path.exists(temp):
            os.remove(temp)
    return target


def _define(wb: Workbook, name: str, refers: str) -> None:
    wb.defined_names[name] = DefinedName(name, attr_text=refers)


# =====================================================================================================
# Справочник
# =====================================================================================================
def _reference_sheet(wb, ws, data: Export) -> dict:
    title(ws, "Справочник", "Дерево категорий, типы операций и пояснения. Книга выгружена из приложения "
                            f"{data.today:%d.%m.%Y}.")
    caption(ws, "A4", "Категории расходов")
    rows = [[c["group_name"], c["name"], c["hint"] or "", "да" if c["in_avg"] else "нет"] for c in data.categories]
    cat_end = write_table(ws, "Категории", 5, 1, ["Группа", "Категория", "Что сюда попадает", "В средних тратах"], rows)
    for row in range(6, cat_end + 1):
        ws.cell(row, 4).alignment = Alignment(horizontal="center")

    caption(ws, "F4", "Типы операций")
    types = [[name, TYPE_HELP[code][0], TYPE_HELP[code][1]] for code, name in TYPE_NAMES.items()]
    type_end = write_table(ws, "Типы", 5, 6, ["Тип", "Что значит", "Реальный расход"], types)

    notes = [
        f"Период выгрузки: {month_text(data.month_from)} — {month_text(data.month_to)}. Долги — весь журнал.",
        "Реальные расходы = операции с типом «Расход» (в итогах показаны плюсом).",
        "Займы, возвраты займов, свои переводы, «Мой долг» и погашение кредитки — не расход.",
        f"{partner_group(data)} — отдельная группа: сколько ушло на человека минус его возвраты.",
        "Доход = операции с типом «Доход», включая накопления и наличные: они уже есть в «Операциях».",
        "Суммы считаются формулами: новая строка в «Операциях» попадает в итоги. Новый месяц, категория или "
        "должник сами в строки и столбцы не добавятся — выгрузи книгу из приложения заново.",
        "Главная база — приложение. Правки в этой книге в приложение не возвращаются.",
        "Жёлтые ячейки — ввод для прикидок.",
        "Сырые строки выписок и длинные номера: " + ("есть." if data.bank_details else "убраны из этой выгрузки."),
    ]
    first_note = type_end + 3
    caption(ws, f"F{first_note}", "Как считать")
    for i, text in enumerate(notes, 1):
        put(ws, (first_note + i, 6), f"{i}. {text}")

    caption(ws, "J4", "Листы")
    sheet_docs = [
        ["Сводка", "C3 — месяц", "карточки и графики"],
        ["На руках", "таблицы ввода", "прогноз на конец текущего месяца"],
        ["Итоги по категориям", "3 блока", "по месяцам периода: главное, типы, группы и категории"],
        ["Операции", "таблица Операции", "движения по счетам за период"],
        ["Доходы", "таблица Доходы", "пришедшие доходы и ожидания"],
        ["Долги и возвраты", "Заем, Возврат, J:K", "журнал долгов целиком и кто сколько должен"],
        ["Справочник", "Категории, Типы", "дерево категорий и типы"],
    ]
    write_table(ws, "Листы", 5, 10, ["Лист", "Колонка / блок", "Что показывает"], sheet_docs)

    months = sorted(set(data.months) | {data.month_to}, reverse=True)
    groups = list(dict.fromkeys(c["group_name"] for c in data.categories))
    muted(put(ws, "P3", "Месяцы"))
    muted(put(ws, "Q3", "Группы"))
    for i, month in enumerate(months):
        put(ws, (4 + i, 16), month_date(month), MONTH)
    for i, group in enumerate(groups):
        put(ws, (4 + i, 17), group)
    _define(wb, "Месяцы", f"'Справочник'!$P$4:$P${3 + len(months)}")
    _define(wb, "Группы", f"'Справочник'!$Q$4:$Q${3 + max(len(groups), 1)}")
    ws.column_dimensions["P"].hidden = True
    ws.column_dimensions["Q"].hidden = True
    widths(ws, {"A": 20, "B": 28, "C": 60, "D": 17, "E": 3, "F": 22, "G": 62, "H": 16, "I": 3, "J": 20,
                "K": 22, "L": 56})
    ws.freeze_panes = "A6"
    return {"groups": groups, "categories_range": (6, cat_end)}


# =====================================================================================================
# Операции
# =====================================================================================================
OP_COLUMNS = ["Дата", "Месяц", "Счёт", "Контрагент", "Сумма", "Тип", "Группа", "Категория", "Человек",
              "Комментарий", "Уточнить", "Детали из банка", "id", "client_id"]
OP_MONTH = ('=IF(Операции[[#This Row],[Дата]]="","",'
            'DATE(YEAR(Операции[[#This Row],[Дата]]),MONTH(Операции[[#This Row],[Дата]]),1))')


def _operations_sheet(ws, data: Export) -> None:
    rows = []
    for op in data.operations:
        comment = op["comment"] or ""
        if op["currency"] != "KGS":
            amount = f"{som(op['amount'])} $ по курсу {op['rate_e4'] / 10_000:g}".replace(".", ",")
            comment = f"{amount}; {comment}" if comment else amount
        question = (op["question"] or "проверить") if op["status"] == "review" else None
        rows.append([
            _when(op["ts"]), None, data.accounts[op["account_id"]]["name"], op["merchant"], som(op["amount_kgs"]),
            TYPE_NAMES[op["type"]], op["group_name"], op["category_name"], data.people.get(op["person_id"]),
            comment or None, question,
            (op["bank_description"] or "")[:250] or None, op["id"], op["client_id"],
        ])
    end = write_table(ws, "Операции", 1, 1, OP_COLUMNS, rows, {"Дата": DATE, "Месяц": MONTH, "Сумма": SOM_SIGNED},
                      calculated={"Месяц": OP_MONTH})
    widths(ws, dict(zip("ABCDEFGHIJKLMN", [11.5, 15, 22, 30, 13, 19, 18, 27, 20, 42, 34, 60, 8, 24])))
    ws.column_dimensions["L"].hidden = True
    ws.column_dimensions["M"].hidden = True
    ws.column_dimensions["N"].hidden = True
    ws.freeze_panes = "B2"
    cond(ws, f"A2:K{end + 2000}", "LEN($K2)>0", background="FFF2CC")
    cond(ws, f"E2:E{end + 2000}", "MOD(ABS($E2),1)>0.004", numfmt=SOM_SIGNED2)
    dropdown(ws, f"F2:F{end + 2000}", "ТипыСписок")
    dropdown(ws, f"G2:G{end + 2000}", "Группы")
    dropdown(ws, f"H2:H{end + 2000}", "КатСписок")


def _when(ts: str):
    """'2026-06-02T02:18:02+06:00' → время Бишкека без пояса (Excel поясов не знает)."""
    from datetime import datetime

    return datetime.fromisoformat(ts[:19])


# =====================================================================================================
# Доходы
# =====================================================================================================
INCOME_COLUMNS = ["Дата", "Месяц", "Источник", "В $", "Курс", "Сом", "В сомах", "Как пришло", "Статус", "Запись",
                  "Комментарий"]
INCOME_CALCULATED = {
    "Месяц": '=IF(Доходы[[#This Row],[Дата]]="","",'
             'DATE(YEAR(Доходы[[#This Row],[Дата]]),MONTH(Доходы[[#This Row],[Дата]]),1))',
    "В сомах": '=IF(ISNUMBER(Доходы[[#This Row],[В $]]),Доходы[[#This Row],[В $]]*'
               'IF(ISNUMBER(Доходы[[#This Row],[Курс]]),Доходы[[#This Row],[Курс]],Курс),N(Доходы[[#This Row],[Сом]]))',
}


def _income_sheet(ws, data: Export) -> None:
    rows = []
    for op in data.operations:
        if op["type"] != "income":
            continue
        usd = op["currency"] == "USD"
        comment = "; ".join(x for x in (op["comment"], data.people.get(op["person_id"])) if x)
        rows.append([
            _when(op["ts"]), None, op["category_name"] or "Без категории", som(op["amount"]) if usd else None,
            op["rate_e4"] / 10_000 if usd else None, None if usd else som(op["amount_kgs"]), None,
            data.accounts[op["account_id"]]["name"], "пришло",
            "выписка" if op["statement_line_id"] else "вручную", comment or None,
        ])
    for e in data.expected:
        usd = e["currency"] == "USD"
        account = data.accounts.get(e["account_id"])
        rows.append([
            as_date(e["window_from"]), None, e["title"], som(e["amount"]) if usd else None, None,
            None if usd else som(e["amount"]), None, account["name"] if account else None, "ждём", "план", e["note"],
        ])
    rows.sort(key=lambda r: r[0])

    title(ws, "Доходы", "Пришедшие доходы за период и ожидания («ждём»; без своего курса считаются по курсу "
                        "с листа «На руках»).")
    end = write_table(ws, "Доходы", 5, 2, INCOME_COLUMNS, rows,
                      {"Дата": DATE, "Месяц": MONTH, "В $": USD, "Курс": RATE, "Сом": SOM, "В сомах": SOM},
                      calculated=INCOME_CALCULATED)
    widths(ws, dict(zip("ABCDEFGHIJKL", [2, 11.5, 15, 36, 10, 8, 13, 13, 22, 10, 10, 44])))
    ws.freeze_panes = "C6"
    accounts = ",".join(a["name"] for a in data.accounts.values())
    dropdown(ws, f"I6:I{end + 200}", quoted(accounts))
    dropdown(ws, f"J6:J{end + 200}", '"пришло,ждём"')
    dropdown(ws, f"K6:K{end + 200}", '"выписка,вручную,план"')

    # источники × месяцы (только «пришло»)
    arrived = [r for r in rows if r[8] == "пришло"]
    sources = sorted({r[2] for r in arrived})
    months = sorted({timeutil.month_of(r[0]) for r in arrived})
    caption(ws, "N4", "Доход по источникам и месяцам (только «пришло»)")
    head(put(ws, "N5", "Источник"))
    for j, month in enumerate(months):
        head(put(ws, (5, 15 + j), month_date(month), MONTH), "right")
    for i, source in enumerate(sources):
        row = 6 + i
        put(ws, (row, 14), source)
        for j in range(len(months)):
            letter = col_letter(15 + j)
            formula(ws, (row, 15 + j), f'SUMIFS(Доходы[В сомах],Доходы[Источник],$N{row},'
                                       f'Доходы[Месяц],{letter}$5,Доходы[Статус],"пришло")', SOM)
    if sources:
        total = 6 + len(sources)
        put(ws, (total, 14), "Итого")
        for j in range(len(months)):
            letter = col_letter(15 + j)
            formula(ws, (total, 15 + j), f"SUM({letter}6:{letter}{total - 1})", SOM)
        for j in range(len(months) + 1):
            ws.cell(total, 14 + j).font = font(bold=True)
            ws.cell(total, 14 + j).fill = fill(LIGHT)
    ws.column_dimensions["N"].width = 40
    for j in range(len(months)):
        ws.column_dimensions[col_letter(15 + j)].width = 14


# =====================================================================================================
# Долги и возвраты — та же форма, что лист владельца
# =====================================================================================================
def _debts_sheet(ws, data: Export) -> dict:
    lent = [e for e in data.debts if e["kind"] == "lent"]
    back = [e for e in data.debts if e["kind"] in ("repaid", "forgiven")]
    forgiven = [e for e in back if e["kind"] == "forgiven"]
    mine = [e for e in data.debts if e["kind"] in ("borrowed", "repaid_by_me")]
    name = data.people.get

    lent_rows = [[name(e["person_id"]), as_date(e["date"]), som(e["amount"])] for e in lent]
    lent_end = write_table(ws, "Заем", 1, 1, ["ФИО", "Дата Займа", "Сумма Займа"], lent_rows,
                           {"Дата Займа": DATE, "Сумма Займа": SOM})
    back_rows = [[name(e["person_id"]), as_date(e["date"]), som(e["amount"]), None] for e in back]
    write_table(ws, "Возврат", 1, 5, ["ФИО", "Дата возврата", "Сумма возврата", "Остаток"], back_rows,
                {"Дата возврата": DATE, "Сумма возврата": SOM, "Остаток": SOM})
    for i in range(max(len(back), 1)):
        row = 2 + i
        formula(ws, f"H{row}", f'IF(E{row}="","",SUMIFS(Заем[Сумма Займа],Заем[ФИО],E{row})'
                               f'-SUMIFS($G$2:G{row},$E$2:E{row},E{row}))', SOM)
    for table_rows, events, first_col in ((lent_end, lent, 1), (None, back, 5)):
        for i, e in enumerate(events):
            if e["kind"] == "forgiven":
                for c in range(first_col, first_col + 4):
                    ws.cell(2 + i, c).fill = fill("FCE4D6")
                text = "Простил — не деньги: долг списан."
                if e["comment"]:
                    text += " " + e["comment"]
                ws.cell(2 + i, first_col).comment = Comment(clean(text), "бюджет", width=260, height=90)
            elif e["comment"]:
                ws.cell(2 + i, first_col).comment = Comment(clean(e["comment"]), "бюджет", width=260, height=90)

    balances: dict[int, int] = {}
    for e in data.debts:
        sign = {"lent": 1, "repaid": -1, "forgiven": -1}.get(e["kind"])
        if sign:
            balances[e["person_id"]] = balances.get(e["person_id"], 0) + sign * e["amount"]
    debtors = sorted(((pid, v) for pid, v in balances.items() if v >= 100), key=lambda x: (-x[1], name(x[0])))

    head(put(ws, "J1", "ФИО"))
    head(put(ws, "K1", "Полный остаток:"))
    for i, (pid, _) in enumerate(debtors):
        row = 2 + i
        put(ws, f"J{row}", name(pid))
        formula(ws, f"K{row}", f"SUMIFS(Заем[Сумма Займа],Заем[ФИО],J{row})"
                               f"-SUMIFS(Возврат[Сумма возврата],Возврат[ФИО],J{row})", SOM)
    last = 1 + max(len(debtors), 1)
    if not debtors:
        put(ws, "J2", "Долгов нет")
        put(ws, "K2", 0, SOM)
    formula(ws, "L1", f"SUM(K2:K{last})", SOM)
    ws["L1"].font = font(bold=True, color=NAVY)
    ws["L1"].fill = fill(LIGHT)
    muted(put(ws, f"J{last + 2}", "Список — на день выгрузки; суммы пересчитываются."))

    caption(ws, "N1", "Простил (долг списан, денег не было)")
    forgiven_rows = [[name(e["person_id"]), as_date(e["date"]), som(e["amount"]), e["comment"]] for e in forgiven]
    write_table(ws, "Простил", 2, 14, ["Кому", "Когда", "Сколько", "Почему"], forgiven_rows,
                {"Когда": DATE, "Сколько": SOM})
    muted(put(ws, f"N{4 + max(len(forgiven), 1)}",
              "Эти суммы уже стоят в «Возврат» (оранжевые строки), как в твоём журнале."))

    if mine:
        first = 7 + max(len(forgiven), 1)
        caption(ws, f"N{first}", "Мои долги")
        labels = {"borrowed": "взял", "repaid_by_me": "вернул"}
        mine_rows = [[name(e["person_id"]), as_date(e["date"]), labels[e["kind"]], som(e["amount"])] for e in mine]
        write_table(ws, "МоиДолги", first + 1, 14, ["У кого", "Дата", "Что", "Сумма"], mine_rows,
                    {"Дата": DATE, "Сумма": SOM})

    widths(ws, {"A": 22.6, "B": 13, "C": 15, "D": 4, "E": 22.6, "F": 15, "G": 17, "H": 13.6, "I": 4, "J": 23.6,
                "K": 17, "L": 15, "M": 4, "N": 23, "O": 13, "P": 14, "Q": 42})
    ws.freeze_panes = "A2"
    return {"last": last, "count": len(debtors), "has_forgiven": bool(forgiven),
            "balances": {pid: v for pid, v in debtors}}


# =====================================================================================================
# На руках
# =====================================================================================================
def _on_hand_sheet(ws, data: Export, reference: dict, debts: dict) -> None:
    f = data.forecast
    month = f["month"]
    wb = ws.parent
    title(ws, "На руках к концу месяца")
    put(ws, "B3", "Месяц прогноза")
    put(ws, "C3", month_date(month), MONTH).font = font(bold=True)
    put(ws, "E3", "Выгружено на дату")
    put(ws, "F3", as_date(str(data.today)), DATE)
    source = {"nbkr": "Нацбанк КР", "manual": "ручной", "fallback": "запасной"}[f["rate"]["source"]]
    put(ws, "B4", f"Курс $ из приложения ({source})")
    put(ws, "C4", f["rate"]["rate_e4"] / 10_000, RATE)
    put(ws, "E4", "Курс вручную (перекрывает)")
    as_input(ws["F4"], RATE)
    put(ws, "B5", "Курс $ — используется")
    formula(ws, "C5", "IF(ISNUMBER(F4),F4,C4)", RATE)
    ws["C5"].font = font(bold=True)
    put(ws, "E6", "Дней осталось (на день выгрузки)")
    put(ws, "F6", f["days_left"], DAYS)
    for name, ref in (("Курс", "$C$5"), ("Месяц_прогноза", "$C$3"), ("Дата_остатков", "$F$3"),
                      ("Курс_авто", "$C$4"), ("Курс_вручную", "$F$4"), ("Отложил_план", "$F$18")):
        _define(wb, name, f"'На руках'!{ref}")

    section(ws, 8, f"ИТОГ — прогноз на {month_text(month, inline=True)}")

    # ---------- таблицы (ниже итога) ----------
    money_formats = {"Сом": SOM, "В $": USD, "В сомах": SOM, "В прогноз": SOM, "Должен сейчас": SOM,
                     "Ожидаю вернуть": SOM}

    def split(amount: int | None, currency: str) -> list:
        """→ [Сом, В $]."""
        return [som(amount), None] if currency == "KGS" else [None, som(amount)]

    def block(start: int, heading: str, table: str, headers: list, rows: list, calculated: dict,
              inputs: set, note: str) -> tuple[int, int]:
        section(ws, start - 1, heading)
        end = write_table(ws, table, start, 2, headers, rows, money_formats, calculated, inputs)
        muted(put(ws, (end + 1, 2), note))
        return start + 1, end

    row = 31
    balance_rows, savings_rows = [], []
    for line in f["balances"]["items"]:
        account = data.accounts[line["ref"]["id"]]
        if account["kind"] in ("crypto", "savings"):
            savings_rows.append(row + 1 + len(balance_rows))
        balance_rows.append([line["title"], *split(line["amount"], line["currency"]), None, None])
    first, end = block(row, "Остатки на счетах", "Остатки", ["Счёт", "Сом", "В $", "В сомах", "Комментарий"],
                       balance_rows,
                       {"В сомах": "=N(Остатки[[#This Row],[Сом]])+N(Остатки[[#This Row],[В $]])*Курс"},
                       {"Счёт", "Сом", "В $", "Комментарий"},
                       "Кредитка — не остаток, а долг: стоит в «Обязательных» и гасится целиком."
                       + (f" {f['balances_note']}." if f.get("balances_note") else ""))

    def planned(table: str, condition: str) -> str:
        value = f"N({table}[[#This Row],[Сом]])+N({table}[[#This Row],[В $]])*Курс"
        return f"=IF({condition},{value},0)"

    rows = []
    for line in f["incomes"]["items"]:
        waiting = line["status"] == "expected"
        when = as_date(line["date"]).strftime("с %d.%m") if line["date"] else None
        rows.append([line["title"], *split(line["amount"], line["currency"]), None, when,
                     "ждём" if waiting else "пришло", "да" if line["included"] or not waiting else "нет", None])
    income_first, income_end = block(
        end + 4, "Ожидаемые поступления", "Поступления",
        ["Источник", "Сом", "В $", "В прогноз", "Когда", "Статус", "Учитывать", "Комментарий"], rows,
        {"В прогноз": planned("Поступления", 'AND(Поступления[[#This Row],[Статус]]="ждём",'
                                             'Поступления[[#This Row],[Учитывать]]="да")')},
        {"Источник", "Сом", "В $", "Когда", "Статус", "Учитывать", "Комментарий"},
        "Пришло — поставь статус «пришло» и поправь «Остатки», чтобы не посчитать дважды.")
    dropdown(ws, f"G{income_first}:G{income_end}", '"ждём,пришло"')
    dropdown(ws, f"H{income_first}:H{income_end}", '"да,нет"')

    lines = [(data.promises[line["ref"]["id"]] if line["ref"]["entity"] == "promise"
              else {"person_id": line["ref"]["id"], "text": None}, line) for line in f["returns"]["items"]]
    per_person: dict[int, int] = {}
    for promise, _ in lines:
        per_person[promise["person_id"]] = per_person.get(promise["person_id"], 0) + 1
    rows = []
    for promise, line in lines:
        pid = promise["person_id"]
        whole = per_person[pid] == 1 and line["amount"] == debts["balances"].get(pid)
        rows.append([data.people[pid], None, None if whole else som(line["amount"]), None,
                     promise["text"] or ("обещал вернуть" if "id" in promise else None), "да" if line["included"] else "нет", None])
    rows += [[data.people[pid], None, None, None, None, "нет", None]
             for pid in debts["balances"] if pid not in per_person]
    debt_formula = (f"=IFERROR(INDEX({DEBTS_REF}!$K$2:$K${debts['last']},"
                    f"MATCH(Возвраты_план[[#This Row],[Человек]],{DEBTS_REF}!$J$2:$J${debts['last']},0)),0)")
    return_first, return_end = block(
        income_end + 4, "Ожидаемые возвраты долгов", "Возвраты_план",
        ["Человек", "Должен сейчас", "Ожидаю вернуть", "В прогноз", "Когда / с чем", "Учитывать", "Комментарий"],
        rows,
        {"Должен сейчас": debt_formula,
         "В прогноз": '=IF(Возвраты_план[[#This Row],[Учитывать]]<>"да",0,'
                      'IF(ISNUMBER(Возвраты_план[[#This Row],[Ожидаю вернуть]]),'
                      'Возвраты_план[[#This Row],[Ожидаю вернуть]],Возвраты_план[[#This Row],[Должен сейчас]]))'},
        {"Человек", "Ожидаю вернуть", "Когда / с чем", "Учитывать", "Комментарий"},
        "«Ожидаю вернуть» пусто = весь долг с листа «Долги и возвраты».")
    dropdown(ws, f"G{return_first}:G{return_end}", '"да,нет"')

    month_number = timeutil.parse_month(month)[1]
    shown: set[int] = set()
    rows = []
    for line in f["obligations"]["items"]:
        ob = data.obligations[line["ref"]["id"]]
        shown.add(ob["id"])
        comment = {"paid": "уже оплачено", "excluded": "пропущено в этом месяце",
                   "unknown_amount": "сумма неизвестна"}.get(line["status"], ob["note"])
        rows.append([line["title"], *split(line["amount"], line["currency"]), None,
                     as_date(line["date"]).strftime("%d.%m"),
                     ob["month_of_year"] if ob["kind"] == "yearly" else None,
                     "да" if line["included"] else "нет", comment])
    for ob in data.obligations.values():  # годовые из других месяцев видно, но в сумму они не входят
        if ob["kind"] == "yearly" and ob["mandatory"] and ob["id"] not in shown \
                and ob["month_of_year"] != month_number:
            rows.append([ob["title"], *split(ob["amount"], ob["currency"]), None,
                         f"{ob['day_of_month']}-го" if ob["day_of_month"] else None, ob["month_of_year"], "да",
                         ob["note"]])
    for line in f["credit_payoff"]["items"]:
        rows.append([line["title"], *split(line["amount"], line["currency"]), None, "сразу", None, "да", None])
    due_first, due_end = block(
        return_end + 4, "Обязательные расходы", "Обязательные",
        ["Расход", "Сом", "В $", "В прогноз", "Когда", "Месяц годового платежа", "Учитывать", "Комментарий"], rows,
        {"В прогноз": planned("Обязательные", 'AND(Обязательные[[#This Row],[Учитывать]]="да",'
                              'OR(Обязательные[[#This Row],[Месяц годового платежа]]="",'
                              'Обязательные[[#This Row],[Месяц годового платежа]]=MONTH(Месяц_прогноза)))')},
        {"Расход", "Сом", "В $", "Когда", "Месяц годового платежа", "Учитывать", "Комментарий"},
        "«Месяц годового платежа»: 1–12 для годовых, пусто — каждый месяц.")
    dropdown(ws, f"H{due_first}:H{due_end}", '"да,нет"')

    rows = [[line["title"], *split(line["amount"], line["currency"]), None, None,
             "да" if line["included"] else "нет",
             "сумма неизвестна — впиши" if line["status"] == "unknown_amount" else None]
            for line in f["purchases"]["items"]]
    buy_first, buy_end = block(
        due_end + 4, "Планируемые покупки", "Покупки",
        ["Покупка", "Сом", "В $", "В прогноз", "Когда", "Учитывать", "Комментарий"], rows,
        {"В прогноз": planned("Покупки", 'Покупки[[#This Row],[Учитывать]]="да"')},
        {"Покупка", "Сом", "В $", "Когда", "Учитывать", "Комментарий"}, "Впиши сумму — учтётся.")
    dropdown(ws, f"G{buy_first}:G{buy_end}", '"да,нет"')

    # ---------- итог ----------
    avg = f["avg_spend"]
    # одно число «отложено» для приложения и книги: из прогноза приложения (T4-3). Накопительные счета, которые
    # выключены из прогноза, в таблице «Остатки» не видны, поэтому суммой строк таблицы его не получить
    saved_default = str(som(f["saved"]))
    saved_label = ("Отложил (задано в приложении; можно вписать своё)" if f["saved_source"] == "manual"
                   else "Отложил (= остаток накоплений в приложении; можно вписать своё)")
    totals = [
        (9, "Деньги сейчас (остатки на счетах и накоплениях)", "SUM(Остатки[В сомах])", "таблица «Остатки» ниже"),
        (10, "+ Ожидаемые поступления", "SUM(Поступления[В прогноз])", "статус «ждём» и «учитывать = да»"),
        (11, "+ Ожидаемые возвраты долгов", "SUM(Возвраты_план[В прогноз])", "«учитывать = да»"),
        (12, "− Обязательные расходы (вкл. кредитку)", "SUM(Обязательные[В прогноз])",
         "подписки, кредитка целиком, годовые — в свой месяц"),
        (13, "− Планируемые покупки", "SUM(Покупки[В прогноз])", "впиши сумму — учтётся"),
        (14, "(а) Чистыми на руках к концу месяца", "C9+C10+C11-C12-C13", "если все вернут и ничего лишнего не тратить"),
        (15, "Обычные траты в месяц (в среднем по факту)", None, None),
        (16, "Обычные траты до конца месяца (в день × дней осталось)", "F16*F6", None),
        (17, "(б) На руках с учётом обычных трат", "C14-C16", "реалистичный прогноз"),
        (18, saved_label, f"IF(ISNUMBER(F18),F18,{saved_default})", None),
        (19, "Можно тратить до конца месяца = (а) − отложил − цели", "C14-C18-N(F19)", None),
        (20, "В день до конца месяца", "IF(F6>0,C19/F6,0)", "можно тратить ÷ дней осталось"),
        (21, "Если тратить как обычно, останется = (б) − отложил − цели", "C17-C18-N(F19)", None),
    ]
    for line_no, label, expr, note in totals:
        put(ws, f"B{line_no}", label)
        if expr:
            formula(ws, f"C{line_no}", expr)
        ws[f"C{line_no}"].number_format = SOM
        if note:
            muted(put(ws, f"E{line_no}", note))
        ws[f"B{line_no}"].border = HAIR
        ws[f"C{line_no}"].border = HAIR
    ws["C15"].value = som(avg["per_month"])
    ws["C20"].number_format = SOM_DAY
    put(ws, "E16", "в день:").alignment = Alignment(horizontal="right")
    put(ws, "F16", som(avg["per_day"]), '#,##0.00 "сом в день"')
    put(ws, "E15", "по месяцам:").alignment = Alignment(horizontal="right")
    put(ws, "F15", ", ".join(MONTH_NAMES[int(m[5:]) - 1].lower() for m in avg["months"]) or "нет данных")
    muted(put(ws, "B22", f"Среднее посчитано приложением: {avg['excluded_note']}."))
    put(ws, "E18", "вручную:").alignment = Alignment(horizontal="right")
    as_input(ws["F18"], SOM)
    put(ws, "E19", "цели на этот месяц:").alignment = Alignment(horizontal="right")
    as_input(put(ws, "F19", som(f["goals"])), SOM)
    for line_no in (14, 17, 19):
        for c in ("B", "C"):
            ws[f"{c}{line_no}"].fill = fill(LIGHT)
        ws[f"B{line_no}"].font = font(bold=True, size=13)
        ws[f"C{line_no}"].font = font(bold=True, size=13, color=GREEN if line_no == 19 else NAVY)

    # ---------- текущий месяц по факту ----------
    section(ws, 23, "Текущий месяц по факту (обычные траты)")
    lo, hi = reference["categories_range"]
    groups, cats, in_avg = (f"'Справочник'!${c}${lo}:${c}${hi}" for c in ("A", "B", "D"))
    spent = (f'-SUMPRODUCT(({in_avg}="да")*SUMIFS(Операции[Сумма],Операции[Тип],"Расход",'
             f'Операции[Группа],{groups},Операции[Категория],{cats},Операции[Месяц],$C$3,'
             f'Операции[Сумма],">"&-$H$15,Операции[Сумма],"<"&$H$15))')
    put(ws, "G15", "порог разовой траты:").alignment = Alignment(horizontal="right")
    as_input(put(ws, "H15", som(data.avg_threshold)), SOM)
    passed = data.today.day
    facts = [
        (24, "Потрачено с 1-го числа (по «Операциям»)", spent, SOM),
        (25, "В день по факту в этом месяце", f"C24/{passed}", SOM_DAY),
        (26, "Если так дальше — за месяц выйдет", f"C25*{timeutil.days_in(month)}", SOM),
        (27, "Разница с обычным месяцем (+ трачу больше)", "C26-C15",
         '[Red]+#,##0 "сом";[Color10]-#,##0 "сом";"как обычно"'),
    ]
    for line_no, label, expr, number_format in facts:
        put(ws, f"B{line_no}", label)
        formula(ws, f"C{line_no}", expr, number_format)
    muted(put(ws, "E24", "порог из H15 влияет только на этот блок; разовые траты, помеченные в приложении, тут не видны"))

    if f["warnings"]:
        first_warning = buy_end + 4
        caption(ws, f"B{first_warning - 1}", "Замечания прогноза")
        for i, warning in enumerate(f["warnings"]):
            muted(put(ws, (first_warning + i, 2), warning["text"]))

    widths(ws, {"A": 2, "B": 54, "C": 16, "D": 16, "E": 30, "F": 46, "G": 22, "H": 13, "I": 70})
    ws.freeze_panes = "A7"


# =====================================================================================================
# Итоги по категориям
# =====================================================================================================
def _totals_sheet(ws, data: Export, reference: dict) -> None:
    months = data.months or [data.month_to]
    count = len(months)
    first_col = 3
    last_letter = col_letter(first_col + count - 1)
    total_col, avg_col, share_col = first_col + count, first_col + count + 1, first_col + count + 2
    full = sum(1 for m in months if m < timeutil.month_of(data.today))

    title(ws, "Итоги по категориям")
    put(ws, "B3", "Период: с месяца").alignment = Alignment(horizontal="right")
    put(ws, "C3", month_date(months[0]), MONTH).font = font(bold=True)
    put(ws, "D3", "по").alignment = Alignment(horizontal="center")
    put(ws, "E3", month_date(months[-1]), MONTH).font = font(bold=True)
    muted(put(ws, "F3", "период задаётся при выгрузке из приложения"))
    for name, ref in (("Период_с", "$C$3"), ("Период_по", "$E$3")):
        _define(ws.parent, name, f"'Итоги по категориям'!{ref}")

    def header(row: int, label: str, extra: tuple = ()):
        head(put(ws, (row, 2), label))
        for j, month in enumerate(months):
            head(put(ws, (row, first_col + j), month_date(month), MONTH), "right")
        for k, text in enumerate(("Итого", "Среднее за полный мес.", *extra)):
            head(put(ws, (row, total_col + k), text), "right")
        ws.row_dimensions[row].height = 30

    def line(row: int, label: str, expr, number_format: str, header_row: int):
        """expr(буква колонки) → формула за месяц из шапки header_row."""
        put(ws, (row, 2), label)
        for j in range(count):
            letter = col_letter(first_col + j)
            formula(ws, (row, first_col + j), expr(letter, f"{letter}${header_row}"), number_format)
        formula(ws, (row, total_col), f"SUM(C{row}:{last_letter}{row})", number_format)
        average = f"AVERAGE(C{row}:{col_letter(first_col + full - 1)}{row})" if full else "0"
        formula(ws, (row, avg_col), average, number_format)

    def by_type(kind: str, month: str) -> str:
        return f'SUMIFS(Операции[Сумма],Операции[Тип],{quoted(kind)},Операции[Месяц],{month})'

    offline = [a["name"] for a in data.accounts.values() if a["kind"] in ("crypto", "cash")]

    section(ws, 5, "Главное по месяцам", 2, 2)
    header(6, "Показатель")
    line(7, "Доход (всего)", lambda c, m: by_type("Доход", m), SOM, 6)
    line(8, "   пришло на банковские счета", lambda c, m: f"{c}7-{c}9", SOM, 6)
    line(9, "   на накоплениях / наличными",
         lambda c, m: "+".join(f'SUMIFS(Операции[Сумма],Операции[Тип],"Доход",Операции[Счёт],{quoted(a)},'
                               f'Операции[Месяц],{m})' for a in offline) or "0", SOM, 6)
    line(10, "Реальные расходы", lambda c, m: "-" + by_type("Расход", m), SOM, 6)
    line(11, "Доход − реальные расходы", lambda c, m: f"{c}7-{c}10", SOM, 6)
    line(12, "Отложил", lambda c, m: "-" + by_type("Отложил", m), SOM, 6)
    for row in (7, 10, 11):
        ws.cell(row, 2).font = font(bold=True)

    section(ws, 15, "Типы операций (+ пришло, − ушло)", 2, 2)
    header(16, "Тип")
    for i, kind in enumerate(TYPE_NAMES.values()):
        line(17 + i, kind, lambda c, m, kind=kind: by_type(kind, m), SOM_PM, 16)
    cond(ws, f"B17:{col_letter(avg_col)}{16 + len(TYPE_NAMES)}", "MOD(ROW(),2)=0", background=ZEBRA)

    section(ws, 30, "Расходы по группам и категориям", 2, 2)
    header(31, "Группа / категория", ("Доля",))
    total_row = 32
    line(total_row, "ИТОГО реальные расходы", lambda c, m: "-" + by_type("Расход", m), SOM, 31)
    row = total_row
    group_rows, category_rows = [], []
    for group in reference["groups"]:
        row += 1
        group_rows.append(row)
        line(row, group, lambda c, m, g=group: (f'-SUMIFS(Операции[Сумма],Операции[Тип],"Расход",'
                                                f'Операции[Группа],{quoted(g)},Операции[Месяц],{m})'), SOM, 31)
        for category in (c["name"] for c in data.categories if c["group_name"] == group):
            row += 1
            category_rows.append(row)
            line(row, "      " + category,
                 lambda c, m, g=group, k=category: (
                     f'-SUMIFS(Операции[Сумма],Операции[Тип],"Расход",Операции[Группа],{quoted(g)},'
                     f'Операции[Категория],{quoted(k)},Операции[Месяц],{m})'), SOM, 31)
    outside = row + 1
    line(outside, OUTSIDE_TREE,
         lambda c, m: "ROUND(" + f"{c}{total_row}-" + (f"SUM({','.join(f'{c}{r}' for r in group_rows)})"
                                                       if group_rows else "0") + ",0)", SOM, 31)
    for r in range(total_row, outside + 1):
        letter = col_letter(total_col)
        formula(ws, (r, share_col), f"IF({letter}${total_row}=0,0,{letter}{r}/{letter}${total_row})", PCT)

    last = col_letter(share_col)
    for c in range(2, share_col + 1):
        ws.cell(total_row, c).font = font(bold=True, color="FFFFFF")
        ws.cell(total_row, c).fill = fill(NAVY)
        ws.cell(outside, c).font = font(italic=True, color="808080")
    for r in group_rows:
        for c in range(2, share_col + 1):
            ws.cell(r, c).font = font(bold=True)
            ws.cell(r, c).fill = fill(LIGHT)
    for r in category_rows:
        if r % 2 == 0:
            for c in range(2, share_col + 1):
                ws.cell(r, c).fill = fill(ZEBRA)

    widths(ws, {"A": 2, "B": 42})
    for c in range(first_col, share_col + 1):
        ws.column_dimensions[col_letter(c)].width = 14
    ws.freeze_panes = "C4"
    ws.print_area = f"A1:{last}{outside}"


# =====================================================================================================
# Сводка
# =====================================================================================================
def _summary_sheet(ws, data: Export, reference: dict, debts: dict) -> None:
    ws.sheet_view.showGridLines = False
    title(ws, "Сводка")
    months = data.months or [data.month_to]
    current = timeutil.month_of(data.today)
    chosen = ([m for m in months if m < current] or months)[-1]
    put(ws, "B3", "Месяц").font = font(bold=True)
    ws["B3"].alignment = Alignment(horizontal="right")
    as_input(put(ws, "C3", month_date(chosen), MONTH)).font = font(bold=True, size=12)
    muted(put(ws, "E3", "← выбери месяц из списка; карточки и графики расходов пересчитаются"))
    dropdown(ws, "C3", "Месяцы")
    _define(ws.parent, "Выбр_месяц", "'Сводка'!$C$3")

    now, before = "$C$3", "EDATE($C$3,-1)"

    def by_type(kind: str, month: str) -> str:
        return f'SUMIFS(Операции[Сумма],Операции[Тип],{quoted(kind)},Операции[Месяц],{month})'

    def income(month):
        return by_type("Доход", month)

    def spent(month):
        return "-" + by_type("Расход", month)

    def journal(table: str, date_col: str, sum_col: str, month: str) -> str:
        return f'SUMIFS({table}[{sum_col}],{table}[{date_col}],">="&{month},{table}[{date_col}],"<"&EDATE({month},1))'

    def lent(month):
        return journal("Заем", "Дата Займа", "Сумма Займа", month)

    def returned(month):  # деньгами: прощённое лежит в «Возврат», но это не возврат
        return (journal("Возврат", "Дата возврата", "Сумма возврата", month) + "-"
                + journal("Простил", "Когда", "Сколько", month))

    cards = [  # строка, колонка, подпись, значение, под-значение, под-подпись, формат под-значения
        (5, 2, "Доход", income(now), f"B6-{income(before)}", "к прошлому месяцу", UP_GOOD),
        (5, 5, "Реальные расходы", spent(now), f"E6-({spent(before)})", "к прошлому месяцу", UP_BAD),
        (5, 8, "Доход − расходы", "B6-E6", f"H6-({income(before)}-({spent(before)}))", "к прошлому месяцу", UP_GOOD),
        (5, 11, "Отложил", "-" + by_type("Отложил", now), "-" + by_type("Отложил", before), "в прошлом месяце", SOM),
        (9, 2, "Дал в долг", lent(now), lent(before), "в прошлом месяце", SOM),
        (9, 5, "Вернули долгов", returned(now), returned(before), "в прошлом месяце", SOM),
        (9, 8, "Мне должны сейчас", f"{DEBTS_REF}!$L$1", f'COUNTIF({DEBTS_REF}!$K$2:$K${debts["last"]},">0")',
         "человек", '0 "чел."'),
        (9, 11, f"На руках к концу: {month_text(data.forecast['month'], inline=True)}", "'На руках'!$C$14", "'На руках'!$C$19",
         "можно тратить", SOM),
    ]
    thin = Side(style="thin", color="BFBFBF")
    for row, col, label, value, sub, sub_label, sub_format in cards:
        left, right = col_letter(col), col_letter(col + 1)
        for rr in range(row, row + 3):
            for cc in (col, col + 1):
                cell = ws.cell(rr, cc)
                cell.fill = fill("F3F6FA")
                cell.border = Border(left=thin if cc == col else None, right=thin if cc != col else None,
                                     top=thin if rr == row else None, bottom=thin if rr == row + 2 else None)
        ws.merge_cells(f"{left}{row}:{right}{row}")
        ws.merge_cells(f"{left}{row + 1}:{right}{row + 1}")
        put(ws, f"{left}{row}", label).font = font(color="595959", bold=True)
        big = formula(ws, f"{left}{row + 1}", value, SOM)
        color = "C00000" if label == "Реальные расходы" else GREEN if row == 9 and col == 11 else NAVY
        big.font = font(bold=True, size=20, color=color)
        big.alignment = Alignment(horizontal="left", vertical="center")
        muted(put(ws, f"{left}{row + 2}", sub_label))
        formula(ws, f"{right}{row + 2}", sub, sub_format).alignment = Alignment(horizontal="right")
        ws.row_dimensions[row + 1].height = 32
    for letter, width in zip("ABCDEFGHIJKLMN", [2, 17, 17, 2, 17, 17, 2, 17, 17, 2, 17, 17, 2, 4]):
        ws.column_dimensions[letter].width = width

    charts.build(ws, data, reference["groups"], months, chosen, debts)


__all__ = ["build_workbook"]
