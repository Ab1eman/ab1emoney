"""Перечисления контракта (общий файл, создан C0; владелец после волны 0 — B1).

Коды — латиница, как в CHECK-ограничениях docs/schema.sql. Русские подписи — здесь же,
их отдаёт GET /api/v1/meta, интерфейс и бот берут подписи только оттуда.
Менять состав перечислений — только через мозга (правка contract.md + schema.sql + этого файла).
"""
from enum import StrEnum


class OpType(StrEnum):
    """Тип операции. Знак суммы — contract.md §4.6, таблица «Знаки»."""
    EXPENSE = "expense"        # Расход (в т.ч. возврат от магазина / близкого человека — с плюсом)
    INCOME = "income"          # Доход
    TRANSFER = "transfer"      # Перевод между своими (две ноги, общий transfer_group)
    LOAN_OUT = "loan_out"      # Займ выдан (−)
    LOAN_BACK = "loan_back"    # Возврат займа (+)
    MY_DEBT = "my_debt"        # Мой долг: взял (+) / вернул (−)
    FOR_OTHER = "for_other"    # За другого: оплатил (−) / он вернул (+)
    INFLOW = "inflow"          # Поступление от людей (отправитель не виден)
    SAVING = "saving"          # Отложил (перевод на накопительный счёт)
    FOUND = "found"            # Найдено / корректировка: деньги появились (или пропали), откуда — неизвестно


OP_TYPE_LABELS: dict[str, str] = {
    "expense": "Расход",
    "income": "Доход",
    "transfer": "Перевод между своими",
    "loan_out": "Займ выдан",
    "loan_back": "Возврат займа",
    "my_debt": "Мой долг (взял / вернул)",
    "for_other": "За другого",
    "inflow": "Поступление от людей",
    "saving": "Отложил",
    "found": "Найдено / корректировка",
}


class Currency(StrEnum):
    KGS = "KGS"
    USD = "USD"


class AccountKind(StrEnum):
    DEBIT_CARD = "debit_card"
    CREDIT_CARD = "credit_card"
    BANK = "bank"
    CRYPTO = "crypto"
    CASH = "cash"
    SAVINGS = "savings"


class OpSource(StrEnum):
    MANUAL = "manual"
    IMPORT = "import"
    BOT = "bot"
    TEMPLATE = "template"
    MIGRATION = "migration"


class OpStatus(StrEnum):
    OK = "ok"
    REVIEW = "review"          # непонятная операция, ждёт ответа владельца


class Relation(StrEnum):
    FRIEND = "friend"
    FAMILY = "family"
    PARTNER = "partner"
    COLLEAGUE = "colleague"
    OTHER = "other"


class DebtKind(StrEnum):
    LENT = "lent"                  # я дал в долг
    REPAID = "repaid"              # мне вернули
    BORROWED = "borrowed"          # я взял в долг
    REPAID_BY_ME = "repaid_by_me"  # я вернул
    FORGIVEN = "forgiven"          # простил / списал: долг уменьшается, денег не было


class PromiseTrigger(StrEnum):
    DATE = "date"                  # к дате / в окне дат
    WITH_INCOME = "with_income"    # вместе с моим доходом (expected_income_id): «с зарплатой с основной работы»
    OWN_SALARY = "own_salary"      # со своей зарплаты, дата неизвестна
    SOON = "soon"                  # «скоро»


class PromiseStatus(StrEnum):
    OPEN = "open"
    KEPT = "kept"
    PARTIAL = "partial"
    BROKEN = "broken"
    CANCELLED = "cancelled"


class ObligationKind(StrEnum):
    MONTHLY = "monthly"
    YEARLY = "yearly"
    ONCE = "once"


class IncomeStatus(StrEnum):
    EXPECTED = "expected"
    RECEIVED = "received"
    CANCELLED = "cancelled"


class PurchaseStatus(StrEnum):
    PLANNED = "planned"
    BOUGHT = "bought"
    DROPPED = "dropped"


class LimitState(StrEnum):
    OK = "ok"
    WARN = "warn"              # потрачено >= warn_pct
    OVER = "over"              # потрачено > лимита


class ReliabilityLabel(StrEnum):
    RELIABLE = "reliable"          # 75–100 «надёжный»
    USUALLY = "usually"            # 50–74 «обычно возвращает»
    SLOW = "slow"                  # 25–49 «с задержками»
    RISKY = "risky"                # 0–24 «рискованно»
    NO_DATA = "no_data"            # меньше 2 займов


RELIABILITY_LABELS: dict[str, str] = {
    "reliable": "надёжный",
    "usually": "обычно возвращает",
    "slow": "с задержками",
    "risky": "рискованно",
    "no_data": "мало данных",
}


class ImportDecision(StrEnum):
    NEW = "new"                # новая операция
    MERGE = "merge"            # склеить с ручной записью (operation_id)
    DUPLICATE = "duplicate"    # уже импортирована раньше (тот же line_key)
    SKIP = "skip"              # владелец решил пропустить


class QuestionKind(StrEnum):
    CATEGORY = "category"          # не знаю категорию
    PERSON = "person"              # не знаю, кто это (ElQR, «Иван И.»)
    DEBT_MATCH = "debt_match"      # это возврат долга? чей?
    MERGE = "merge"                # это та же операция, что записана вручную?
    TRANSFER = "transfer"          # это перевод между своими?


class HintCode(StrEnum):
    CREDIT_FEE = "credit_fee"              # «переведи своими деньгами — сэкономишь комиссию»
    DUPLICATE_SUBSCRIPTION = "duplicate_subscription"
    LIMIT = "limit"                        # лимит близко / превышен
    OBLIGATION_DUE = "obligation_due"      # скоро обязательный платёж
    PROMISE_DUE = "promise_due"            # сегодня/скоро обещали вернуть
    PROMISE_OVERDUE = "promise_overdue"
    REVIEW_PENDING = "review_pending"      # есть непонятные операции
    RATE_MANUAL = "rate_manual"            # действует ручной курс
    BACKUP_OLD = "backup_old"              # резервной копии больше 7 дней


class HintLevel(StrEnum):
    INFO = "info"
    WARN = "warn"
    ALERT = "alert"


class CalendarKind(StrEnum):
    INCOME = "income"
    OBLIGATION = "obligation"
    PROMISE = "promise"
    PURCHASE = "purchase"


class AuthMode(StrEnum):
    LOCAL = "local"            # без входа, слушает только 127.0.0.1
    LAN_PIN = "lan_pin"        # домашняя сеть: PIN → подписанная кука
    CF_ACCESS = "cf_access"    # сервер: JWT Cloudflare Access
    TELEGRAM = "telegram"      # Mini App: подпись initData


class Actor(StrEnum):
    WEB = "web"
    MINIAPP = "miniapp"
    BOT = "bot"
    IMPORT = "import"
    MIGRATION = "migration"
    SYSTEM = "system"


# значки, которые можно дать категории: имена из набора интерфейса (web/js/icons.js)
CATEGORY_ICONS = (
    "utensils", "coffee", "cart", "gift", "bus", "car", "plane", "home", "users", "user", "heart", "pill",
    "stethoscope", "scissors", "shirt", "bag", "laptop", "monitor", "smartphone", "phone", "bot", "gamepad",
    "ticket", "cloud", "graduation", "landmark", "bank", "card", "banknote", "coins", "wallet", "wallet2",
    "handCoins", "piggy", "percent", "receipt", "briefcase", "puzzle", "trend", "chart", "target", "zap",
    "star", "sparkle", "shield", "lock", "clock", "calendar", "bell", "bulb", "camera", "file", "folder",
    "archive", "inbox", "send", "repeat", "leaf", "box", "found", "help", "sun", "moon",
)
