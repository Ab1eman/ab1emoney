"""Разбор XLS Мбанка через xlrd + человекочитаемый контрагент как mname() в classify.py (§8.1)."""
from __future__ import annotations

import re
from datetime import datetime

import xlrd

from .base import ParserInfo, StatementRow
from .common import ParseError, make_ts, to_tyiyn, with_line_keys

_HEADER = ["Дата", "Получатель/Плательщик", "Дебет", "Кредит", "Операция"]
_BANK_NAME = 'ОАО "МБАНК"'


def read_cells(data: bytes) -> list[list]:
    """Непустые значения каждой строки первого листа."""
    try:
        sheet = xlrd.open_workbook(file_contents=data).sheet_by_index(0)
    except Exception as e:  # не XLS или битый файл
        raise ParseError("не удалось прочитать XLS") from e
    return [[c.value for c in sheet.row(i) if c.value != ""] for i in range(sheet.nrows)]


def counterparty_name(who: str, desc: str) -> str:
    """Читаемый контрагент: у карточных и QR-операций банк пишет вместо получателя себя."""
    if who != _BANK_NAME:
        return re.sub(r"Покупка по QR\s*-\s*", "", who).strip()
    m = re.search(r"Оплата по QR(?: Тулпар)?\. [^/]*/[^/]*/([^/]*)/", desc)
    if m:
        return m.group(1).strip()
    m = re.search(r'^QR/"?(.+?)"?/20\d\d-', desc)
    if m:
        return m.group(1).replace('\\"', '"')
    m = re.search(r"Получатель: Перевод по QR\. [^/]*/[^/]*/([^/]*)/", desc)
    if m:
        return "QR-перевод: " + m.group(1)
    m = re.search(r"Получатель: ([^.]+)\.", desc)
    if m:
        return m.group(1)
    parts = [p.strip() for p in desc.split("\\") if p.strip()]
    if len(parts) >= 3:
        # карта Мбанка: ID\страна\город\[адрес\]МАГАЗИН\ID
        if len(parts) >= 4 and parts[-1] == parts[0]:
            parts = parts[:-1]
        return parts[-1] if len(parts) >= 4 else parts[2]
    return desc[:60]


def _period(cells: list[list]) -> tuple[str | None, str | None]:
    for row in cells[:15]:
        for v in row:
            m = re.search(r"за период с\s+(\d\d\.\d\d\.\d{4})\s+по\s+(\d\d\.\d\d\.\d{4})", str(v))
            if m:
                a, b = (datetime.strptime(x, "%d.%m.%Y").date().isoformat() for x in m.groups())
                return a, b
    return None, None


def detect_info(cells: list[list]) -> ParserInfo | None:
    """None — это не выписка Мбанка."""
    top = cells[:25]
    if not any(_BANK_NAME.lower() in str(v).lower() for row in top for v in row):
        return None
    if _HEADER not in [[str(v).strip() for v in row] for row in top]:
        return None
    return ParserInfo("mbank_xls", "", *_period(cells))


def parse_cells(cells: list[list], account_code: str = "") -> list[StatementRow]:
    rows: list[StatementRow] = []
    totals: dict[str, int] = {}
    for values in cells:
        if len(values) == 2 and str(values[0]).startswith(("Зачисления за период", "Списания за период")):
            totals["in" if str(values[0]).startswith("Зачисления") else "out"] = to_tyiyn(values[1])
        if len(values) < 5:
            continue
        day, who, debit, credit, op = values[:5]
        try:
            dt = datetime.strptime(str(day), "%d.%m.%Y %H:%M")
        except ValueError:
            continue
        who, op = str(who), str(op)
        rows.append(StatementRow(
            ts=make_ts(dt.date().isoformat(), dt.strftime("%H:%M:%S")),
            amount=to_tyiyn(credit) - to_tyiyn(debit),
            fee=0,
            counterparty=counterparty_name(who, op),
            description=op,
            raw={"who": who},
            line_key="",
        ))
    got = {"in": sum(r.amount for r in rows if r.amount > 0),
           "out": -sum(r.amount for r in rows if r.amount < 0)}
    for k, v in totals.items():
        if got[k] != v:
            raise ParseError(f"Мбанк: итог «{k}» в выписке {v}, по строкам {got[k]} (тыйыны)")
    # банк пишет строки по возрастанию времени; сортировка устойчивая, порядок одинаковых сохраняется
    rows.sort(key=lambda r: r.ts)
    return with_line_keys(account_code, rows)


def parse(data: bytes, info: ParserInfo) -> list[StatementRow]:
    return parse_cells(read_cells(data), info.account_code)
