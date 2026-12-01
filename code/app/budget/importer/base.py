"""Интерфейс модуля импорта выписок — contract.md §8.1 (создан C0, владелец — B2).

Модуль чистый: получает байты файла и контекст, возвращает решения. В базу пишет ядро B1
(budget.services.imports). Все суммы — int в тыйынах, время — строка ISO с +06:00.
Изменить сигнатуры — только через мозга (B1 их вызывает).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

Parser = Literal["simbank_pdf", "mbank_xls"]
Decision = Literal["new", "merge", "duplicate", "skip"]
QuestionKind = Literal["category", "person", "debt_match", "merge", "transfer"]


class UnsupportedFile(Exception):
    """Не поддерживаемый формат выписки → ядро отвечает 415 unsupported_file."""


@dataclass(frozen=True)
class ParserInfo:
    parser: Parser
    account_code: str              # код счёта пользователя; из detect — пусто, подбирает accounts.resolve
    period_from: str | None = None  # 'YYYY-MM-DD', если видно из шапки
    period_to: str | None = None
    card_tail: str | None = None    # последние 4 цифры карты, если они есть в шапке


@dataclass(frozen=True)
class StatementRow:
    ts: str                        # '2026-11-28T19:00:44+06:00'
    amount: int                    # со знаком, тыйыны
    fee: int                       # комиссия банка из выписки, >= 0
    counterparty: str              # человекочитаемо (как поле name фикстуры)
    description: str               # сырое описание (как поле desc фикстуры) — входит в line_key
    raw: dict                      # исходная строка для отладки
    line_key: str                  # §8.3: '<account_code>|<ts>|<amount>|<sha1(description)[:8]>|<n>'


@dataclass(frozen=True)
class AccountRef:
    id: int
    code: str
    kind: str
    currency: str
    transfer_fee_bp: int
    statement_format: str | None = None  # формат выписок этого счёта; None — определить по коду

    @property
    def format(self) -> str | None:
        from .accounts import statement_format
        return self.statement_format or statement_format({"code": self.code})


@dataclass(frozen=True)
class PersonRef:
    id: int
    display_name: str
    full_name: str | None
    aliases_norm: tuple[str, ...]  # нормализованные алиасы (§4.4)
    owed_to_me: int


@dataclass(frozen=True)
class OpRef:
    """Существующая операция в окне периода (для дублей и склейки)."""
    id: int
    ts: str
    account_id: int
    amount: int
    type: str
    category_id: int | None
    person_id: int | None
    merchant: str | None
    source: str                    # manual | import | bot | template | migration
    statement_line_id: int | None


@dataclass(frozen=True)
class DebtEventRef:
    id: int
    person_id: int
    kind: str                      # lent | repaid | borrowed | repaid_by_me
    date: str
    amount: int
    has_operations: bool


@dataclass(frozen=True)
class ExpectedIncomeRef:
    id: int
    source: str
    category_id: int | None
    amount_kgs: int
    window_from: str
    window_to: str


@dataclass(frozen=True)
class RuleRef:
    id: int
    priority: int
    field: str                     # counterparty | description | any
    pattern: str
    account_id: int | None
    direction: str                 # in | out | any
    amount_min: int | None
    amount_max: int | None
    ts_from: str | None
    ts_to: str | None
    set_type: str | None
    set_category_id: int | None
    set_person_id: int | None
    set_comment: str | None


@dataclass
class ImportContext:
    account: AccountRef
    accounts: list[AccountRef]
    people: list[PersonRef]
    anonymous_counterparties: list[str]
    rules: list[RuleRef]
    existing_ops: list[OpRef]                 # счёт импорта и свои счета, период ±3 дня
    existing_line_keys: set[str]
    debt_events: list[DebtEventRef]           # за период −60/+7 дней
    expected_incomes: list[ExpectedIncomeRef]
    category_ids: dict[str, int]              # code → id
    category_names: dict[int, str] = field(default_factory=dict)  # названия пользователя: они главнее наших
    income_category_ids: frozenset[int] = frozenset()  # категории доходов (по виду группы, не по коду)


@dataclass
class Proposal:
    type: str | None
    category_id: int | None = None
    person_id: int | None = None
    comment: str | None = None
    rule_id: int | None = None
    debt_event_id: int | None = None
    expected_income_id: int | None = None
    is_fee_row_needed: bool = False           # добавить строку комиссии (кредитка → человек)


@dataclass
class Option:
    code: str                                 # 'cat:<id>' | 'person:<id>' | 'merge:<op_id>' | 'debt:<event_id>' | 'transfer' | 'new' | 'skip'
    label: str


@dataclass
class Question:
    kind: QuestionKind
    text: str
    options: list[Option]


@dataclass
class PlannedLine:
    row: StatementRow
    decision: Decision
    proposal: Proposal
    merge_with: int | None = None             # operation_id
    question: Question | None = None


@dataclass
class ImportPlan:
    info: ParserInfo
    lines: list[PlannedLine] = field(default_factory=list)


@dataclass
class OperationSnapshot:
    id: int
    account_id: int
    amount: int
    type: str
    category_id: int | None
    person_id: int | None
    counterparty: str | None
    rule_id: int | None
    source: str
    ts: str | None = None          # нужно обучению, если у контрагента есть правило по времени


@dataclass
class Correction:
    type: str | None = None
    category_id: int | None = None
    person_id: int | None = None


@dataclass
class RuleDraft:
    priority: int
    field: str
    pattern: str
    direction: str = "any"
    account_code: str | None = None
    amount_min: int | None = None
    amount_max: int | None = None
    ts_from: str | None = None
    ts_to: str | None = None
    set_type: str | None = None
    set_category_code: str | None = None
    set_person_full_name: str | None = None
    set_comment: str | None = None
    origin: str = "learned"                   # classify | override | learned | manual


@dataclass
class AliasDraft:
    person_id: int
    alias: str
    source: str = "learned"


# ------------------------------------------------------------------ функции (реализует B2)
# Реализация — в соседних модулях; импорт внутри функций, чтобы не было круговой зависимости.
def detect(file_name: str, data: bytes) -> ParserInfo:
    """Определить банк и счёт по файлу (§8.2). Не узнал → UnsupportedFile."""
    from .detect import detect as impl
    return impl(file_name, data)


def parse(data: bytes, info: ParserInfo) -> list[StatementRow]:
    """Разобрать выписку в строки с line_key (§8.1, §8.3)."""
    from .detect import parse as impl
    return impl(data, info)


def plan_import(rows: list[StatementRow], ctx: ImportContext) -> ImportPlan:
    """Дубли, склейка с ручными, разметка, вопросы только по непонятному (§8.4)."""
    from .matcher import plan_import as impl
    return impl(rows, ctx)


def learn_from_correction(op: OperationSnapshot, new: Correction, ctx: ImportContext) -> RuleDraft | AliasDraft | None:
    """Что запомнить из исправления владельца (§8.5)."""
    from .learn import learn_from_correction as impl
    return impl(op, new, ctx)


def seed_rules(accounts: list[dict] = ()) -> list[RuleDraft]:
    """Правила из classify.py и overrides.json для переноса (§7.1 п.8)."""
    from .rules_seed import seed_rules as impl
    return impl(accounts)
