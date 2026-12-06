"""Поток T, волна 2, часть FP: «Перевод с денежным конвертом» — подарок на день рождения (расход, человек из
описания), MTravel — категорию спрашиваем каждый раз (решения владельца 2026-12-06, T4-10, T4-15)."""
from budget.importer.base import plan_import
from budget.importer.common import envelope_name

from .factory import CREDIT, MBANK, PEOPLE, cat, context, person, rows, ts

DESC = "Перевод с денежным конвертом. 996700000000 / Арман Т. / С днём рождения!"


def test_envelope_name_from_description():
    assert envelope_name(DESC) == "Арман Т."
    assert envelope_name("Куликовский") is None


def test_envelope_is_a_gift_expense_not_own_transfer():
    plan = plan_import(rows(MBANK, (ts("08-14"), -2000, "Перевод с денежным конвертом", 0, DESC)),
                       context(account=MBANK))
    line = plan.lines[0]
    assert line.proposal.type == "expense" and line.proposal.category_id == cat("food.treats")
    assert line.question is None or line.question.kind != "own_transfer"


def test_envelope_binds_person_only_by_exact_alias_and_never_creates_people():
    row = (ts("08-14"), -2000, "Перевод с денежным конвертом", 0, DESC)
    only_initial = [*PEOPLE, person(10, "Токтогулов Арман", ["Токтогулов Арман"])]      # по первой букве фамилии не угадываем
    line = plan_import(rows(MBANK, row), context(account=MBANK, people=only_initial)).lines[0]
    assert line.proposal.person_id is None and line.proposal.type == "expense"
    assert "Арман Т." in line.proposal.comment                                        # имя из описания — в комментарий
    assert line.question is None
    exact = [*PEOPLE, person(10, "Токтогулов Арман", ["Арман Т."])]                    # точный алиас — привязка
    line = plan_import(rows(MBANK, row), context(account=MBANK, people=exact)).lines[0]
    assert line.proposal.person_id == 10 and line.proposal.category_id == cat("food.treats")


def test_incoming_envelope_is_inflow_from_people():
    plan = plan_import(rows(MBANK, (ts("10-01"), 3000, "Перевод с денежным конвертом", 0,
                                    "Перевод с денежным конвертом. 996700000001 / Бакыт С. / поздравляю")),
                       context(account=MBANK))
    line = plan.lines[0]
    assert line.proposal.type == "inflow" and line.proposal.category_id is None
    assert "подарок" in line.proposal.comment


def test_mtravel_always_asks_the_category():
    plan = plan_import(rows(CREDIT, (ts("11-01"), -54000, "MTravel")), context())
    line = plan.lines[0]
    assert line.proposal.category_id == cat("other.unsorted")
    assert line.question and line.question.kind == "category"
    codes = [o.code for o in line.question.options]
    assert f"cat:{cat('travel.trips')}" in codes or any(c.startswith("cat:") for c in codes)
    assert "new" in codes                                                         # «Разберу потом»
    future = plan_import(rows(CREDIT, (ts("12-20"), -54000, "MTravel авиабилет")), context())
    assert future.lines[0].question and future.lines[0].question.kind == "category"
