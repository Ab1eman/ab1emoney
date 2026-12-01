"""Всё, что выгрузка берёт из базы. Только чтение: рабочая база не меняется."""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime

from budget import db as database, timeutil
from budget.export.style import mask_numbers
from budget.services import forecast, plan, settings

# названия типов — как в книге A (в API «Мой долг» подписан длиннее)
TYPE_NAMES = {
    "expense": "Расход", "income": "Доход", "transfer": "Перевод между своими", "loan_out": "Займ выдан",
    "loan_back": "Возврат займа", "my_debt": "Мой долг", "for_other": "За другого",
    "inflow": "Поступление от людей", "saving": "Отложил", "found": "Найдено / корректировка",
}
TYPE_HELP = {
    "expense": ("реальная трата. Возвраты от магазинов и от близкого человека — плюсом в своей категории", "да"),
    "income": ("зарплата, подработки, проекты", "нет"),
    "transfer": ("между своими счетами. Не расход", "нет"),
    "loan_out": ("дал в долг", "нет"),
    "loan_back": ("мне вернули долг", "нет"),
    "my_debt": ("я взял в долг (+) / вернул свой долг (−)", "нет"),
    "for_other": ("заплатил за человека; его возврат сюда же", "нет"),
    "inflow": ("входящие, где не видно, кто и за что", "нет"),
    "saving": ("перевёл в накопления (минусом); забрал — плюсом", "нет"),
    "found": ("деньги нашлись (+) или пропали (−), откуда — не помню; меняет только остаток", "нет"),
}


def som(value: int | None) -> float | int | None:
    """тыйыны / центы → число для ячейки."""
    if value is None:
        return None
    return value // 100 if value % 100 == 0 else value / 100


def month_date(month: str) -> datetime:
    year, number = timeutil.parse_month(month)
    return datetime(year, number, 1)


def as_date(text: str) -> datetime:
    return datetime.fromisoformat(text[:10])


@dataclass
class Export:
    month_from: str
    month_to: str
    months: list[str]            # месяцы периода, за которые есть операции
    today: date
    bank_details: bool
    operations: list[dict]
    categories: list[dict]       # дерево расходов в порядке интерфейса
    accounts: dict[int, dict]
    expected: list[dict]         # ещё не пришедшие ожидания
    debts: list[dict]            # весь журнал долгов (от периода не зависит)
    people: dict[int, str]
    forecast: dict
    promises: dict[int, dict]
    obligations: dict[int, dict]
    avg_threshold: int


@contextmanager
def _with_plan_incomes(conn: sqlite3.Connection, month: str):
    """Ожидания месяца из планов доходов API создаёт при первом обращении. Выгрузка читает базу
    только на чтение, поэтому, если их ещё нет, считает прогноз на копии в памяти."""
    if not plan.missing_plan_incomes(conn, [month]):
        yield conn
        return
    memory = database.connect(":memory:")
    try:
        conn.backup(memory)
        plan.create_plan_incomes(memory, [month])
        yield memory
    finally:
        memory.close()


def _person_names(conn: sqlite3.Connection, hide: bool) -> dict[int, str]:
    """id → имя для книги, как в листе долгов (ФИО). Тёзки различаются номером."""
    names: dict[int, str] = {}
    taken: set[str] = set()
    for row in conn.execute("SELECT id, display_name, full_name FROM people ORDER BY id"):
        name = (row["full_name"] or row["display_name"] or "").strip() or f"Человек {row['id']}"
        if hide:
            name = mask_numbers(name)
        if name.casefold() in taken:
            name = f"{name} ({row['id']})"
        taken.add(name.casefold())
        names[row["id"]] = name
    return names


def collect(conn: sqlite3.Connection, month_from: str | None, month_to: str | None, *, today: date,
            bank_details: bool) -> Export:
    first, last = conn.execute(
        "SELECT MIN(month), MAX(month) FROM operations WHERE deleted_at IS NULL").fetchone()
    current = timeutil.month_of(today)
    month_from = month_from or first or current
    month_to = month_to or max(last or current, current)
    hide = not bank_details
    text = mask_numbers if hide else (lambda value: value)

    people = _person_names(conn, hide)
    accounts = {r["id"]: dict(r) for r in conn.execute("SELECT * FROM accounts ORDER BY sort, id")}

    operations = [dict(r) for r in conn.execute(
        "SELECT o.*, s.description AS bank_description FROM v_ops o "
        "LEFT JOIN statement_lines s ON s.id = o.statement_line_id "
        "WHERE o.month BETWEEN ? AND ? ORDER BY o.ts, o.id", (month_from, month_to))]
    for op in operations:
        op["merchant"] = text(op["merchant"])
        op["comment"] = text(op["comment"])
        op["question"] = text(op["question"])
        if hide:
            op["bank_description"] = None

    categories = [dict(r) for r in conn.execute(
        "SELECT g.name AS group_name, g.code AS group_code, c.name, c.hint, COALESCE(c.in_avg, g.in_avg, 1) AS in_avg "
        "FROM categories c JOIN category_groups g ON g.id = c.group_id "
        "WHERE g.kind = 'expense' AND (c.is_archived = 0 OR EXISTS (SELECT 1 FROM operations o "
        "WHERE o.category_id = c.id AND o.deleted_at IS NULL)) ORDER BY g.sort, g.id, c.sort, c.id")]

    debts = [dict(r) for r in conn.execute(
        "SELECT * FROM debt_events WHERE deleted_at IS NULL "
        "ORDER BY sheet_row IS NULL, sheet_row, date, id")]
    for event in debts:
        event["comment"] = text(event["comment"])

    with _with_plan_incomes(conn, current) as source:
        outlook = forecast.forecast(source, current)
        expected = [dict(r) for r in source.execute(
            "SELECT * FROM expected_incomes WHERE status = 'expected' ORDER BY window_from, id")]
        promises = {r["id"]: dict(r) for r in source.execute("SELECT * FROM promises")}
        obligations = {r["id"]: dict(r) for r in source.execute("SELECT * FROM obligations ORDER BY id")}
    if hide:
        for record in expected:
            record["note"] = mask_numbers(record["note"])
        for record in (*promises.values(), *obligations.values()):
            for key in ("text", "note", "title"):
                if record.get(key):
                    record[key] = mask_numbers(record[key])
    expected = [e for e in expected if month_from <= e["window_from"][:7] <= month_to]
    if hide:
        for block in ("balances", "incomes", "returns", "obligations", "credit_payoff", "purchases"):
            for line in outlook[block]["items"]:
                line["title"] = mask_numbers(line["title"])

    return Export(month_from=month_from, month_to=month_to, months=sorted({o["month"] for o in operations}),
                  today=today, bank_details=bank_details, operations=operations, categories=categories,
                  accounts=accounts, expected=expected, debts=debts, people=people, forecast=outlook,
                  promises=promises, obligations=obligations,
                  avg_threshold=settings.get(conn, "avg_one_off_threshold"))
