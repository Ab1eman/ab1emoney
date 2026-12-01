"""Разбор PDF Симбанка через pypdf — как code/excel-pipeline/parse.py (§8.1).

Колонки выписки: дата и время · детали (могут идти в несколько строк) · сумма · плата за кредит · баланс.
«Сумма» уже включает плату за кредит. В числах разряды разделены неразрывными пробелами.
Разбор проверяется дважды: итогами из шапки и цепочкой «баланс после операции».
"""
from __future__ import annotations

import io
import re

from pypdf import PdfReader

from .base import ParserInfo, StatementRow
from .common import ParseError, make_ts, to_tyiyn, with_line_keys

_DATE = re.compile(r"\d\d-\d\d-\d{4}")
_RECORD = re.compile(
    r"^(\d\d:\d\d:\d\d)\s*(.*?)\s*([+-][\d ]+,\d\d)\s+(-|[\d ]+,\d\d)\s+(-?[\d ]+,\d\d)$"
)
_FOOTER_START = '"Дос-Кредобанк"'
_SKIP_EXACT = {"кредит", "Баланс после", "операции"}
_NUM = r"(-?[\d\s\u00a0\u202f]+,\d\d)"


def extract_pages(data: bytes) -> list[str]:
    try:
        return [p.extract_text() or "" for p in PdfReader(io.BytesIO(data)).pages]
    except Exception as e:  # битый или не PDF
        raise ParseError("не удалось прочитать PDF") from e


def _iso(day: str) -> str:
    d, m, y = day.split("-")
    return f"{y}-{m}-{d}"


def read_header(first_page: str) -> dict:
    """Период, карта и контрольные итоги из шапки первой страницы."""
    head: dict = {}
    m = re.search(r"Номер карты клиента:\s*\d{6}\*{4}(\d{4})", first_page)
    head["card"] = m.group(1) if m else None
    m = re.search(r"Период:\s*(\d\d-\d\d-\d{4})\s*-\s*(\d\d-\d\d-\d{4})", first_page)
    head["period"] = (_iso(m.group(1)), _iso(m.group(2))) if m else (None, None)
    for name, label in (
        ("opening", "Остаток на начало периода"),
        ("closing", "Остаток на конец периода"),
        ("credit_limit", "Сумма установленного лимита"),
        ("credit_used", "Сумма использованного лимита"),
        ("total_out", "Сумма расходных операций по карте"),
        ("total_in", "Сумма поступлений по карте"),
    ):
        m = re.search(label + r":\s*" + _NUM, first_page)
        head[name] = to_tyiyn(m.group(1)) if m else None
    return head


def detect_info(pages: list[str]) -> ParserInfo | None:
    """None — это не выписка Симбанка. Чей это счёт, решает accounts.resolve по хвосту карты."""
    if not pages:
        return None
    whole_tail = pages[0] + "\n" + pages[-1]
    if "ВЫПИСКА ПО КАРТЕ" not in pages[0]:
        return None
    if not re.search(r"Дос-Кредобанк|Dos-Credobank|simbank", whole_tail, re.I):
        return None
    head = read_header(pages[0])
    if not head["card"]:
        return None
    return ParserInfo("simbank_pdf", "", head["period"][0], head["period"][1], card_tail=head["card"])


def parse_pages(pages: list[str], account_code: str) -> list[StatementRow]:
    rows: list[StatementRow] = []
    balances: list[int] = []
    bad: list[str] = []
    day: str | None = None
    buf: list[str] = []

    def flush() -> None:
        if day is None:
            return
        text = re.sub(r"[\u202f\u00a0]", " ", " ".join(buf)).strip()
        m = _RECORD.match(text)
        if not m:
            bad.append(day)
            return
        hms, details, amount, fee, balance = m.groups()
        rows.append(StatementRow(
            ts=make_ts(_iso(day), hms),
            amount=to_tyiyn(amount),
            fee=0 if fee == "-" else to_tyiyn(fee),
            counterparty=re.sub(r"Покупка по QR\s*-\s*", "", details).strip(),
            description=details,
            raw={"who": details, "balance": to_tyiyn(balance)},
            line_key="",
        ))
        balances.append(to_tyiyn(balance))

    for page in pages:
        for line in page.splitlines():
            s = line.strip()
            if _DATE.fullmatch(s):
                flush()
                day, buf = s, []
            elif s.startswith(_FOOTER_START):
                flush()
                day, buf = None, []
            elif s.startswith("=== page") or s.startswith("Дата Детали") or s in _SKIP_EXACT:
                continue
            elif day:
                buf.append(s)
    flush()

    if bad:
        raise ParseError(f"Симбанк: не разобрано строк: {len(bad)} (даты: {', '.join(sorted(set(bad))[:5])})")
    _check(read_header(pages[0]) if pages else {}, rows, balances)
    return with_line_keys(account_code, rows)


def _check(head: dict, rows: list[StatementRow], balances: list[int]) -> None:
    total_in = sum(r.amount for r in rows if r.amount > 0)
    total_out = -sum(r.amount for r in rows if r.amount < 0)
    for name, got in (("total_in", total_in), ("total_out", total_out)):
        if head.get(name) is not None and head[name] != got:
            raise ParseError(f"Симбанк: {name} в шапке {head[name]}, по строкам {got} (тыйыны)")
    # «Остаток на начало периода» из шапки в цепочку не берём: на реальных выписках он равен
    # балансу уже ПОСЛЕ первой операции. Цепочку проверяем со второй строки.
    prev = None
    for r, bal in zip(rows, balances):
        if prev is not None and prev + r.amount != bal:
            raise ParseError(f"Симбанк: разрыв в цепочке баланса на {r.ts}")
        prev = bal


def parse(data: bytes, info: ParserInfo) -> list[StatementRow]:
    return parse_pages(extract_pages(data), info.account_code)
