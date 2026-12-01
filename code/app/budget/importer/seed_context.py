"""ImportContext без базы: из docs/fixtures/seed. Для команды import-statement (--dry-run) и тестов.

В приложении контекст из базы собирает ядро; этот модуль ничего не пишет.
"""
from __future__ import annotations

import json
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path

from . import codes as C
from .accounts import statement_format
from .base import (AccountRef, DebtEventRef, ExpectedIncomeRef, ImportContext, ImportPlan, OpRef, PersonRef,
                   PlannedLine, RuleDraft, RuleRef)
from .common import is_anonymous, norm_alias, principal
from .rules_seed import seed_rules

SEED_DIR = Path(__file__).resolve().parents[4] / "docs" / "fixtures" / "seed"


def _read(seed_dir: Path, name: str):
    return json.loads((seed_dir / f"{name}.json").read_text(encoding="utf-8"))


class SeedStore:
    """Состояние «в памяти»: то, что у ядра лежит в базе. fresh=True — как будто выписки
    ещё не загружали: нет операций и ключей строк, события долга не привязаны."""

    def __init__(self, seed_dir: Path = SEED_DIR, *, fresh: bool = False):
        self.account_rows = [{**a, "id": a.get("id", a["sort"])} for a in _read(seed_dir, "accounts")]
        self.accounts = [
            AccountRef(a["id"], a["code"], a["kind"], a["currency"], a["transfer_fee_bp"], statement_format(a))
            for a in self.account_rows
        ]
        self.category_ids = self._categories(_read(seed_dir, "categories"))
        self.settings = _read(seed_dir, "settings")
        events = _read(seed_dir, "debt_events")
        operations = [] if fresh else [o for o in _read(seed_dir, "operations") if not o.get("deleted_at")]
        linked = {o["debt_event_id"] for o in operations if o.get("debt_event_id")}
        self.debt_events = [
            DebtEventRef(e["id"], e["person_id"], e["kind"], e["date"], e["amount"], e["id"] in linked)
            for e in events
        ]
        balance: dict[int, int] = {}
        for e in events:
            sign = {"lent": 1, "repaid": -1, "forgiven": -1}.get(e["kind"], 0)
            balance[e["person_id"]] = balance.get(e["person_id"], 0) + sign * e["amount"]
        anonymous = self.settings["anonymous_counterparties"]
        self.people = [
            PersonRef(
                p["id"], p["display_name"], p["full_name"],
                tuple(sorted({norm_alias(a) for a in p["aliases"] if not is_anonymous(a, anonymous)})),
                max(balance.get(p["id"], 0), 0),
            )
            for p in _read(seed_dir, "people")
        ]
        self.rules = self._rules(seed_rules(self.account_rows))
        rate_e4 = self.settings["fallback_rate_e4"]
        self.expected_incomes = [
            ExpectedIncomeRef(x["id"], x["title"], self.category_ids.get(f"income.{x['source']}"),
                              x["amount"] if x["currency"] == "KGS" else (x["amount"] * rate_e4 + 5_000) // 10_000,
                              x["window_from"], x["window_to"])
            for x in _read(seed_dir, "expected_incomes") if x["status"] == "expected"
        ]
        self.ops = [
            OpRef(o["id"], o["ts"], o["account_id"], o["amount"], o["type"],
                  self.category_ids.get(o.get("category_code") or ""), o["person_id"], o["merchant"],
                  o["source"], o["id"] if o.get("line_key") else None)
            for o in operations
        ]
        self.line_keys = {o["line_key"] for o in operations if o.get("line_key")}
        self._next_id = max((o.id for o in self.ops), default=0) + 1

    @staticmethod
    def _categories(groups: list[dict]) -> dict[str, int]:
        ids = {c["code"]: c["id"] for g in groups for c in g["categories"]}
        # добавки мозга к дереву: пока их нет в seed, даём временные номера
        extra = max(ids.values(), default=0)
        for code in (C.TRAVEL, C.DOCTORS, C.UNSORTED):
            if code not in ids:
                extra += 1
                ids[code] = extra
        return ids

    def _rules(self, drafts: list[RuleDraft]) -> list[RuleRef]:
        people = {n: p.id for p in self.people for n in (p.full_name, p.display_name) if n}
        accounts = {a.code: a.id for a in self.accounts}
        return [
            RuleRef(n, d.priority, d.field, d.pattern, accounts.get(d.account_code) if d.account_code else None,
                    d.direction, d.amount_min, d.amount_max, d.ts_from, d.ts_to, d.set_type,
                    self.category_ids.get(d.set_category_code or ""), people.get(d.set_person_full_name or ""),
                    d.set_comment)
            for n, d in enumerate(drafts, 1)
        ]

    def account(self, code: str) -> AccountRef:
        return next(a for a in self.accounts if a.code == code)

    def context(self, account_code: str, period_from: str, period_to: str) -> ImportContext:
        lo, hi = date.fromisoformat(period_from), date.fromisoformat(period_to)

        def within(day: str, before: int, after: int) -> bool:
            return lo - timedelta(days=before) <= date.fromisoformat(day) <= hi + timedelta(days=after)

        return ImportContext(
            account=self.account(account_code),
            accounts=self.accounts,
            people=self.people,
            anonymous_counterparties=self.settings["anonymous_counterparties"],
            rules=self.rules,
            existing_ops=[o for o in self.ops if within(o.ts[:10], 3, 3)],
            existing_line_keys=set(self.line_keys),
            debt_events=[e for e in self.debt_events if within(e.date, 60, 7)],
            expected_incomes=self.expected_incomes,
            category_ids=self.category_ids,
        )

    def apply(self, plan: ImportPlan) -> None:
        """Запомнить результат плана, чтобы следующий файл видел эти операции (только в памяти)."""
        account = self.account(plan.info.account_code)
        linked = set()
        for line in plan.lines:
            if line.decision == "duplicate":
                continue
            self.line_keys.add(line.row.line_key)
            if line.proposal.debt_event_id:
                linked.add(line.proposal.debt_event_id)
            if line.decision == "merge":
                self.ops = [replace(o, statement_line_id=o.id) if o.id == line.merge_with else o for o in self.ops]
                continue
            for amount, typ, category_id in operations_of(line, self.category_ids):
                self.ops.append(OpRef(self._next_id, line.row.ts, account.id, amount, typ, category_id,
                                      line.proposal.person_id, line.row.counterparty, "import", self._next_id))
                self._next_id += 1
        self.debt_events = [replace(e, has_operations=True) if e.id in linked else e for e in self.debt_events]


def operations_of(line: PlannedLine, category_ids: dict[str, int]) -> list[tuple[int, str, int | None]]:
    """Какие операции (сумма, тип, категория) получаются из новой строки: с комиссией — две."""
    p, r = line.proposal, line.row
    if not p.is_fee_row_needed:
        return [(r.amount, p.type, p.category_id)]
    return [(principal(r), p.type, p.category_id), (-r.fee, "expense", category_ids.get("bank.fee3"))]
