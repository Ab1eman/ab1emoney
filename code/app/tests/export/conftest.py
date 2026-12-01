"""Фикстуры выгрузки: маленькая база из ВЫДУМАННЫХ данных (личные в тесты и %TEMP% не попадают)."""
from __future__ import annotations

from datetime import datetime

import pytest

from budget import timeutil
from budget.db import Database

NOW = "2026-12-01T09:00:00+06:00"
CARD = "4169580000007128"
PHONE = "+996700123456"


@pytest.fixture(autouse=True)
def frozen_clock():
    timeutil.set_clock(lambda: datetime.fromisoformat(NOW))
    yield
    timeutil.set_clock(None)


@pytest.fixture
def empty_db(tmp_path) -> Database:
    database = Database(tmp_path / "budget.sqlite")
    database.init()
    return database


@pytest.fixture
def db(empty_db) -> Database:
    stamp = dict(created_at=NOW, updated_at=NOW)
    with empty_db.write() as conn:
        def ins(table: str, **row) -> None:
            conn.execute(f"INSERT INTO {table} ({','.join(row)}) VALUES ({','.join('?' * len(row))})",
                         list(row.values()))

        for ident, code, name, kind, currency in ((1, "card", "Карта *1111", "debit_card", "KGS"),
                                                  (2, "usd_wallet", "Долларовый счёт", "crypto", "USD"),
                                                  (3, "credit", "Кредитка *2222", "credit_card", "KGS")):
            ins("accounts", id=ident, code=code, name=name, kind=kind, currency=currency, sort=ident, **stamp)
        for account, balance in ((1, 500000), (2, 52000), (3, -120000)):
            ins("account_snapshots", account_id=account, ts=NOW, balance=balance, source="manual", created_at=NOW)
        ins("category_groups", id=1, code="food", name="Еда", kind="expense", sort=1)
        ins("category_groups", id=2, code="partner", name="Особая", kind="expense", in_avg=0, sort=2)
        ins("category_groups", id=3, code="income", name="Доходы", kind="income", sort=3)
        for ident, group, code, name in ((1, 1, "food.coffee", "Кофе"), (2, 1, "food.shop", "Продукты"),
                                         (3, 2, "special.rent", "Квартира"), (4, 3, "income.salary", "Зарплата")):
            ins("categories", id=ident, group_id=group, code=code, name=name, sort=ident)
        ins("people", id=1, display_name="Тест", full_name="Тестов Тест", **stamp)
        ins("people", id=2, display_name="Пример", full_name=None, **stamp)

        def op(ident, ts, account, amount, kind, category=None, **extra):
            currency = "USD" if account == 2 else "KGS"
            rate = 873000 if account == 2 else 10000
            ins("operations", id=ident, client_id=f"t:{ident}", ts=ts + "+06:00", account_id=account, amount=amount,
                currency=currency, rate_e4=rate, amount_kgs=amount * rate // 10000, type=kind, category_id=category,
                source="manual", **extra, **stamp)

        op(1, "2026-10-05T12:00:00", 1, -29050, "expense", 1, merchant="=HYPERLINK(\"http://x\")")
        op(2, "2026-10-12T10:00:00", 1, 8000000, "income", 4, merchant="Работа")
        op(3, "2026-11-03T20:00:00", 1, -150000, "expense", 2, merchant=f"Перевод на {CARD}",
           comment=f"звонить {PHONE}, долг 10 000")
        op(4, "2026-11-05T11:00:00", 2, 50000, "income", 4, merchant="Заказчик")
        op(5, "2026-11-20T11:00:00", 1, -1000000, "expense", 3, merchant="Хозяйка")

        for ident, person, kind, day, amount in ((1, 1, "lent", "2026-10-01", 500000),
                                                 (2, 1, "repaid", "2026-10-20", 100000),
                                                 (3, 1, "forgiven", "2026-11-02", 150000),
                                                 (4, 2, "lent", "2026-11-10", 70000),
                                                 (5, 2, "borrowed", "2026-11-11", 30000)):
            ins("debt_events", id=ident, client_id=f"d:{ident}", person_id=person, kind=kind, date=day,
                amount=amount, source="manual", **stamp)
        ins("promises", person_id=1, text="вернёт с зарплатой", trigger="soon", created_at=NOW)
        ins("income_plans", source="job", title="Работа — зарплата", amount=8000000, currency="KGS", day_from=10,
            day_to=14, recurrence="monthly", category_id=4, account_id=1)
        ins("obligations", title="Подписка", kind="monthly", amount=10000, currency="USD", day_of_month=19, **stamp)
        ins("obligations", title="Домен", kind="yearly", amount=91800, currency="KGS", day_of_month=26,
            month_of_year=10, **stamp)
        ins("rates", date="2026-12-01", currency="USD", rate_e4=873000, source="nbkr", fetched_at=NOW)
    return empty_db
