"""Выдуманные данные для тестов разметки: счета, люди, строки выписки, контекст."""
from __future__ import annotations

from budget import personal, scope
from budget.importer import codes as C
from budget.importer.base import (AccountRef, DebtEventRef, ExpectedIncomeRef, ImportContext, OpRef, PersonRef,
                                  RuleRef, StatementRow)
from budget.importer.common import norm_alias, with_line_keys
from budget.importer.rules_seed import classify_rules

CREDIT = AccountRef(1, "simbank_credit", "credit_card", "KGS", 300)
DEBIT = AccountRef(2, "simbank_debit", "debit_card", "KGS", 0)
MBANK = AccountRef(3, "mbank", "bank", "KGS", 0)
ACCOUNTS = [CREDIT, DEBIT, MBANK]

# personal.json свой у бюджета (accounts.md §1.6): здесь — файл владельца, как у бюджета №1 после переноса
with scope.use(scope.BudgetCtx(budget_id=0, public_id="", name="тест", role="system", db=None,
                               folder=personal.legacy_path().parent, personal_file=personal.legacy_path())):
    # свои источники дохода берём из personal.json, если он есть (локальные тесты), — в коде их нет
    CODES = sorted(set(C.by_name().values()) | {"income.family", "income.other"}
                   | set(personal.get("category_names") or {}))
    # имя родителя, на которое срабатывает правило «Семья» из personal.json (вне git); без файла — выдуманное
    MOM_NAME = personal.get("test_parent_name") or "Мама Тестова"
CATEGORY_IDS = {code: n for n, code in enumerate(CODES, 1)}

IVAN, PETR, MOM = 1, 2, 3
ANON = ["ElQR", "CASH IN", "Demir Bank"]


def person(pid, name, aliases, owed=0):
    return PersonRef(pid, name, name, tuple(norm_alias(a) for a in aliases), owed)


PEOPLE = [
    person(IVAN, "Тестов Иван", ["Тестов Иван", "Иван Т."], owed=5_000_00),
    person(PETR, "Пробный Пётр", ["Пробный Пётр", "Пётр П."], owed=3_000_00),
    person(MOM, MOM_NAME, [MOM_NAME]),
]


def rules():
    return [
        RuleRef(n, d.priority, d.field, d.pattern,
                next((a.id for a in ACCOUNTS if a.code == d.account_code), None),
                d.direction, d.amount_min, d.amount_max, d.ts_from, d.ts_to, d.set_type,
                CATEGORY_IDS.get(d.set_category_code or ""), None, d.set_comment)
        for n, d in enumerate(classify_rules([{"id": a.id, "code": a.code} for a in ACCOUNTS]), 1)
    ]


def ts(day: str, hms: str = "12:00:00") -> str:
    return f"2026-{day}T{hms}+06:00"


def rows(account: AccountRef, *specs) -> list[StatementRow]:
    """spec = (ts, сумма в сомах, контрагент[, комиссия в сомах[, описание]])."""
    out = []
    for spec in specs:
        when, amount, who = spec[:3]
        fee = spec[3] if len(spec) > 3 else 0
        desc = spec[4] if len(spec) > 4 else who
        out.append(StatementRow(when, round(amount * 100), round(fee * 100), who, desc, {}, ""))
    return with_line_keys(account.code, out)


def op(op_id, account, when, amount, typ="expense", category=None, person_id=None, merchant=None,
       source="manual", line=None) -> OpRef:
    return OpRef(op_id, when, account.id, round(amount * 100), typ, CATEGORY_IDS.get(category or ""),
                 person_id, merchant, source, line)


def event(event_id, person_id, kind, day, amount, linked=False) -> DebtEventRef:
    return DebtEventRef(event_id, person_id, kind, f"2026-{day}", round(amount * 100), linked)


def income(income_id, title, category, amount, start, end) -> ExpectedIncomeRef:
    return ExpectedIncomeRef(income_id, title, CATEGORY_IDS[category], round(amount * 100),
                             f"2026-{start}", f"2026-{end}")


def context(account=CREDIT, **kw) -> ImportContext:
    values = dict(account=account, accounts=ACCOUNTS, people=PEOPLE, anonymous_counterparties=ANON,
                  rules=rules(), existing_ops=[], existing_line_keys=set(), debt_events=[],
                  expected_incomes=[], category_ids=CATEGORY_IDS)
    values.update(kw)
    return ImportContext(**values)


def cat(code: str) -> int:
    return CATEGORY_IDS[code]
