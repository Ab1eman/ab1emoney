"""Модели запросов и ответов API v1 — машиночитаемая часть контракта (общий файл, создан C0).

Владелец после волны 0 — B1. B2, B3, B4, B5 только читают; изменения — через мозга,
вместе с docs/contract.md и docs/examples/. Каждый пример в docs/examples/*.json
проверяется против этих моделей скриптом docs/fixtures/validate.py.

Правила (подробно — contract.md §5.1):
* Деньги — int в минорных единицах валюты (тыйыны / центы). 29 870 сом = 2987000.
* Курс — rate_e4 (87,3 → 873000).
* Время — ISO 8601 с +06:00; дата 'YYYY-MM-DD'; месяц 'YYYY-MM'. Здесь — str с шаблоном,
  чтобы JSON-примеры совпадали с проводом байт в байт.
* Входные модели запрещают лишние поля (extra='forbid'): опечатка в имени поля = 422.
* PATCH-модели: все поля необязательны, кроме version.
"""
from __future__ import annotations

from typing import Annotated, Generic, Literal, TypeVar

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, SecretStr

from budget.enums import (
    AccountKind, AuthMode, CalendarKind, Currency, DebtKind, HintCode, HintLevel, ImportDecision,
    IncomeStatus, LimitState, ObligationKind, OpSource, OpStatus, OpType, PromiseStatus,
    PromiseTrigger, PurchaseStatus, QuestionKind, Relation, ReliabilityLabel,
)

Money = int  # минорные единицы (тыйыны для KGS, центы для USD)
RateE4 = Annotated[int, Field(gt=0)]
TS = Annotated[str, Field(pattern=r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?\+06:00$")]


def _to_bishkek(value: str) -> str:
    """T1-8 (контракт §4.1): время с другим поясом (…Z, +05:00) переводится в +06:00."""
    from budget import timeutil

    try:
        return timeutil.normalize_ts(value)
    except ValueError as exc:
        raise ValueError("нет такой даты") from exc


# Время во входных моделях: любой пояс, в ядро приходит уже в +06:00
TSIn = Annotated[str, Field(pattern=r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:\d{2})$"),
                 AfterValidator(_to_bishkek)]
Date = Annotated[str, Field(pattern=r"^\d{4}-\d{2}-\d{2}$")]
Month = Annotated[str, Field(pattern=r"^\d{4}-\d{2}$")]
ClientId = Annotated[str, Field(min_length=8, max_length=80)]

T = TypeVar("T")


class In(BaseModel):
    """База входных моделей: лишние поля запрещены."""
    model_config = ConfigDict(extra="forbid")


class Out(BaseModel):
    """База ответов: лишние поля запрещены, чтобы примеры не расползались с моделью."""
    model_config = ConfigDict(extra="forbid")


# ------------------------------------------------------------------ общее
class ErrorBody(Out):
    code: str                      # budget.errors.ErrorCode
    message: str
    details: dict = {}


class ErrorResponse(Out):
    error: ErrorBody


class Page(Out, Generic[T]):
    items: list[T]
    next_cursor: str | None = None   # непрозрачная строка; None = больше нет
    total: int | None = None         # всего по фильтру (если дёшево посчитать)


class Ref(Out):
    entity: str                      # 'operation', 'person', 'obligation', 'expected_income', 'promise', 'purchase', 'limit'
    id: int


class IncomeRef(Ref):
    """Ссылка предупреждения `income_maybe_received` (заявка FU): ожидание + уже записанная операция дохода,
    которую можно привязать `POST /incomes/{id}/receive {operation_id}` без второй записи."""
    operation_id: int
    day: str


class Warning_(Out):
    code: str                        # HintCode или 'fee_applied', 'rate_fallback', 'amount_unknown'
    text: str
    ref: Ref | IncomeRef | None = None


class HealthOut(Out):
    status: Literal["ok"]
    version: str
    time: TS
    db: Literal["ok", "missing", "error"]


class MeOut(Out):
    """GET /me (docs/accounts.md §2.5): кто вошёл и какие бюджеты ему видны. Переключатель бюджета — из budgets."""
    auth_mode: AuthMode
    user: dict                       # {"id", "name", "email": str|None, "tg_user_id": int|None, "is_admin": bool}
    budgets: list["MeBudgetOut"] = []
    current_budget: str | None = None   # public_id: X-Budget-Id или бюджет по умолчанию


# ------------------------------------------------------------------ аккаунты (docs/accounts.md)
BudgetPublicId = Annotated[str, Field(pattern=r"^b[a-z2-7]{12}$")]
BudgetRole = Literal["owner", "viewer", "admin_view"]


class MeBudgetOut(Out):
    id: BudgetPublicId               # он же X-Budget-Id
    name: str
    role: BudgetRole
    is_default: bool
    status: Literal["ok", "migration_failed", "archived"] = "ok"
    owner_name: str | None = None    # имя владельца бюджета — из users.name на каждый запрос (B7), своей копии нигде нет


MeOut.model_rebuild()


class MePatch(In):
    name: Annotated[str, Field(min_length=1, max_length=60)]


class LinkOut(Out):
    """POST /me/link: одноразовая ссылка привязать к себе второй способ входа. Показывается один раз."""
    links: dict                      # {"telegram": "https://t.me/<бот>?start=inv_<токен>" | None, "web": "…/join/<токен>"}
    expires_at: TS
    shown_once: Literal[True] = True


class JoinIn(In):
    token: Annotated[str, Field(min_length=20, max_length=80)]


class JoinPreviewOut(Out):
    """GET /join/{token}: что даёт приглашение — до принятия. Недействительная ссылка → 404 entity=invite."""
    label: str
    kind: Literal["new_user", "viewer", "link"]
    invited_by: str                  # имя пригласившего
    grant_budget: str | None         # название бюджета, который откроется на просмотр
    expires_at: TS


class SetupIn(In):
    code: Annotated[str, Field(min_length=6, max_length=20)]
    name: Annotated[str, Field(min_length=1, max_length=60)] | None = None


class BudgetPatch(In):
    name: Annotated[str, Field(min_length=1, max_length=60)]


class InviteIn(In):
    """POST /access/invites. new_user — свой бюджет (+ просмотр grant_budget, если задан);
    viewer — человек без своего бюджета, только просмотр grant_budget."""
    label: Annotated[str, Field(min_length=1, max_length=60)]
    kind: Literal["new_user", "viewer"] = "new_user"
    grant_budget: BudgetPublicId | None = None
    expires_days: Annotated[int, Field(ge=1, le=7)] = 3
    bind: Literal["any", "tg", "email"] = "any"


class InviteOut(Out):
    id: int
    label: str
    kind: Literal["new_user", "viewer", "link"]
    grant_budget: dict | None        # {"id": public_id, "name": str}
    bind: Literal["any", "tg", "email"]
    expires_at: TS
    created_at: TS
    links: dict | None = None        # только в ответе на создание: {"telegram": str|None, "web": str}
    shown_once: bool = False


class AccessUserOut(Out):
    id: int
    name: str
    login: list[Literal["email", "tg"]]
    email: str | None
    tg_user_id: int | None
    is_admin: bool
    disabled: bool
    last_seen_at: TS | None
    created_at: TS
    budget: dict | None              # свой бюджет {"id", "name"} или None (только смотрит чужие)
    linked_at: dict = {}             # FA2/T3-R12: {вид входа: TS привязки ссылкой | None — давно, с создания}; только показ


class AccessViewerOut(Out):
    membership_id: int
    user: dict                       # {"id", "name"}
    since: TS


class AccessBudgetOut(Out):
    id: BudgetPublicId
    name: str
    status: Literal["ok", "migration_failed", "archived"]
    owner: dict | None               # {"id", "name"}
    viewers: list[AccessViewerOut]
    created_at: TS


class AccessOut(Out):
    """GET /access — «Настройки → Доступ» (только админ, §4)."""
    users: list[AccessUserOut]
    budgets: list[AccessBudgetOut]
    invites: list[InviteOut]


class MembershipIn(In):
    budget: BudgetPublicId
    user_id: int


class MembershipOut(Out):
    membership_id: int
    budget: BudgetPublicId
    user_id: int
    role: Literal["viewer"]


class AccessUserPatch(In):
    disabled: bool | None = None
    name: Annotated[str, Field(min_length=1, max_length=60)] | None = None


class AccessAuditOut(Out):
    id: int
    ts: TS
    user: dict | None                # {"id", "name"}; None — система / перенос
    channel: Literal["web", "miniapp", "bot", "migration", "system"]
    action: str
    target: str | None
    details: dict | None


class PinIn(In):
    pin: Annotated[str, Field(min_length=4, max_length=12)]


# ------------------------------------------------------------------ курсы
class RateOut(Out):
    date: Date
    currency: Currency
    rate_e4: RateE4
    source: Literal["nbkr", "manual", "fallback"]


class RatesOut(Out):
    date: Date                       # на какую дату спрашивали
    effective: RateOut               # действующий (§6.8)
    nbkr: RateOut | None
    manual: RateOut | None           # активный ручной, если есть


class ManualRateIn(In):
    date: Date                       # с какой даты действует
    currency: Literal["USD"] = "USD"
    rate_e4: RateE4


# ------------------------------------------------------------------ справочники
class AccountOut(Out):
    id: int
    code: str
    name: str
    kind: AccountKind
    currency: Currency
    credit_limit: Money | None
    transfer_fee_bp: int
    in_forecast: bool
    is_archived: bool
    sort: int
    balance: Money                   # в валюте счёта, со знаком (кредитка: −использовано)
    balance_kgs: Money               # по действующему курсу на сейчас
    balance_as_of: TS
    credit_used: Money | None        # только кредитка: использовано (>= 0)
    credit_available: Money | None   # только кредитка: лимит − использовано + свои сверху (баланс > 0)
    text_aliases: list[str]          # «как называю в тексте»: по этим словам ввод и бот узнают счёт
    version: int


class AccountIn(In):
    code: Annotated[str, Field(pattern=r"^[a-z0-9_]+$")]
    name: str
    kind: AccountKind
    currency: Currency
    credit_limit: Money | None = None
    transfer_fee_bp: int = 0
    in_forecast: bool = True
    sort: int = 0
    note: str | None = None
    text_aliases: Annotated[list[str], Field(max_length=30)] | None = None


class AccountPatch(In):
    version: int
    name: str | None = None
    credit_limit: Money | None = None
    transfer_fee_bp: int | None = None
    in_forecast: bool | None = None
    is_archived: bool | None = None
    sort: int | None = None
    note: str | None = None
    text_aliases: Annotated[list[str], Field(max_length=30)] | None = None   # [] — очистить


class SnapshotIn(In):
    """«На счёте сейчас столько» — фиксирует фактический остаток."""
    ts: TSIn | None = None             # None = сейчас
    balance: Money                   # со знаком; кредитка: −использовано
    note: str | None = None


class CategoryOut(Out):
    id: int
    code: str
    name: str
    hint: str | None
    icon: str | None                 # свой значок (имя из meta.category_icons); null — значок группы
    in_avg: bool
    sort: int
    is_archived: bool
    is_system: bool                  # на ней держится приложение: переименовать и скрыть можно, удалить нельзя


class CategoryGroupOut(Out):
    id: int
    code: str
    name: str
    kind: Literal["expense", "income"]
    color: str | None
    icon: str | None
    in_avg: bool
    sort: int
    is_archived: bool                # скрытая группа прячет и свои категории
    categories: list[CategoryOut]


Color = Annotated[str, Field(pattern=r"^#[0-9A-Fa-f]{6}$")]


class CategoryGroupIn(In):
    name: str
    kind: Literal["expense", "income"]
    color: Color | None = None
    icon: str | None = None          # имя из meta.category_icons или эмодзи
    in_avg: bool = True
    sort: int | None = None          # None — в конец


class CategoryGroupPatch(In):
    name: str | None = None
    color: Color | None = None       # null — убрать
    icon: str | None = None          # null — убрать
    in_avg: bool | None = None
    sort: int | None = None
    is_archived: bool | None = None


class TreeDeleted(Out):
    id: int
    moved_to: int | None
    moved: dict[str, int]            # сколько чего переехало: operations, rules, templates, … (только не нули)


class CategoryIn(In):
    group_id: int
    code: Annotated[str, Field(pattern=r"^[a-z0-9_]+\.[a-z0-9_]+$")] | None = None   # None — придумает ядро
    name: str
    hint: str | None = None
    in_avg: bool | None = None
    sort: int = 0
    icon: str | None = None


class CategoryPatch(In):
    group_id: int | None = None      # переезд в другую группу того же вида; код не меняется
    name: str | None = None
    hint: str | None = None
    icon: str | None = None          # null — убрать свой значок
    in_avg: bool | None = None
    sort: int | None = None
    is_archived: bool | None = None


class TypeInfo(Out):
    code: OpType
    label: str
    sign: Literal["-", "+", "±"]     # обычный знак суммы
    needs_category: bool
    needs_person: bool


class PersonShort(Out):
    id: int
    display_name: str
    relation: Relation
    photo_url: str | None
    owed_to_me: Money
    i_owe: Money


class TemplateOut(Out):
    id: int
    title: str
    type: OpType
    amount: Money | None
    currency: Currency
    account_id: int | None
    category_id: int | None
    person_id: int | None
    merchant: str | None
    comment: str | None
    sort: int
    use_count: int
    last_used_at: TS | None


class TemplateIn(In):
    title: str
    type: OpType = OpType.EXPENSE
    amount: Money | None = None
    currency: Currency = Currency.KGS
    account_id: int | None = None
    category_id: int | None = None
    person_id: int | None = None
    merchant: str | None = None
    comment: str | None = None
    sort: int = 0


class TemplateUseIn(In):
    client_id: ClientId
    amount: Money | None = None      # если в шаблоне суммы нет — обязательно
    ts: TSIn | None = None
    account_id: int | None = None
    comment: str | None = None


class SettingsOut(Out):
    default_account_id: int | None
    loan_fee_to_debt: bool           # 3% кредитки по займу добавлять к долгу (иначе — мой расход)
    avg_window_months: int           # окно средних трат, полных месяцев (3)
    avg_one_off_threshold: Money     # одиночная трата >= порога не входит в средние (1 500 000 = 15 000 сом)
    anonymous_counterparties: list[str]  # обезличенные отправители: ElQR, «Иван И.», CASH IN …
    fallback_rate_e4: RateE4         # курс, если нет ни НБКР, ни ручного (873000)
    digest: dict                     # {"enabled": bool, "period": "daily"|"weekly", "time": "21:00", "weekday": 7}
    hints_enabled: bool
    backup_keep: int                 # сколько резервных копий хранить
    overdue_days: int                # долг без обещания старше — просрочен (60)
    forecast_include_savings: bool = False  # S1: в «На руках» + отложенное на копилках до начала месяца


class SettingsPatch(In):
    default_account_id: int | None = None
    loan_fee_to_debt: bool | None = None
    avg_window_months: Annotated[int, Field(ge=1, le=12)] | None = None
    avg_one_off_threshold: Money | None = None
    anonymous_counterparties: list[str] | None = None
    fallback_rate_e4: RateE4 | None = None
    digest: dict | None = None
    hints_enabled: bool | None = None
    backup_keep: int | None = None
    overdue_days: Annotated[int, Field(ge=7, le=365)] | None = None
    forecast_include_savings: Annotated[bool, Field(strict=True)] | None = None


class SetupState(Out):
    needed: bool = False
    accounts: bool = True            # заданы остатки или уже есть записи
    bot: bool = False                # задан токен бота
    rate: bool = False               # есть курс $ (НБКР или ручной)


# ------------------------------------------------------------------ настройки Телеграма (п. 25)
class TelegramSettingsOut(Out):
    token_set: bool                  # самого токена ни один ответ не содержит
    token_changed_at: TS | None      # когда меняли из приложения
    bot_username: str | None
    status: Literal["running", "no_token", "disabled", "error"]
    status_detail: str | None        # при error — вид ошибки; при запрете сервером — пояснение
    enabled: bool
    allowed_user_ids: list[int]
    miniapp_url: str | None
    digest: dict


class TelegramSettingsPatch(In):
    enabled: bool | None = None
    allowed_user_ids: list[int] | None = None
    miniapp_url: str | None = None   # https://…; "" — убрать
    digest: dict | None = None       # то же, что settings.digest


class TelegramTokenIn(In):
    token: Annotated[SecretStr, Field(min_length=1, max_length=200)]


class MetaOut(Out):
    """Всё, что нужно клиенту для работы офлайн. Кэшируется клиентом целиком."""
    app_name: str = "Ab1emoney"      # название системы (рус. «Абли Мани»)
    # что умеет ядро — чтобы клиент не гадал: комиссия у перевода между своими, поле credit_fee, записи в $
    features: list[str] = ["transfer_fee", "credit_fee", "usd", "breakdown", "place", "share", "tg_settings",
                           # волна 6 (§4.20–4.26): клиент показывает кнопки только при этих признаках
                           "goals", "split", "group_plans", "repeat_suggestions", "reminders", "backup_password",
                           "monthly_report", "shared"]
    category_icons: list[str]        # значки, которые можно дать категории
    # первый запуск: needed — показать мастер «счета → бот → курс»; остальное — что уже сделано
    setup: SetupState = Field(default_factory=lambda: SetupState())
    api_version: Literal["1"]
    app_version: str
    base_path: str                   # '' локально, '/budget' на сервере
    tz: Literal["Asia/Bishkek"]
    now: TS
    accounts: list[AccountOut]
    groups: list[CategoryGroupOut]
    types: list[TypeInfo]
    people: list[PersonShort]
    templates: list[TemplateOut]
    settings: SettingsOut
    rate: RateOut                    # действующий курс USD на сегодня


# ------------------------------------------------------------------ операции
class OperationOut(Out):
    id: int
    client_id: str
    ts: TS
    day: Date
    month: Month
    account_id: int
    account_name: str
    amount: Money                    # со знаком, валюта счёта
    currency: Currency
    rate_e4: RateE4
    amount_kgs: Money                # со знаком
    type: OpType
    category_id: int | None
    category_code: str | None
    category_name: str | None
    group_code: str | None
    group_name: str | None
    person_id: int | None
    person_name: str | None
    merchant: str | None
    comment: str | None
    parent_id: int | None
    is_fee: bool
    fee_operation_id: int | None     # строка комиссии этой операции, если есть
    transfer_group: str | None
    one_off: bool
    source: OpSource
    import_id: int | None
    status: OpStatus
    question: str | None
    debt_event_id: int | None
    created_at: TS
    updated_at: TS
    deleted_at: TS | None
    version: int
    # заполнены, только если сумму ввели не в валюте счёта: $20 с карты в сомах, 500 сом с долларового счёта
    orig_amount: Money | None = None     # со знаком, в orig_currency
    orig_currency: Currency | None = None
    orig_rate_e4: RateE4 | None = None   # курс пересчёта, сом за $ × 10 000
    credit_fee: bool = False             # «кредитные средства +3%»: комиссия есть (строка-ребёнок или в долге)
    # место — только у расхода без человека и не у комиссии; разные написания сведены правилами /merchants
    place_key: str | None = None         # 'm<id>' сведённое место, 'r<хеш>' одно написание, 'none' без названия
    place_name: str | None = None


class OperationCreate(In):
    client_id: ClientId              # ключ идемпотентности: UUID с клиента
    ts: TSIn | None = None             # None = сейчас
    account_id: int | None = None    # None = settings.default_account_id
    amount: Money                    # со знаком (§4.6 «Знаки»), в валюте currency, != 0
    currency: Currency | None = None  # None = валюта счёта; другая — ядро пересчитает по курсу
    rate_e4: RateE4 | None = None     # свой курс этой записи (сом за $); None = курс дня
    type: OpType
    category_id: int | None = None
    person_id: int | None = None
    merchant: str | None = None
    comment: str | None = None
    one_off: bool = False
    fee: Money | None = None         # None = по галочке (§6.9); 0 = без комиссии; >0 = явно, в валюте записи
    credit_fee: bool | None = None   # «кредитные средства +3%»: True — посчитать комиссию, False — без неё
    fee_to_debt: bool | None = None  # только loan_out; None = settings.loan_fee_to_debt
    counter_account_id: int | None = None  # только transfer/saving: второй счёт
    counter_amount: Money | None = None    # только transfer/saving между валютами: сколько пришло
    source: Literal["manual", "bot", "template"] = "manual"


class OperationPatch(In):
    version: int
    ts: TSIn | None = None
    account_id: int | None = None
    amount: Money | None = None
    currency: Currency | None = None  # только вместе с amount; None = валюта счёта
    rate_e4: RateE4 | None = None     # пересчитать эту запись по своему курсу
    type: OpType | None = None
    category_id: int | None = None
    person_id: int | None = None
    merchant: str | None = None
    comment: str | None = None
    one_off: bool | None = None
    status: OpStatus | None = None
    credit_fee: bool | None = None   # включить / выключить комиссию «кредитные средства» задним числом
    learn: bool = True               # исправление категории обучает правило (§8.5)


class DebtEventOut(Out):
    id: int
    client_id: str
    person_id: int
    person_name: str
    kind: DebtKind
    date: Date
    amount: Money
    includes_fee: bool
    operation_ids: list[int]         # операции с debt_event_id = id (0–2)
    comment: str | None
    source: Literal["sheet", "manual", "bot", "import", "migration"]
    balance_after: Money             # сальдо человека после события (мне должен − я должен)
    version: int


class OperationCreated(Out):
    operation: OperationOut
    extra: list[OperationOut] = []   # строка комиссии, вторая нога перевода
    debt_event: DebtEventOut | None = None
    rule_created: RuleOut | None = None
    warnings: list[Warning_] = []


class SplitPart(In):
    person_id: int
    amount: Annotated[int, Field(gt=0)] | None = None   # только mode=custom: доля человека
    kind: Literal["loan", "for_other"] = "loan"         # loan — «Займ выдан» (долг человека); for_other — «За другого»


class SplitIn(In):
    """POST /operations/split (волна 6, §4.21): одна трата на нескольких."""
    client_id: ClientId
    ts: TSIn | None = None
    account_id: int | None = None        # None = settings.default_account_id
    amount: Annotated[int, Field(gt=0)]  # сколько заплатил всего, в валюте счёта
    category_id: int | None = None       # категория моей доли (нужна, если моя доля > 0)
    merchant: str | None = None
    comment: str | None = None
    mode: Literal["equal", "custom"] = "equal"
    include_me: bool = True              # моя доля есть (расход); False — всё на участников
    parts: Annotated[list[SplitPart], Field(min_length=1, max_length=20)]


class SplitShareOut(Out):
    kind: Literal["me", "loan", "for_other"]
    person_id: int | None
    amount: Money
    operation_id: int
    debt_event_id: int | None


class SplitOut(Out):
    total: Money
    my_share: Money
    shares: list[SplitShareOut]
    operations: list[OperationOut]
    debt_events: list[DebtEventOut]


class OperationUpdated(Out):
    operation: OperationOut
    extra: list[OperationOut] = []
    rule_created: RuleOut | None = None
    similar_count: int = 0           # сколько похожих операций можно перекрасить этим правилом
    warnings: list[Warning_] = []


# ------------------------------------------------------------------ быстрый ввод
class QuickParseIn(In):
    text: Annotated[str, Field(min_length=1, max_length=500)]
    account_id: int | None = None


class QuickDraft(Out):
    text: str                        # кусок текста, из которого черновик
    type: OpType
    amount: Money | None             # со знаком; None = суммы нет в тексте
    currency: Currency
    account_id: int | None
    category_id: int | None
    person_id: int | None
    merchant: str | None
    comment: str | None
    fee: Money | None                # авто-комиссия, если будет
    confidence: Annotated[float, Field(ge=0, le=1)]
    category_alternatives: list[int] = []   # ещё 3–5 вероятных категорий для кнопок
    person_candidates: list[int] = []       # если имя неоднозначно
    missing: list[str] = []          # каких полей не хватает: 'amount', 'category_id', 'person_id'
    # волна 2 потока T (FP): дата из текста («вчера», «30.11»), новый человек по имени, счёт «куда» у перевода
    ts: TS | None = None             # T1-6 / T5-2: None = сейчас
    new_person: str | None = None    # T5-4: имя человека, которого ещё нет (person_id = None)
    counter_account_id: int | None = None  # T1-5: «отложил 1000» — счёт накоплений
    counter_amount: Money | None = None    # T1-5: на накопления в другой валюте — сколько придёт (курс дня)


class QuickParseOut(Out):
    drafts: list[QuickDraft]
    unparsed: str | None = None


# ------------------------------------------------------------------ люди и долги
class AliasOut(Out):
    id: int
    alias: str
    source: Literal["statement", "sheet", "manual", "bot", "learned"]
    note: str | None = None          # пометка: «хозяйка квартиры — платежи за квартиру»


class AliasIn(In):
    alias: Annotated[str, Field(min_length=2, max_length=120)]
    note: Annotated[str, Field(max_length=200)] | None = None


class PersonOut(Out):
    id: int
    display_name: str
    full_name: str | None
    relation: Relation
    phone: str | None
    telegram: str | None
    notes: str | None
    photo_url: str | None
    aliases: list[AliasOut]
    is_archived: bool
    in_forecast: bool = False       # долг человека учитывать в «На руках» (если нет обещания на месяц)
    owed_to_me: Money
    i_owe: Money
    version: int


class PersonIn(In):
    client_id: ClientId
    display_name: str
    full_name: str | None = None
    relation: Relation = Relation.OTHER
    phone: str | None = None
    telegram: str | None = None
    notes: str | None = None
    aliases: list[str] = []


class PersonPatch(In):
    version: int
    display_name: str | None = None
    full_name: str | None = None
    relation: Relation | None = None
    phone: str | None = None
    telegram: str | None = None
    notes: str | None = None
    is_archived: bool | None = None
    in_forecast: bool | None = None


class PersonMergeIn(In):
    """Объединить: всё от from_id переходит к человеку из пути, from_id удаляется."""
    from_id: int
    display_name: str | None = None      # имя после объединения; пусто — остаётся имя того, к кому сливаем


class PersonMergePreview(Out):
    operations: int
    debt_events: int
    promises: int
    planned_purchases: int
    templates: int
    share_links: int
    shared_spaces: int = 0
    pay_claims: int = 0
    aliases: int
    rules: int


class DebtStats(Out):
    lent_total: Money
    repaid_total: Money
    borrowed_total: Money
    repaid_by_me_total: Money
    forgiven_total: Money = 0        # простил / списал (не считается возвратом)
    loans_count: int
    repayments_count: int
    first_date: Date | None
    last_lent: Date | None
    last_repaid: Date | None
    avg_repay_days: float | None     # §6.6, FIFO
    max_repay_days: int | None
    open_amount: Money               # = owed_to_me
    open_since: Date | None          # дата самого старого непогашенного займа (FIFO)
    open_days: int | None
    overdue: bool
    overdue_reason: str | None


class Reliability(Out):
    score: Annotated[int, Field(ge=0, le=100)] | None
    label: ReliabilityLabel
    label_text: str
    components: dict[str, float]     # repaid_share, speed, promises, overdue — каждая 0..1
    explanation: str


class PromiseOut(Out):
    id: int
    person_id: int
    person_name: str
    amount: Money | None
    expected_amount: Money           # amount или весь текущий долг
    due_from: Date | None
    due_to: Date | None
    trigger: PromiseTrigger
    expected_income_id: int | None
    text: str | None
    include_in_forecast: bool
    status: PromiseStatus
    overdue: bool
    created_at: TS
    closed_at: TS | None
    version: int


class PromiseIn(In):
    client_id: ClientId
    person_id: int
    amount: Money | None = None
    due_from: Date | None = None
    due_to: Date | None = None
    trigger: PromiseTrigger = PromiseTrigger.DATE
    expected_income_id: int | None = None
    text: str | None = None
    include_in_forecast: bool = True


class PromisePatch(In):
    version: int
    amount: Money | None = None
    due_from: Date | None = None
    due_to: Date | None = None
    trigger: PromiseTrigger | None = None
    expected_income_id: int | None = None
    text: str | None = None
    include_in_forecast: bool | None = None
    status: PromiseStatus | None = None


class SpendingCategory(Out):
    category_id: int
    code: str
    name: str
    total: Money                     # потрачено на человека по категории (возвраты вычтены)
    count: int


class PersonSpending(Out):
    """Расходы, привязанные к человеку (для группы «близкий человек» — вся группа, с платежами хозяйке квартиры)."""
    total: Money                     # Σ расходов минус возвраты, KGS
    count: int
    categories: list[SpendingCategory]


class DossierOut(Out):
    person: PersonOut
    stats: DebtStats
    reliability: Reliability
    promises: list[PromiseOut]
    events: list[DebtEventOut]       # вся история, новые сверху
    other_operations: list[OperationOut]  # все операции с человеком, кроме займов и долгов
    spending: PersonSpending | None = None  # None — расходов на человека нет


class ReminderOut(Out):
    person_id: int
    tone: Literal["soft", "neutral", "firm", "notice", "due", "repeat"]  # какой тон просили
    template: Literal["notice", "due", "repeat"] = "notice"              # какой шаблон получился
    title: str = ""                  # «Уведомление о задолженности» …
    amount: Money
    text: str                        # готовый текст; приложение НИЧЕГО не отправляет само


# ------------------------------------------------------------------ ссылка должнику (п. 24)
class ShareIn(In):
    days: Annotated[int, Field(ge=1, le=90)] = 30
    note: Annotated[str, Field(max_length=200)] | None = None   # для себя; должнику не показывается


class ShareOut(Out):
    id: int
    token: str | None                # только в ответе на создание: в базе лежит лишь хеш
    path: str | None                 # 's/<токен>' относительно адреса приложения; тоже только при создании
    note: str | None
    created_at: TS
    expires_at: TS
    last_viewed_at: TS | None
    views: int


class SharedPromise(Out):
    amount: Money
    date_from: Date | None
    date_to: Date | None
    status: Literal["open", "kept", "partial", "broken"]


class SharedReliability(Out):
    score: Annotated[int, Field(ge=0, le=100)]
    label: Literal["reliable", "usually", "slow", "risky"]
    on_time_share: float | None      # доля сдержанных обещаний с итогом, 0–1
    avg_days: int | None             # средний срок возврата


class SharedTotals(Out):
    lent: Money
    repaid: Money
    forgiven: Money


class SharedEvent(Out):
    date: Date
    kind: Literal["lent", "repaid", "forgiven"]
    amount: Money
    balance_after: Money


class SharedPayClaim(Out):
    amount: Money
    date: Date
    status: Literal["pending", "rejected"]


class SharedPay(Out):
    """Возврат через банк (§4.28). В ссылке — реквизиты владельца: он сам включил их показ должнику."""
    link: str                        # ELQR с суммой долга
    claim: SharedPayClaim | None     # «Я перевёл», ждущее ответа владельца или не подтверждённое им


class SharedPaidIn(In):
    amount: Annotated[int, Field(gt=0, strict=True)]


class PaySettingsOut(Out):
    enabled: bool
    qr_set: bool                     # самой ссылки ответ не содержит: в ней номер телефона
    recipient: str | None            # имя из QR
    last4: str | None                # последние 4 цифры реквизита
    account_id: int | None           # куда записывать возврат; None — счёт по умолчанию


class PaySettingsPatch(In):
    enabled: Annotated[bool, Field(strict=True)] | None = None
    link: Annotated[str, Field(max_length=1000)] | None = None   # содержимое QR; "" — удалить
    account_id: int | None = None


class SharedPageOut(Out):
    """ВСЁ, что видит должник по ссылке. Лишних полей модель не пропустит."""
    name: str                        # как назвал владелец
    owed_now: Money                  # отрицательное — переплата
    as_of: TS
    expires_at: TS
    promise: SharedPromise | None    # ближайшее открытое
    promises: list[SharedPromise]    # все, новые сверху; без отменённых и без текстов
    reliability: SharedReliability | None  # None — мало данных
    totals: SharedTotals
    events: list[SharedEvent]        # старые → новые
    pay: SharedPay | None = None     # None — владелец не включил оплату или долга нет


class DebtRow(Out):
    person_id: int
    display_name: str
    full_name: str | None
    photo_url: str | None
    owed_to_me: Money
    i_owe: Money
    last_lent: Date | None
    last_repaid: Date | None
    open_days: int | None
    promise: PromiseOut | None
    reliability: ReliabilityLabel


class DebtsOut(Out):
    owed_to_me_total: Money          # Σ max(owed_to_me, 0)
    i_owe_total: Money               # Σ max(i_owe, 0)
    overpaid_total: Money            # Σ переплат (owed_to_me < 0), обычно 0
    people: list[DebtRow]            # только с ненулевым сальдо; по убыванию owed_to_me


class DebtOperationIn(In):
    """Создать вместе с событием и движение денег на счёте."""
    account_id: int | None = None
    ts: TSIn | None = None
    fee: Money | None = None         # как в OperationCreate
    credit_fee: bool | None = None   # как в OperationCreate


class DebtEventIn(In):
    client_id: ClientId
    person_id: int
    kind: DebtKind
    date: Date | None = None         # None = сегодня
    amount: Money                    # > 0, в валюте currency
    currency: Currency | None = None  # None = KGS. Долг всегда ведётся в сомах: $ пересчитаются
    rate_e4: RateE4 | None = None     # свой курс; None = курс дня записи
    includes_fee: bool = False
    comment: str | None = None
    operation_ids: list[int] = []    # привязать к существующим операциям
    operation: DebtOperationIn | None = None  # или создать новую


class DebtEventPatch(In):
    version: int
    date: Date | None = None
    amount: Money | None = None
    includes_fee: bool | None = None
    comment: str | None = None
    operation_ids: list[int] | None = None
    sync_operation: bool = True      # T1-12: сумма и дата едут и в операцию этой записи (если она одна)


class DebtEventCreated(Out):
    debt_event: DebtEventOut
    operation: OperationOut | None = None
    extra: list[OperationOut] = []
    promise_closed: PromiseOut | None = None   # если возврат закрыл обещание


# ------------------------------------------------------------------ план
class ObligationOut(Out):
    id: int
    title: str
    kind: ObligationKind
    amount: Money | None
    currency: Currency
    amount_kgs: Money | None         # по действующему курсу
    day_of_month: int | None
    month_of_year: int | None
    due_date: Date | None
    category_id: int | None
    account_id: int | None
    mandatory: bool
    active_from: Date | None
    active_to: Date | None
    note: str | None
    next_due: Date | None
    paid_this_period: bool
    include_in_forecast: bool = True
    version: int


class ObligationIn(In):
    title: str
    kind: ObligationKind
    amount: Money | None = None
    currency: Currency = Currency.KGS
    day_of_month: int | None = None
    month_of_year: int | None = None
    due_date: Date | None = None
    category_id: int | None = None
    account_id: int | None = None
    match_pattern: str | None = None
    mandatory: bool = True
    active_from: Date | None = None
    active_to: Date | None = None
    note: str | None = None
    include_in_forecast: bool = True


class ObligationPatch(In):
    version: int
    title: str | None = None
    kind: ObligationKind | None = None
    active_from: Date | None = None
    include_in_forecast: bool | None = None
    amount: Money | None = None
    currency: Currency | None = None
    day_of_month: int | None = None
    month_of_year: int | None = None
    due_date: Date | None = None
    category_id: int | None = None
    account_id: int | None = None
    match_pattern: str | None = None
    mandatory: bool | None = None
    active_to: Date | None = None
    note: str | None = None


class ObligationPaidIn(In):
    period: Month                    # 'YYYY-MM' (для yearly — месяц оплаты)
    status: Literal["paid", "skipped"] = "paid"   # снять отметку — DELETE /obligations/{id}/paid?period=
    operation_id: int | None = None


class ExpectedIncomeOut(Out):
    id: int
    plan_id: int | None
    source: str
    title: str
    amount: Money
    currency: Currency
    amount_kgs: Money
    window_from: Date
    window_to: Date
    account_id: int | None
    status: IncomeStatus
    operation_id: int | None
    include_in_forecast: bool
    note: str | None
    version: int


class IncomePlanOut(Out):
    """Повторяющийся доход: из него на каждый месяц появляется ожидание."""
    id: int
    source: str
    title: str
    amount: Money
    currency: Currency
    day_from: int
    day_to: int
    category_id: int | None
    account_id: int | None
    note: str | None


class IncomePlanIn(In):
    title: Annotated[str, Field(min_length=1, max_length=120)]
    amount: Money
    currency: Currency = Currency.KGS
    day_from: Annotated[int, Field(ge=1, le=31)]
    day_to: Annotated[int, Field(ge=1, le=31)] | None = None   # None = тот же день
    source: str = "other"
    category_id: int | None = None
    account_id: int | None = None
    note: str | None = None


class IncomePlanPatch(In):
    title: Annotated[str, Field(min_length=1, max_length=120)] | None = None
    amount: Money | None = None
    currency: Currency | None = None
    day_from: Annotated[int, Field(ge=1, le=31)] | None = None
    day_to: Annotated[int, Field(ge=1, le=31)] | None = None
    source: str | None = None
    category_id: int | None = None
    account_id: int | None = None
    note: str | None = None


class ExpectedIncomeIn(In):
    client_id: ClientId
    source: str = "other"
    title: str
    amount: Money
    currency: Currency = Currency.KGS
    window_from: Date
    window_to: Date
    account_id: int | None = None
    include_in_forecast: bool = True
    note: str | None = None


class ExpectedIncomePatch(In):
    version: int
    title: str | None = None
    amount: Money | None = None
    currency: Currency | None = None
    window_from: Date | None = None
    window_to: Date | None = None
    account_id: int | None = None
    status: IncomeStatus | None = None
    include_in_forecast: bool | None = None
    note: str | None = None


class ReceiveIncomeIn(In):
    """Отметить «пришло»: привязать операцию или создать её."""
    operation_id: int | None = None
    client_id: ClientId | None = None     # обязательно, если операция создаётся
    account_id: int | None = None
    amount: Money | None = None           # None = как ожидалось
    currency: Currency | None = None      # в чём amount; None = валюта счёта
    ts: TSIn | None = None


class GoalOut(Out):
    """Цель накоплений (волна 6, §4.20). Суммы — сомы (тыйыны)."""
    id: int
    title: str
    amount: Money
    due_date: Date | None
    account_id: int | None
    source: Literal["savings", "balance"]    # savings — «Отложил» с start_date; balance — остаток account_id
    start_date: Date
    status: Literal["active", "done", "dropped"]
    include_in_forecast: bool        # «в месяц» уменьшает «можно тратить»
    note: str | None
    saved: Money                     # накоплено сейчас
    remaining: Money
    percent: int                     # 0–100
    days_left: int | None            # до срока включительно; None — без срока или не активна
    per_day: Money | None
    per_month: Money | None          # месяцы с текущего по месяц срока
    reached: bool
    version: int


class GoalIn(In):
    client_id: ClientId
    title: Annotated[str, Field(min_length=1, max_length=80)]
    amount: Annotated[int, Field(gt=0)]
    due_date: Date | None = None
    account_id: int | None = None
    source: Literal["savings", "balance"] = "savings"
    start_date: Date | None = None   # None — сегодня
    include_in_forecast: bool = False
    note: str | None = None


class GoalPatch(In):
    version: int
    title: Annotated[str, Field(min_length=1, max_length=80)] | None = None
    amount: Annotated[int, Field(gt=0)] | None = None
    due_date: Date | None = None
    account_id: int | None = None
    source: Literal["savings", "balance"] | None = None
    start_date: Date | None = None
    status: Literal["active", "done", "dropped"] | None = None
    include_in_forecast: bool | None = None
    note: str | None = None


# ------------------------------------------------------------------ общие траты с соседом (§4.27)
SharedKind = Literal["rent", "internet", "utilities", "groceries", "household", "deposit", "other"]


class SharedSpaceOut(Out):
    id: int
    title: str
    person_id: int
    person_name: str
    balance: Money                   # > 0 — сосед должен мне, < 0 — я ему
    version: int


class SharedSpaceIn(In):
    client_id: ClientId
    title: Annotated[str, Field(min_length=1, max_length=40)] = "Квартира"
    person_id: int


class SharedSpacePatch(In):
    version: int
    title: Annotated[str, Field(min_length=1, max_length=40)]


class SharedItemIn(In):
    """Позиция чека. shared=False — моё личное: соседу не показывается."""
    name: Annotated[str, Field(min_length=1, max_length=120)]
    amount: Annotated[int, Field(ge=0)]
    shared: bool = True


class SharedItemOut(Out):
    name: str
    amount: Money
    shared: bool


class SharedExpenseIn(In):
    """Три способа: новая трата (total), «В общие» из ленты (operation_id) или связать уже разделённое
    раньше (their_operation_id и, если была моя доля, operation_id)."""
    client_id: ClientId
    kind: SharedKind
    title: Annotated[str, Field(max_length=80)] | None = None
    paid_by: Literal["me", "them"] = "me"
    total: Annotated[int, Field(gt=0)] | None = None        # весь чек, с моей личной частью
    personal: Annotated[int, Field(ge=0)] = 0               # из него только моё
    their_share: Annotated[int, Field(ge=0)] | None = None  # None — поровну от общей части
    ts: TSIn | None = None
    account_id: int | None = None                           # чем платил я; платил сосед — не нужен
    category_id: int | None = None                          # категория моей доли
    items: Annotated[list[SharedItemIn], Field(max_length=100)] | None = None
    note: Annotated[str, Field(max_length=300)] | None = None
    operation_id: int | None = None
    their_operation_id: int | None = None


class SharedExpensePatch(In):
    version: int
    kind: SharedKind | None = None
    title: Annotated[str, Field(max_length=80)] | None = None
    total: Annotated[int, Field(gt=0)] | None = None
    personal: Annotated[int, Field(ge=0)] | None = None
    their_share: Annotated[int, Field(ge=0)] | None = None
    items: Annotated[list[SharedItemIn], Field(max_length=100)] | None = None
    note: Annotated[str, Field(max_length=300)] | None = None


class SharedExpenseOut(Out):
    id: int
    space_id: int
    kind: SharedKind
    title: str | None
    ts: TS
    paid_by: Literal["me", "them"]
    total: Money                     # общая часть = my_share + their_share
    my_share: Money
    their_share: Money
    personal: Money                  # моя личная часть того же чека, в total не входит
    account_id: int
    category_id: int | None
    items: list[SharedItemOut]
    note: str | None
    my_operation_id: int | None
    their_operation_id: int
    version: int


class SharedKindTotal(Out):
    kind: SharedKind
    count: int
    total: Money
    i_paid: Money
    they_paid: Money


class SharedSettlementOut(Out):
    date: Date
    from_me: bool                    # деньги ушли от меня соседу
    amount: Money


class SharedDetailOut(Out):
    space: SharedSpaceOut
    month: Month
    months: list[Month]              # новые сверху
    by_kind: list[SharedKindTotal]
    total: Money
    my_total: Money
    expenses: list[SharedExpenseOut]
    settlements: list[SharedSettlementOut]
    deposits: list[SharedExpenseOut]  # за всё время; в итоги месяца не входят


class SharedSettleIn(In):
    client_id: ClientId
    amount: Annotated[int, Field(gt=0)] | None = None   # None — весь долг
    from_me: bool | None = None                         # None — платит тот, кто должен
    account_id: int | None = None
    ts: TSIn | None = None
    credit_fee: bool | None = None


class SharedPageItem(Out):
    name: str
    amount: Money


class SharedPageExpense(Out):
    date: Date
    kind: SharedKind
    title: str | None
    total: Money
    paid_by_you: bool
    your_share: Money
    items: list[SharedPageItem]


class SharedPageMove(Out):
    date: Date
    from_you: bool
    amount: Money


class SharedSpacePageOut(Out):
    """ВСЁ, что видит сосед по ссылке на раздел: без моих личных позиций, заметок, счетов и категорий."""
    view: Literal["shared"]
    name: str
    title: str
    you_owe: Money                   # > 0 — должен сосед, < 0 — должны соседу
    as_of: TS
    expires_at: TS
    expenses: list[SharedPageExpense]
    settlements: list[SharedPageMove]


class GroupPlanItem(Out):
    group_id: int
    code: str
    name: str
    planned: Money | None            # None — группы нет в плане (есть траты)
    spent: Money                     # реальные расходы группы за месяц (возвраты уменьшают)
    left: Money | None
    pct: int | None
    state: Literal["ok", "warn", "over", "none"]   # warn — от 80% плана; none — без плана


class GroupPlanOut(Out):
    """GET /group-plan (волна 6, §4.22): план против факта по группам расходов."""
    month: Month
    items: list[GroupPlanItem]
    total_planned: Money
    total_spent_planned: Money       # факт по группам, у которых есть план
    total_left: Money
    unplanned_spent: Money           # траты групп без плана


class GroupPlanSet(In):
    group_id: int
    amount: Annotated[int, Field(ge=0)] | None   # None — убрать группу из плана


class GroupPlanPut(In):
    items: Annotated[list[GroupPlanSet], Field(max_length=100)]


class RepeatOperation(Out):
    """Готовое тело для POST /operations (добавить client_id и, по желанию, ts)."""
    type: Literal["expense"]
    amount: Money
    account_id: int
    category_id: int
    merchant: str | None


class RepeatSuggestion(Out):
    key: str                         # устойчивый ключ привычки (место|категория + счёт) — для «не показывать»
    merchant: str | None
    category_id: int
    category_name: str
    account_id: int
    account_name: str
    amount: Money                    # обычная сумма (медиана), положительная, в валюте счёта
    currency: Currency
    times: int                       # в скольких днях за 30 дней было в это время
    last_ts: TS
    usual_time: str                  # 'HH:MM'
    operation: RepeatOperation


class RepeatOut(Out):
    """GET /suggestions/repeat (волна 6, §4.23): «как вчера»."""
    at: TS
    items: list[RepeatSuggestion]


class ReminderSettings(Out):
    """GET/PATCH /me/reminders (волна 6, §4.24): уведомления бота — настройка человека, не бюджета."""
    enabled: bool
    time: Annotated[str, Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")]
    promises: bool
    incomes: bool
    obligations: bool
    credit: bool
    month_report: bool               # 1-го — Excel за прошлый месяц
    weekly_backup: bool              # раз в неделю — зашифрованная копия (если задан пароль)
    repeat_hint: bool                # утром — «как вчера»


class ReminderSettingsPatch(In):
    enabled: bool | None = None
    time: Annotated[str, Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")] | None = None
    promises: bool | None = None
    incomes: bool | None = None
    obligations: bool | None = None
    credit: bool | None = None
    month_report: bool | None = None
    weekly_backup: bool | None = None
    repeat_hint: bool | None = None


class ScheduleItem(Out):
    kind: Literal["promise", "income_start", "income_end", "obligation", "credit"]
    date: Date
    title: str
    text: str                        # готовая строка напоминания
    amount: Money | None
    currency: Currency
    amount_kgs: Money | None
    person_id: int | None
    ref: Ref


class ScheduleOut(Out):
    """GET /reminders/today (волна 6, §4.24): что напомнить сегодня и завтра в выбранном бюджете."""
    today: Date
    tomorrow: Date
    items: list[ScheduleItem]


class BackupPasswordIn(In):
    """PUT /settings/backup-password (волна 6, §4.26). Пароль только принимается — нигде не отдаётся."""
    password: Annotated[SecretStr, Field(min_length=8, max_length=200)]


class BackupPasswordOut(Out):
    set: bool                        # пароль задан — бот может слать зашифрованную копию
    changed_at: TS | None


class PurchaseOut(Out):
    id: int
    title: str
    amount: Money | None
    currency: Currency
    amount_kgs: Money | None
    target_month: Month | None
    category_id: int | None
    person_id: int | None
    include_in_forecast: bool
    status: PurchaseStatus
    operation_id: int | None
    note: str | None
    version: int


class PurchaseIn(In):
    client_id: ClientId
    title: str
    amount: Money | None = None
    currency: Currency = Currency.KGS
    target_month: Month | None = None
    category_id: int | None = None
    person_id: int | None = None
    include_in_forecast: bool = True
    note: str | None = None


class PurchasePatch(In):
    version: int
    title: str | None = None
    amount: Money | None = None
    currency: Currency | None = None
    target_month: Month | None = None
    category_id: int | None = None
    person_id: int | None = None
    include_in_forecast: bool | None = None
    status: PurchaseStatus | None = None
    operation_id: int | None = None
    note: str | None = None


class LimitOut(Out):
    id: int
    scope: Literal["group", "category"]
    group_id: int | None
    category_id: int | None
    code: str
    name: str
    month: Month | None
    amount: Money
    warn_pct: int


class LimitIn(In):
    group_id: int | None = None
    category_id: int | None = None
    month: Month | None = None
    amount: Money
    warn_pct: int = 80


class LimitStatus(Out):
    limit_id: int
    scope: Literal["group", "category"]
    code: str
    name: str
    limit: Money
    spent: Money
    left: Money                      # limit − spent (может быть < 0)
    pct: int                         # round(100 * spent / limit)
    state: LimitState


class LimitsStatusOut(Out):
    month: Month
    items: list[LimitStatus]


class MonthPlanIn(In):
    saved_amount: Money | None       # «отложил» в этом месяце, KGS; None = по умолчанию (остаток накоплений)


# ------------------------------------------------------------------ отчёты
class CategoryTotal(Out):
    category_id: int
    code: str
    name: str
    total: Money                     # реальный расход категории, > 0 (может быть < 0 у чистых возвратов)
    count: int


class GroupTotal(Out):
    group_id: int
    code: str
    name: str
    color: str | None
    total: Money
    share_pct: float                 # доля в реальных расходах месяца, 0..100, 1 знак
    avg: Money                       # средний расход группы за окно средних (§6.5), без исключений
    limit: LimitStatus | None
    categories: list[CategoryTotal]


class TypeTotal(Out):
    type: OpType
    label: str
    inflow: Money                    # Σ положительных amount_kgs
    outflow: Money                   # Σ |отрицательных| amount_kgs
    net: Money                       # inflow − outflow
    count: int


class IncomeTotal(Out):
    total: Money
    on_accounts: Money               # пришло на банковские счета
    on_crypto: Money                 # пришло на крипто-счета (в сомах по курсу операции)
    by_category: list[CategoryTotal]


class MonthReport(Out):
    month: Month
    period_from: Date
    period_to: Date
    complete: bool                   # месяц закончился
    income: IncomeTotal
    real_expenses: Money             # §6.1
    real_expenses_without_partner: Money
    partner_net: Money              # §6.2
    groups: list[GroupTotal]         # по убыванию total
    types: list[TypeTotal]
    lent: Money                      # выдал в долг (Σ lent за месяц)
    returned: Money                  # вернули (Σ repaid за месяц)
    my_debt_net: Money               # взял − вернул
    for_other_net: Money             # за других, ещё не вернули: −Σ amount_kgs type=for_other
    saved: Money                     # отложил (month_plans.saved_amount)
    net: Money                       # income.total − real_expenses
    daily: list[dict]                # [{"day": "2026-11-01", "expense": Money}] — для графика
    top_merchants: list[dict]        # [{"merchant": str, "total": Money, "count": int}] — топ-10
    review_count: int                # операций status='review' в месяце


class MonthSeriesItem(Out):
    month: Month
    income: Money
    real_expenses: Money
    partner_net: Money
    net: Money
    by_group: dict[str, Money]       # код группы → расход


class MonthsOut(Out):
    items: list[MonthSeriesItem]


# ------------------------------------------------------------------ разбивка по группам, местам, людям (п. 20)
class SeriesPoint(Out):
    total: Money                     # расход: потрачено минус возвраты (в сомах)
    count: int                       # сколько списаний (покупок)


class MonthPoint(SeriesPoint):
    month: Month


class DayPoint(SeriesPoint):
    day: Date


class BreakdownRow(Out):
    key: str                         # категория — код; место — place_key; человек — id строкой
    total: Money
    count: int
    avg: Money                       # средний чек: Σ списаний / count
    last_day: Date
    series: list[Money]              # по месяцам из by_month — мини-график


class BreakdownCategory(BreakdownRow):
    category_id: int
    code: str
    name: str
    group_code: str
    share_pct: float


class BreakdownPlace(BreakdownRow):
    place_key: str                   # = key
    place: str                       # = name
    name: str
    category_code: str | None        # куда здесь ушло больше всего — для значка
    group_code: str | None
    merchant_id: int | None          # сведённое место (/merchants); None — одно написание
    spellings: list[str]


class BreakdownPerson(BreakdownRow):
    person_id: int
    name: str


class BreakdownOut(Out):
    month: Month                     # месяц в фокусе
    total: Money                     # за всё окно by_month
    count: int
    avg_check: Money
    returns: Money                   # вернулось за окно (уже вычтено из total)
    largest: list[OperationOut]      # 5 самых крупных покупок окна
    avg_month: Money | None          # среднее по полным месяцам окна
    avg_day: Money                   # month: на сегодня, а прошедший — на все его дни
    by_month: list[MonthPoint]       # месяцы окна по порядку, пустые тоже (до начала учёта не берутся)
    month_total: Money
    prev_month_total: Money | None   # None — в прошлом месяце записей не было
    prev_to_date_total: Money | None  # month ещё идёт: сколько было в прошлом к этому же числу
    delta_pct: int | None            # month_total к prev_month_total, %
    days: list[DayPoint]             # все дни month
    by_weekday: list[SeriesPoint]    # 7: пн..вс; только покупки окна
    by_hour: list[SeriesPoint]       # 24, Бишкек
    categories: list[BreakdownCategory]
    places: list[BreakdownPlace]     # до 300, крупные сверху
    people: list[BreakdownPerson]
    first_day: Date | None
    last_day: Date | None


# ------------------------------------------------------------------ места
class MerchantAliasOut(Out):
    id: int
    pattern: str
    match: Literal["exact", "word"]  # всё название | с начала любого слова
    source: Literal["seed", "manual"]


class MerchantAliasIn(In):
    pattern: Annotated[str, Field(min_length=1, max_length=120)]
    match: Literal["exact", "word"] = "exact"


class MerchantOut(Out):
    id: int
    key: str                         # place_key операций этого места
    name: str
    note: str | None
    aliases: list[MerchantAliasOut]
    count: int                       # покупок за всю историю
    total: Money                     # потрачено за всю историю
    spellings: list[str]             # как записано в операциях
    version: int


class MerchantIn(In):
    name: Annotated[str, Field(min_length=1, max_length=80)]
    note: str | None = None
    aliases: list[MerchantAliasIn] = []  # пусто — соберёт записанное ровно этим названием


class MerchantPatch(In):
    version: int
    name: Annotated[str, Field(min_length=1, max_length=80)] | None = None
    note: str | None = None



class ForecastLine(Out):
    title: str
    amount: Money | None             # в валюте строки
    currency: Currency
    amount_kgs: Money                # 0, если сумма неизвестна
    date: Date | None                # когда ожидается / срок
    status: str                      # 'expected' | 'received' | 'paid' | 'due' | 'unknown_amount' | 'excluded'
    included: bool
    ref: Ref | None
    to_savings: bool = False         # S2: доход на копилку вне прогноза — «Отложено», в (а) только с галочкой


class ForecastBlock(Out):
    total: Money                     # Σ amount_kgs включённых строк
    items: list[ForecastLine]


class AvgSpend(Out):
    months: list[Month]              # окно средних
    per_month: Money
    per_day: Money
    days_left: int
    remaining: Money                 # per_day × days_left
    excluded_note: str               # что не входит в средние


class SavingsAccountLine(Out):
    account_id: int
    name: str
    currency: Currency
    balance: Money                   # в валюте счёта, на момент прогноза
    balance_kgs: Money
    month_start_kgs: Money           # на 1-е число 00:00
    in_forecast: bool                # счёт уже сидит в «остатках» — в added_kgs не входит


class ForecastSavings(Out):
    """S1: «Отложено» — все неархивные копилки (crypto/savings), независимо от in_forecast."""
    total_kgs: Money                 # вся сумма сейчас
    month_start_kgs: Money           # на начало месяца
    this_month_kgs: Money            # total − month_start (может быть < 0)
    added_kgs: Money                 # что добавляется в (а) при included: начало месяца копилок вне прогноза
    included: bool                   # настройка forecast_include_savings (у прошедших месяцев — false)
    items: list[SavingsAccountLine]


class ForecastOut(Out):
    """«На руках» — §6.4. Все суммы KGS, тыйыны."""
    month: Month
    as_of: TS                        # момент остатков: сейчас, у прошедшего месяца — его конец (T4-13)
    days_left: int                   # включая сегодня
    rate: RateOut
    balances: ForecastBlock          # + остатки (кроме кредиток)
    balances_excluded: int = 0       # T4-2: сколько счетов (не кредиток) выключено из прогноза
    balances_note: str | None = None  # T4-2: «Остатки счетов не учитываются» — тихая строка, без призыва включить
    incomes: ForecastBlock           # + ещё не пришедшие доходы месяца
    returns: ForecastBlock           # + возвраты: обещания месяца (ref promise) и остальные должники (ref person)
    obligations: ForecastBlock       # − ещё не оплаченные обязательные платежи
    credit_payoff: ForecastBlock     # − погасить кредитки целиком
    purchases: ForecastBlock         # − планируемые покупки месяца
    savings: ForecastSavings | None = None  # S1: + отложенное до месяца, если savings.included
    on_hand_a: Money                 # (а)
    avg_spend: AvgSpend
    on_hand_b: Money                 # (б) = (а) − avg_spend.remaining
    saved: Money                     # «отложил»: ввод владельца, иначе остаток накоплений
    saved_source: Literal["manual", "savings_balance"] = "manual"
    goals: Money = 0                 # «в месяц» целей с include_in_forecast (волна 6), только текущий месяц
    spendable: Money                # «можно тратить» = (а) − отложил − goals
    spendable_per_day: Money         # spendable / days_left
    after_regular: Money             # (б) − отложил
    after_regular_per_day: Money
    warnings: list[Warning_]


class CalendarItem(Out):
    date: Date
    date_to: Date | None             # окно (зарплата 10–14)
    kind: CalendarKind
    title: str
    amount: Money | None
    currency: Currency
    amount_kgs: Money | None
    status: str                      # 'expected', 'received', 'paid', 'due', 'open', 'overdue', 'planned'
    ref: Ref


class CalendarOut(Out):
    date_from: Date
    date_to: Date
    items: list[CalendarItem]


class HintOut(Out):
    code: HintCode
    level: HintLevel
    title: str
    text: str
    amount: Money | None             # сколько сэкономить / о какой сумме речь
    ref: Ref | None


class HintsOut(Out):
    items: list[HintOut]


# ------------------------------------------------------------------ правила
class RuleOut(Out):
    id: int
    priority: int
    field: Literal["counterparty", "description", "any"]
    pattern: str
    account_id: int | None
    direction: Literal["in", "out", "any"]
    amount_min: Money | None
    amount_max: Money | None
    ts_from: TS | None
    ts_to: TS | None
    set_type: OpType | None
    set_category_id: int | None
    set_person_id: int | None
    set_comment: str | None
    origin: Literal["classify", "override", "learned", "manual"]
    hits: int
    active: bool


class RuleIn(In):
    priority: int = 50
    field: Literal["counterparty", "description", "any"] = "counterparty"
    pattern: str
    account_id: int | None = None
    direction: Literal["in", "out", "any"] = "any"
    amount_min: Money | None = None
    amount_max: Money | None = None
    ts_from: TSIn | None = None
    ts_to: TSIn | None = None
    set_type: OpType | None = None
    set_category_id: int | None = None
    set_person_id: int | None = None
    set_comment: str | None = None


class RulePatch(In):
    priority: int | None = None
    pattern: str | None = None
    direction: Literal["in", "out", "any"] | None = None
    set_type: OpType | None = None
    set_category_id: int | None = None
    set_person_id: int | None = None
    set_comment: str | None = None
    active: bool | None = None


class RuleApplyOut(Out):
    rule_id: int
    updated: int                     # сколько операций перекрашено
    operation_ids: list[int]


# ------------------------------------------------------------------ импорт
class Proposed(Out):
    type: OpType | None
    category_id: int | None
    person_id: int | None
    comment: str | None
    rule_id: int | None


class QuestionOption(Out):
    code: str                        # 'cat:<id>', 'person:<id>', 'merge:<operation_id>', 'transfer', 'new', 'skip'
    label: str


class ImportQuestion(Out):
    line_id: int
    kind: QuestionKind
    text: str
    options: list[QuestionOption]


class ImportLineOut(Out):
    line_id: int
    ts: TS
    amount: Money
    fee: Money
    counterparty: str | None
    description: str | None
    decision: ImportDecision
    proposed: Proposed
    merge_with: OperationOut | None
    question: ImportQuestion | None
    operation_id: int | None         # после commit


class ImportCounts(Out):
    total: int
    new: int
    merged: int
    duplicate: int
    skipped: int
    questions_open: int


class ImportOut(Out):
    id: int
    file_name: str
    parser: Literal["simbank_pdf", "mbank_xls"]
    parser_label: str                # как показать формат: «Симбанк · PDF»
    account_id: int
    period_from: Date | None
    period_to: Date | None
    status: Literal["parsed", "committed", "discarded", "rolled_back"]
    counts: ImportCounts
    lines: list[ImportLineOut]       # ?only=questions — только с вопросами
    created_at: TS
    committed_at: TS | None


class ImportAnswer(In):
    line_id: int
    choice: str                      # QuestionOption.code
    type: OpType | None = None
    category_id: int | None = None
    person_id: int | None = None
    comment: str | None = None
    learn: bool = True               # запомнить правилом / алиасом


class ImportAnswersIn(In):
    answers: list[ImportAnswer]


class ImportCommitOut(Out):
    import_: ImportOut = Field(alias="import")
    created: int
    merged: int
    rules_created: int
    aliases_created: int
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


# ------------------------------------------------------------------ сервис
class BackupOut(Out):
    name: str                        # 'budget-2026-12-01T2130.zip'
    size: int                        # байт
    created_at: TS


class BackupsOut(Out):
    items: list[BackupOut]


class MigrationReport(Out):
    """Ответ CLI `python -m budget migrate --report-json` (§7)."""
    operations_created: int
    operations_skipped: int
    debt_events_created: int
    debt_events_skipped: int
    people_created: int
    aliases_created: int
    check: dict[str, Money]          # контрольные суммы: real_expenses_2026-10 … owed_to_me_total


# Ссылки вперёд (RuleOut используется в OperationCreated выше).
OperationCreated.model_rebuild()
OperationUpdated.model_rebuild()
