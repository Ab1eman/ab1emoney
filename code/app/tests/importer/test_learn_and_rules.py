"""Обучение на исправлениях (§8.5) и стартовые правила."""
import json
import re
import pytest

from budget.importer.base import Correction, OperationSnapshot, RuleRef, learn_from_correction, seed_rules
from budget.importer.matcher import rule_matches
from budget.importer.rules_seed import OVERRIDES_PATH, override_rules
from budget.importer.seed_context import SEED_DIR as SEED

from .factory import CREDIT, IVAN, PETR, cat, context, ts


def snapshot(counterparty, amount=-500, typ="expense", category="food.treats", person_id=None):
    return OperationSnapshot(1, CREDIT.id, amount, typ, cat(category) if category else None, person_id,
                             counterparty, None, "import")


def test_anonymous_counterparty_teaches_nothing():
    for name in ("ElQR", "CASH IN", "416958****7128", "Demir Bank"):
        assert learn_from_correction(snapshot(name), Correction(category_id=cat("food.cafe")), context()) is None


def test_no_change_teaches_nothing():
    assert learn_from_correction(snapshot("Кафе X"), Correction(category_id=cat("food.treats")), context()) is None


def test_category_change_becomes_learned_rule():
    draft = learn_from_correction(snapshot("Tech coffee (центр)"), Correction(category_id=cat("food.coffee")), context())
    assert (draft.origin, draft.priority, draft.field, draft.direction) == ("learned", 10, "counterparty", "out")
    assert draft.pattern == "^" + re.escape("Tech coffee (центр)") + "$"
    assert (draft.set_type, draft.set_category_code) == ("expense", "food.coffee")
    assert re.search(draft.pattern, "Tech coffee (центр)") and not re.search(draft.pattern, "Tech coffee 2")


def test_person_change_becomes_alias():
    draft = learn_from_correction(snapshot("Петруха П."), Correction(person_id=PETR), context())
    assert (draft.person_id, draft.alias, draft.source) == (PETR, "Петруха П.", "learned")


def test_taken_alias_is_not_stolen():
    assert learn_from_correction(snapshot("Иван Т."), Correction(person_id=PETR), context()) is None


def test_debt_type_never_becomes_rule():
    draft = learn_from_correction(snapshot("Петруха П."), Correction(type="loan_out", person_id=PETR), context())
    assert draft.alias == "Петруха П."
    assert learn_from_correction(snapshot("Кто-то Н."), Correction(type="loan_out"), context()) is None


def test_type_change_to_transfer_drops_category():
    draft = learn_from_correction(snapshot("Мой кошелёк"), Correction(type="transfer"), context())
    assert (draft.set_type, draft.set_category_code) == ("transfer", None)


def test_category_and_person_for_shop_stay_in_rule():
    draft = learn_from_correction(snapshot("Pizza House"),
                                  Correction(category_id=cat("food.cafe"), person_id=IVAN), context())
    assert draft.set_person_full_name == "Тестов Иван" and draft.set_category_code == "food.cafe"


def test_learned_rule_wins_over_classify_rule():
    from budget.importer.base import plan_import

    from .factory import rows

    ctx = context()
    ctx.rules = [*ctx.rules, RuleRef(5000, 10, "counterparty", "^Гипермаркет$", None, "out", None, None, None, None,
                                     "expense", cat("family.parents"), None, None)]
    plan = plan_import(rows(CREDIT, (ts("11-01"), -120, "Гипермаркет")), ctx)
    assert plan.lines[0].proposal.category_id == cat("family.parents")
    assert plan.lines[0].proposal.rule_id == 5000


def test_seed_rules_are_valid_and_ordered():
    if not (SEED / "categories.json").is_file():
        pytest.skip("нет seed категорий (личные данные владельца, не в git)")
    drafts = seed_rules()
    known = {c["code"] for g in json.loads((SEED / "categories.json").read_text(encoding="utf-8"))
             for c in g["categories"]}
    for d in drafts:
        re.compile(d.pattern)
        assert d.set_category_code is None or d.set_category_code in known, d.pattern
        assert d.origin in ("classify", "override")
    classify = [d.priority for d in drafts if d.origin == "classify"]
    assert classify == list(range(100, 100 + len(classify)))
    assert all(d.priority == 20 and d.ts_from and d.ts_to for d in drafts if d.origin == "override")


def test_every_override_becomes_a_rule():
    if not OVERRIDES_PATH.is_file():
        return
    expected = len(json.loads(OVERRIDES_PATH.read_text(encoding="utf-8")))
    assert len(override_rules()) == expected
    assert sum(d.origin == "override" for d in seed_rules()) == expected


def test_rule_matches_conditions_and_bad_regex():
    base = RuleRef(1, 100, "any", "Steam", 1, "out", 100, 500, ts("11-01", "00:00:00"), ts("11-30", "23:59:59"),
                   "expense", None, None, None)
    ok = dict(counterparty="Steam", description="x", amount=-200, account_id=1, ts=ts("11-05"))
    assert rule_matches(base, **ok)
    for change in (dict(amount=200), dict(amount=-50), dict(amount=-600), dict(account_id=2), dict(ts=ts("12-01"))):
        assert not rule_matches(base, **{**ok, **change})
    from dataclasses import replace

    assert not rule_matches(replace(base, pattern="("), **ok)
