"""Правило по дню недели и времени: «Азия» в рабочие часы и обучение поверх него."""
from dataclasses import replace

import pytest

from budget.importer.base import Correction, OperationSnapshot, RuleRef, learn_from_correction, plan_import
from budget.importer.matcher import rule_matches
from budget.importer.timewindow import WORK_HOURS, window_of

from .factory import CREDIT, MBANK, cat, context, rows, ts

# 2026-11-02 — понедельник, 11-06 — пятница, 11-07 — суббота, 11-08 — воскресенье
MONDAY_NOON = ts("11-02", "12:00:00")
SATURDAY_NOON = ts("11-07", "12:00:00")


def category_of(when, name="Азия", account=CREDIT):
    plan = plan_import(rows(account, (when, -150, name)), context(account))
    return plan.lines[0].proposal.category_id, plan.lines[0].question


@pytest.mark.parametrize("when, code", [
    (ts("11-02", "08:59:59"), "food.groceries"),
    (ts("11-02", "09:00:00"), "food.coffee"),
    (ts("11-06", "18:59:59"), "food.coffee"),
    (ts("11-06", "19:00:00"), "food.groceries"),
    (SATURDAY_NOON, "food.groceries"),
    (ts("11-08", "12:00:00"), "food.groceries"),
])
def test_asia_depends_on_weekday_and_time(when, code):
    assert category_of(when) == (cat(code), None)


@pytest.mark.parametrize("name", ["ASIA 20-2", "Aziya 5", "VTS ASIA 20-2", "Азия -85", "Азия mini"])
def test_all_asia_spellings(name):
    assert category_of(MONDAY_NOON, name, MBANK)[0] == cat("food.coffee")
    assert category_of(SATURDAY_NOON, name, MBANK)[0] == cat("food.groceries")


def test_other_shops_do_not_depend_on_time():
    assert category_of(MONDAY_NOON, "Гипермаркет")[0] == cat("food.groceries")
    assert category_of(MONDAY_NOON, "ТРЦ Азия Молл(Ф-11)", MBANK)[0] == cat("food.cafe")


def test_bank_branch_name_in_description_is_not_asia_shop():
    r = rows(MBANK, (MONDAY_NOON, -1, "gorkogo 1/2", 0, 'QR/"gorkogo 1/2" (ФИЛИАЛ "МБАНК АЗИЯ МОЛЛ")'))
    assert plan_import(r, context(MBANK)).lines[0].proposal.category_id == cat("food.cafe")


def test_marker_round_trip_and_negation():
    for window in (WORK_HOURS, WORK_HOURS.opposite()):
        assert window_of(window.marker() + "^Азия$") == window
        assert window.allows(MONDAY_NOON) != window.opposite().allows(MONDAY_NOON)
    assert window_of("^Азия$") is None


def test_broken_marker_never_matches():
    rule = RuleRef(1, 10, "any", "(?#when по будням)Азия", None, "any", None, None, None, None, "expense",
                   None, None, None)
    assert not rule_matches(rule, counterparty="Азия", description="", amount=-1, account_id=1, ts=MONDAY_NOON)


# ------------------------------------------------------------------ обучение
def correction(when, old, new, name="Азия"):
    snapshot = OperationSnapshot(1, CREDIT.id, -15000, "expense", cat(old), None, name, None, "import", when)
    return learn_from_correction(snapshot, Correction(category_id=cat(new)), context())


def learned(draft, number=900):
    return RuleRef(number, draft.priority, draft.field, draft.pattern, None, draft.direction, None, None, None, None,
                   draft.set_type, cat(draft.set_category_code), None, None)


def test_learning_inside_work_hours_changes_only_work_hours():
    draft = correction(MONDAY_NOON, "food.coffee", "food.cafe")
    assert window_of(draft.pattern) == WORK_HOURS
    ctx = context()
    ctx.rules = [*ctx.rules, learned(draft)]
    plan = plan_import(rows(CREDIT, (ts("11-09", "13:00:00"), -150, "Азия"),
                            (ts("11-14", "13:00:00"), -150, "Азия")), ctx)
    assert [l.proposal.category_id for l in plan.lines] == [cat("food.cafe"), cat("food.groceries")]


def test_learning_outside_work_hours_keeps_work_snack_rule():
    draft = correction(SATURDAY_NOON, "food.groceries", "family.parents")
    assert window_of(draft.pattern) == WORK_HOURS.opposite()
    ctx = context()
    ctx.rules = [*ctx.rules, learned(draft)]
    plan = plan_import(rows(CREDIT, (ts("11-09", "13:00:00"), -150, "Азия"),
                            (ts("11-14", "13:00:00"), -150, "Азия")), ctx)
    assert [l.proposal.category_id for l in plan.lines] == [cat("food.coffee"), cat("family.parents")]


def test_second_correction_uses_base_window_after_negated_rule():
    ctx = context()
    ctx.rules = [*ctx.rules, learned(correction(SATURDAY_NOON, "food.groceries", "family.parents"))]
    snapshot = OperationSnapshot(1, CREDIT.id, -15000, "expense", cat("food.coffee"), None, "Азия", None, "import",
                                 MONDAY_NOON)
    draft = learn_from_correction(snapshot, Correction(category_id=cat("food.cafe")), ctx)
    assert window_of(draft.pattern) == WORK_HOURS


def test_without_operation_time_nothing_is_learned_for_timed_shop():
    assert correction(None, "food.coffee", "food.cafe") is None


def test_shop_without_time_rule_learns_plain_pattern():
    draft = correction(None, "food.groceries", "food.cafe", name="Зоосфера")
    assert window_of(draft.pattern) is None
    assert replace(learned(draft), id=1).pattern == "^Зоосфера$"
