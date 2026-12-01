"""Обучение у контрагента с правилом по времени («Азия»: пн–пт 9–19 — перекус, иначе продукты).

B2 учит такое правило, только если ядро передало время операции в OperationSnapshot.ts:
без него обучение молча ничего не запоминает.
"""
from __future__ import annotations

from collections import defaultdict

from budget.importer import base
from budget.importer.timewindow import WORK_HOURS
from budget.services import imports, rules

API = "/api/v1"
MARKER = "(?#when days=12345 time=09:00-19:00)"


def _add_asia_rules(db) -> None:
    """Оба правила про «Азию» из модуля импорта: по времени → кофе, общее → продукты."""
    with db.write() as conn:
        for draft in base.seed_rules():
            if "Азия" in draft.pattern:
                rules.save_draft(conn, draft, "migration")


def _asia_purchases(db) -> tuple[str, list[dict], list[dict]]:
    """Самое частое написание «Азии», у которого есть покупки и в рабочие часы, и вне их."""
    with db.read() as conn:
        found = [dict(r) for r in conn.execute(
            "SELECT o.id, o.ts, o.version, o.category_id, o.statement_line_id, s.counterparty FROM v_ops o "
            "JOIN statement_lines s ON s.id=o.statement_line_id WHERE o.type='expense' "
            "AND o.category_code='food.groceries' AND (s.counterparty LIKE '%Азия%' "
            "OR s.counterparty LIKE '%Aziya%' OR s.counterparty LIKE '%ASIA%') ORDER BY o.ts")]
    by_name: dict[str, list[dict]] = defaultdict(list)
    for op in found:
        by_name[op["counterparty"]].append(op)
    for name, ops in sorted(by_name.items(), key=lambda x: (-len(x[1]), x[0])):
        work = [o for o in ops if WORK_HOURS.allows(o["ts"])]
        off = [o for o in ops if not WORK_HOURS.allows(o["ts"])]
        if len(work) > 1 and off:
            return name, work, off
    raise AssertionError("в seed нет «Азии» и в рабочие часы, и вне их")


def _category(client, op_id: int) -> str:
    return client.get(f"{API}/operations/{op_id}").json()["category_code"]


def test_weekday_daytime_correction_learns_a_timed_rule(client, db, ids):
    _add_asia_rules(db)
    name, work, off = _asia_purchases(db)
    target = work[0]
    out = client.patch(f"{API}/operations/{target['id']}",
                       json={"version": target["version"], "category_id": ids.cat["food.coffee"]}).json()
    rule = out["rule_created"]
    assert rule, "ядро не передало время операции — обучение ничего не запомнило"
    assert rule["origin"] == "learned" and rule["pattern"].startswith(MARKER + "^"), rule["pattern"]
    assert rule["set_category_id"] == ids.cat["food.coffee"]

    applied = client.post(f"{API}/rules/{rule['id']}/apply").json()
    painted = set(applied["operation_ids"])
    assert {o["id"] for o in work[1:]} <= painted                    # будни днём перекрашены
    assert not painted & {o["id"] for o in off}                      # вечер и выходные не тронуты
    assert all(_category(client, o["id"]) == "food.groceries" for o in off)


def test_evening_correction_learns_the_opposite_window(client, db, ids):
    _add_asia_rules(db)
    _, work, off = _asia_purchases(db)
    target = off[0]
    out = client.patch(f"{API}/operations/{target['id']}",
                       json={"version": target["version"], "category_id": ids.cat["food.cafe"]}).json()
    assert out["rule_created"]["pattern"].startswith("(?#when not days=12345 time=09:00-19:00)^")
    painted = set(client.post(f"{API}/rules/{out['rule_created']['id']}/apply").json()["operation_ids"])
    assert not painted & {o["id"] for o in work}                     # рабочие часы не тронуты


def test_import_answer_also_passes_the_time_to_learning(db, ids):
    """Второй путь обучения — ответ на вопрос импорта (services/imports.py)."""
    _add_asia_rules(db)
    name, work, _ = _asia_purchases(db)
    with db.write() as conn:
        line = dict(conn.execute("SELECT * FROM statement_lines WHERE id=?",
                                 (work[0]["statement_line_id"],)).fetchone())
        original = {"type": "expense", "category_id": ids.cat["food.groceries"], "person_id": None, "rule_id": None}
        extra = {"original": original, "proposal": dict(original, category_id=ids.cat["food.coffee"])}
        saved = imports._learn(conn, {"account_id": line["account_id"]}, line, extra, "web")
        assert saved == "rule"
        pattern = conn.execute("SELECT pattern FROM rules WHERE origin='learned'").fetchone()[0]
    assert pattern.startswith(MARKER + "^")
