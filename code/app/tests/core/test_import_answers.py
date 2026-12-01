"""Ответы на вопросы импорта: как они меняют предложенную операцию (договорённости с B2)."""
from __future__ import annotations

import pytest

from budget.services import imports


def _line(amount, fee=0):
    return {"amount": amount, "fee": fee, "decision": "new", "account_id": 1}


def _extra():
    return {"proposal": {"type": "expense", "category_id": 39, "person_id": None, "is_fee_row_needed": True}}


def test_category_question_person_option_means_loan(db):
    extra = _extra()
    with db.read() as conn:
        imports._apply_choice(conn, _line(-618000, 18000), extra, {"choice": "person:1"}, "category")
    assert extra["proposal"]["type"] == "loan_out" and extra["proposal"]["person_id"] == 1
    assert extra["proposal"]["category_id"] is None


def test_person_question_incoming_from_debtor_is_repayment(db):
    extra = {"proposal": {"type": "inflow", "category_id": None, "person_id": None}}
    with db.read() as conn:
        debtor = conn.execute("SELECT person_id FROM v_person_debt ORDER BY owed_to_me DESC LIMIT 1").fetchone()[0]
        imports._apply_choice(conn, _line(500000), extra, {"choice": f"person:{debtor}"}, "person")
    assert extra["proposal"]["type"] == "loan_back"


@pytest.mark.parametrize("amount,fee,event,needed", [
    (-309000, 9000, 309000, False),     # в журнале вся сумма списания
    (-309050, 9000, 309000, False),     # расхождение меньше сома
    (-309000, 9000, 300000, True),      # в журнале без 3% — комиссия отдельной строкой
    (-300000, 0, 300000, False),        # комиссии не было
    (500000, 15000, 500000, False),     # возврат
])
def test_fee_row_for_loan_from_journal(amount, fee, event, needed):
    assert imports._fee_needed(_line(amount, fee), event) is needed
