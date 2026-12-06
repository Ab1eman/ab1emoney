"""План: обязательные и годовые платежи, ожидаемые доходы, покупки, лимиты, «отложил» (§4.7)."""
from __future__ import annotations

import re
import sqlite3
from datetime import date, timedelta

from budget import money, timeutil
from budget.errors import ApiError, ErrorCode
from budget.services import categories, common, rates

PAY_WINDOW_DAYS = 5
SAVINGS_KINDS = ("crypto", "savings")


def _today_rate(conn: sqlite3.Connection, currency: str) -> int:
    return rates.rate_e4(conn, currency, timeutil.today())


def _kgs(conn: sqlite3.Connection, amount: int | None, currency: str) -> int | None:
    return None if amount is None else money.convert(amount, currency, _today_rate(conn, currency))


def _check_date(value: str | None, field: str) -> None:
    if value:
        try:
            date.fromisoformat(value)
        except ValueError as exc:
            raise common.invalid({field: "нет такой даты"}) from exc


def check_month(value: str, field: str = "month") -> str:
    try:
        timeutil.parse_month(value)
    except ValueError as exc:
        raise common.invalid({field: "нужен месяц вида 2026-12"}) from exc
    return value


# ------------------------------------------------------------------ обязательные платежи
def due_in(ob: dict, month: str) -> date | None:
    """Срок платежа в месяце month или None, если в этом месяце его нет."""
    if ob["kind"] == "monthly" and ob["day_of_month"]:
        due = timeutil.clamp_day(month, ob["day_of_month"])
    elif ob["kind"] == "yearly" and ob["month_of_year"] == int(month[5:]) and ob["day_of_month"]:
        due = timeutil.clamp_day(month, ob["day_of_month"])
    elif ob["kind"] == "once" and (ob["due_date"] or "")[:7] == month:
        due = date.fromisoformat(ob["due_date"])
    else:
        return None
    if ob["active_from"] and str(due) < ob["active_from"]:
        return None
    if ob["active_to"] and str(due) > ob["active_to"]:
        return None
    return due


def payment_state(conn: sqlite3.Connection, ob: dict, month: str) -> str | None:
    """'paid' | 'skipped' | None. Отметка владельца главнее; иначе ищем операцию ±5 дней от срока."""
    row = common.row(conn, "SELECT status FROM obligation_payments WHERE obligation_id=? AND period=?",
                     (ob["id"], month))
    if row:
        return row["status"]
    due = due_in(ob, month)
    if not due or not ob["category_id"]:
        return None
    found = common.rows(
        conn, "SELECT o.merchant, o.comment, o.source, o.amount_kgs, c.in_avg FROM operations o "
              "JOIN categories c ON c.id=o.category_id WHERE o.deleted_at IS NULL AND o.type='expense' "
              "AND o.amount<0 AND o.category_id=? AND o.day BETWEEN ? AND ?",
        (ob["category_id"], str(due - timedelta(days=PAY_WINDOW_DAYS)), str(due + timedelta(days=PAY_WINDOW_DAYS))))
    expected = _kgs(conn, ob["amount"], ob["currency"])
    pattern = None
    if ob["match_pattern"]:
        try:
            pattern = re.compile(ob["match_pattern"], re.IGNORECASE)
        except re.error:
            pattern = None
    for op in found:
        if pattern and pattern.search(f"{op['merchant'] or ''} {op['comment'] or ''}"):
            return "paid"
        # запись с телефона без названия: своя категория платежа (не входит в средние) и сумма ±25%
        own_category = op["in_avg"] == 0
        if op["source"] in ("manual", "bot", "template") and own_category and expected \
                and abs(-op["amount_kgs"] - expected) * 4 <= expected:
            return "paid"
    return None


def next_due(conn: sqlite3.Connection, ob: dict) -> str | None:
    today = timeutil.today()
    earliest = today - timedelta(days=PAY_WINDOW_DAYS)
    if ob["kind"] == "once":
        month = (ob["due_date"] or "")[:7]
        return ob["due_date"] if month and not payment_state(conn, ob, month) else None
    if ob["kind"] == "yearly":
        months = [f"{today.year + k:04d}-{ob['month_of_year']:02d}" for k in range(0, 3)] if ob["month_of_year"] else []
    else:
        months = [timeutil.add_months(timeutil.current_month(), k) for k in range(0, 14)]
    for month in months:
        due = due_in(ob, month)
        if due and due >= earliest and not payment_state(conn, ob, month):
            return str(due)
    return None


def obligation_out(conn: sqlite3.Connection, ob: dict) -> dict:
    today = timeutil.today()
    if ob["kind"] == "yearly":
        period = f"{today.year:04d}-{(ob['month_of_year'] or 1):02d}"
    elif ob["kind"] == "once":
        period = (ob["due_date"] or str(today))[:7]
    else:
        period = timeutil.current_month()
    return {"id": ob["id"], "title": ob["title"], "kind": ob["kind"], "amount": ob["amount"],
            "currency": ob["currency"], "amount_kgs": _kgs(conn, ob["amount"], ob["currency"]),
            "day_of_month": ob["day_of_month"], "month_of_year": ob["month_of_year"], "due_date": ob["due_date"],
            "category_id": ob["category_id"], "account_id": ob["account_id"], "mandatory": bool(ob["mandatory"]),
            "active_from": ob["active_from"], "active_to": ob["active_to"], "note": ob["note"],
            "next_due": next_due(conn, ob), "paid_this_period": payment_state(conn, ob, period) == "paid",
            "include_in_forecast": bool(ob["include_in_forecast"]), "version": ob["version"]}


def obligation_rows(conn: sqlite3.Connection) -> list[dict]:
    return common.rows(conn, "SELECT * FROM obligations ORDER BY id")


def list_obligations(conn: sqlite3.Connection) -> list[dict]:
    return [obligation_out(conn, ob) for ob in obligation_rows(conn)]


def _check_obligation(conn: sqlite3.Connection, ob: dict) -> None:
    errors = {}
    if ob["kind"] in ("monthly", "yearly") and not (ob.get("day_of_month") and 1 <= ob["day_of_month"] <= 31):
        errors["day_of_month"] = "нужен день месяца 1–31"
    if ob["kind"] == "yearly" and not (ob.get("month_of_year") and 1 <= ob["month_of_year"] <= 12):
        errors["month_of_year"] = "нужен месяц 1–12"
    if ob["kind"] == "once" and not ob.get("due_date"):
        errors["due_date"] = "нужна дата"
    if ob.get("amount") is not None and ob["amount"] <= 0:
        errors["amount"] = "больше нуля или пусто (неизвестна)"
    if ob.get("match_pattern"):
        try:
            re.compile(ob["match_pattern"])
        except re.error:
            errors["match_pattern"] = "неверное регулярное выражение"
    if errors:
        raise common.invalid(errors)
    for key in ("due_date", "active_from", "active_to"):
        _check_date(ob.get(key), key)
    common.require_ref(conn, "categories", ob.get("category_id"), "category_id")
    common.require_ref(conn, "accounts", ob.get("account_id"), "account_id")


def create_obligation(conn: sqlite3.Connection, data: dict, actor: str) -> dict:
    data = dict(data, kind=str(data["kind"]), currency=str(data["currency"]))
    _check_obligation(conn, data)
    now = timeutil.now_ts()
    data.update(mandatory=int(data["mandatory"]), include_in_forecast=int(data.get("include_in_forecast", True)),
                created_at=now, updated_at=now)
    ident = common.insert(conn, "obligations", data)
    common.audit(conn, actor, "obligations", ident, "create")
    return obligation_out(conn, common.get_or_404(conn, "obligations", ident, "obligation"))


def patch_obligation(conn: sqlite3.Connection, ident: int, changes: dict, actor: str) -> dict:
    ob = common.get_or_404(conn, "obligations", ident, "obligation")
    version = changes.pop("version")
    if common.check_version(ob, version, lambda: obligation_out(conn, ob), changes, ("include_in_forecast",)):
        return obligation_out(conn, ob)
    required = ("title", "currency", "mandatory", "kind", "include_in_forecast")
    changes = {k: v for k, v in changes.items() if v is not None or k not in required}
    for key in ("currency", "kind"):
        if key in changes:
            changes[key] = str(changes[key])
    _check_obligation(conn, {**ob, **changes})
    for key in ("mandatory", "include_in_forecast"):
        if key in changes:
            changes[key] = int(changes[key])
    common.update(conn, "obligations", ident, changes, bump_version=True, touch=True)
    common.audit(conn, actor, "obligations", ident, "update", common.diff_of(ob, changes))
    return obligation_out(conn, common.get_or_404(conn, "obligations", ident, "obligation"))


def delete_obligation(conn: sqlite3.Connection, ident: int, actor: str) -> None:
    """Удаляется вместе с отметками «оплачено»; сами операции остаются."""
    ob = common.get_or_404(conn, "obligations", ident, "obligation")
    conn.execute("DELETE FROM obligation_payments WHERE obligation_id=?", (ident,))
    conn.execute("DELETE FROM obligations WHERE id=?", (ident,))
    common.audit(conn, actor, "obligations", ident, "delete", {"title": [ob["title"], None]})


def mark_paid(conn: sqlite3.Connection, ident: int, data: dict, actor: str) -> dict:
    ob = common.get_or_404(conn, "obligations", ident, "obligation")
    period = check_month(data["period"], "period")
    if data.get("operation_id") is not None and not common.scalar(
            conn, "SELECT 1 FROM operations WHERE id=? AND deleted_at IS NULL", (data["operation_id"],)):
        raise common.invalid({"operation_id": "нет такой операции"})
    conn.execute("INSERT INTO obligation_payments (obligation_id, period, status, operation_id) VALUES (?,?,?,?) "
                 "ON CONFLICT(obligation_id, period) DO UPDATE SET status=excluded.status, "
                 "operation_id=excluded.operation_id", (ident, period, data["status"], data.get("operation_id")))
    common.audit(conn, actor, "obligations", ident, "update", {"paid": [period, data["status"]]})
    return obligation_out(conn, ob)


def unmark_paid(conn: sqlite3.Connection, ident: int, period: str, actor: str) -> dict:
    """Снять свою отметку «оплачено» / «пропустить» за период. Нет отметки — не ошибка (офлайн-повтор).

    Если за период есть подходящая операция, платёж всё равно останется оплаченным: это факт из операций.
    """
    ob = common.get_or_404(conn, "obligations", ident, "obligation")
    check_month(period, "period")
    removed = conn.execute("DELETE FROM obligation_payments WHERE obligation_id=? AND period=?",
                           (ident, period)).rowcount
    if removed:
        common.audit(conn, actor, "obligations", ident, "update", {"paid": [period, None]})
    return obligation_out(conn, ob)


# ------------------------------------------------------------------ ожидаемые доходы
def missing_plan_incomes(conn: sqlite3.Connection, months: list[str]) -> list[tuple[dict, str]]:
    """Какие ожидания из планов ещё не созданы. Только текущий и будущие месяцы (до года вперёд)."""
    current = timeutil.current_month()
    horizon = timeutil.add_months(current, 12)
    wanted = [m for m in sorted(set(months)) if current <= m <= horizon]
    if not wanted:
        return []
    out = []
    for p in common.rows(conn, "SELECT * FROM income_plans WHERE active=1 AND recurrence='monthly' "
                               "AND amount IS NOT NULL ORDER BY id"):
        for m in wanted:
            exists = common.scalar(
                conn, "SELECT 1 FROM expected_incomes WHERE client_id=? OR (plan_id=? AND substr(window_from,1,7)=?)",
                (f"plan:{p['id']}:{m}", p["id"], m))
            if not exists:
                out.append((p, m))
    return out


def _insert_expectation(conn: sqlite3.Connection, p: dict, month: str, status: str = "expected") -> int:
    first = timeutil.clamp_day(month, p["day_from"] or 1)
    last = timeutil.clamp_day(month, p["day_to"] or 31)
    now = timeutil.now_ts()
    ident = common.insert(conn, "expected_incomes", {
        "client_id": f"plan:{p['id']}:{month}", "plan_id": p["id"], "source": p["source"], "title": p["title"],
        "amount": p["amount"], "currency": p["currency"], "window_from": str(first),
        "window_to": str(max(first, last)), "account_id": p["account_id"], "note": p["note"], "status": status,
        "created_at": now, "updated_at": now})
    common.audit(conn, "system", "expected_incomes", ident, "create")
    return ident


def create_plan_incomes(conn: sqlite3.Connection, months: list[str]) -> int:
    created = 0
    for p, m in missing_plan_incomes(conn, months):
        _insert_expectation(conn, p, m)
        created += 1
    return created


def income_out(conn: sqlite3.Connection, e: dict) -> dict:
    amount_kgs = None
    if e["status"] == "received" and e["operation_id"]:
        amount_kgs = common.scalar(conn, "SELECT amount_kgs FROM operations WHERE id=? AND deleted_at IS NULL",
                                   (e["operation_id"],))
    if amount_kgs is None:
        amount_kgs = _kgs(conn, e["amount"], e["currency"])
    return {"id": e["id"], "plan_id": e["plan_id"], "source": e["source"], "title": e["title"], "amount": e["amount"],
            "currency": e["currency"], "amount_kgs": amount_kgs, "window_from": e["window_from"],
            "window_to": e["window_to"], "account_id": e["account_id"], "status": e["status"],
            "operation_id": e["operation_id"], "include_in_forecast": bool(e["include_in_forecast"]),
            "note": e["note"], "version": e["version"]}


def income_rows(conn: sqlite3.Connection, month: str | None = None) -> list[dict]:
    if month:
        return common.rows(conn, "SELECT * FROM expected_incomes WHERE substr(window_from,1,7)=? ORDER BY id", (month,))
    return common.rows(conn, "SELECT * FROM expected_incomes ORDER BY window_from, id")


def list_incomes(conn: sqlite3.Connection, month: str | None = None, include_cancelled: bool = False) -> list[dict]:
    """Удалённые (отменённые) ожидания не показываются."""
    return [income_out(conn, e) for e in income_rows(conn, month)
            if include_cancelled or e["status"] != "cancelled"]


def delete_income(conn: sqlite3.Connection, ident: int, actor: str) -> None:
    """Ожидание из повторяющегося дохода помечается отменённым (иначе оно создалось бы заново),
    разовое — удаляется. Операция, если деньги уже пришли, остаётся."""
    e = common.get_or_404(conn, "expected_incomes", ident, "expected_income")
    if e["plan_id"]:
        if e["status"] != "cancelled":
            common.update(conn, "expected_incomes", ident, {"status": "cancelled", "operation_id": None},
                          bump_version=True, touch=True)
    else:
        conn.execute("UPDATE promises SET expected_income_id=NULL, trigger=CASE trigger WHEN 'with_income' "
                     "THEN 'date' ELSE trigger END, version=version+1 WHERE expected_income_id=?", (ident,))
        conn.execute("DELETE FROM expected_incomes WHERE id=?", (ident,))
    common.audit(conn, actor, "expected_incomes", ident, "delete", {"title": [e["title"], None]})


# ------------------------------------------------------------------ повторяющиеся доходы
def income_plan_out(p: dict) -> dict:
    return {"id": p["id"], "source": p["source"], "title": p["title"], "amount": p["amount"] or 0,
            "currency": p["currency"], "day_from": p["day_from"] or 1, "day_to": p["day_to"] or p["day_from"] or 31,
            "category_id": p["category_id"], "account_id": p["account_id"], "note": p["note"]}


def list_income_plans(conn: sqlite3.Connection) -> list[dict]:
    return [income_plan_out(p) for p in common.rows(
        conn, "SELECT * FROM income_plans WHERE active=1 AND recurrence='monthly' ORDER BY day_from, id")]


def _income_plan(conn: sqlite3.Connection, ident: int) -> dict:
    p = common.get_or_404(conn, "income_plans", ident, "income_plan")
    if not p["active"]:
        raise common.not_found("income_plan", ident)
    return p


def _check_income_plan(conn: sqlite3.Connection, p: dict) -> None:
    errors = {}
    if not p["amount"] or p["amount"] <= 0:
        errors["amount"] = "больше нуля"
    if p["day_to"] < p["day_from"]:
        errors["day_to"] = "конец окна раньше начала"
    if errors:
        raise common.invalid(errors)
    common.require_ref(conn, "categories", p.get("category_id"), "category_id")
    common.require_ref(conn, "accounts", p.get("account_id"), "account_id")


def create_income_plan(conn: sqlite3.Connection, data: dict, actor: str) -> dict:
    data = dict(data, currency=str(data["currency"]))
    data["day_to"] = data.get("day_to") or data["day_from"]
    _check_income_plan(conn, data)
    if data.get("category_id") is None:
        data["category_id"] = (categories.income_by_source(conn, data["source"])
                               or categories.id_by_code(conn, "income.other"))
    ident = common.insert(conn, "income_plans", dict(data, recurrence="monthly", active=1))
    month = timeutil.current_month()
    if timeutil.clamp_day(month, data["day_to"]) < timeutil.today():
        # окно этого месяца уже прошло — не ждём деньги задним числом, начинаем со следующего
        _insert_expectation(conn, _income_plan(conn, ident), month, status="cancelled")
    common.audit(conn, actor, "income_plans", ident, "create")
    return income_plan_out(_income_plan(conn, ident))


def _future_expectations(conn: sqlite3.Connection, plan_id: int) -> list[dict]:
    return common.rows(conn, "SELECT * FROM expected_incomes WHERE plan_id=? AND status='expected' "
                             "AND substr(window_from,1,7)>=? ORDER BY id", (plan_id, timeutil.current_month()))


def _edited_by_owner(conn: sqlite3.Connection, ident: int) -> bool:
    return bool(common.scalar(conn, "SELECT 1 FROM audit_log WHERE entity='expected_incomes' AND entity_id=? "
                                    "AND action='update' AND actor IN ('web','miniapp','bot')", (ident,)))


def patch_income_plan(conn: sqlite3.Connection, ident: int, changes: dict, actor: str) -> dict:
    """Меняет и будущие ожидания из этого плана, кроме тех, что владелец правил отдельно."""
    old = _income_plan(conn, ident)
    changes = {k: v for k, v in changes.items() if v is not None or k in ("category_id", "account_id", "note")}
    if "currency" in changes:
        changes["currency"] = str(changes["currency"])
    new = {**old, **changes}
    new["day_from"], new["day_to"] = new["day_from"] or 1, new["day_to"] or new["day_from"] or 31
    if "day_from" in changes and "day_to" not in changes and new["day_to"] < new["day_from"]:
        new["day_to"] = changes["day_to"] = new["day_from"]
    _check_income_plan(conn, new)
    common.update(conn, "income_plans", ident, changes)
    common.audit(conn, actor, "income_plans", ident, "update", common.diff_of(old, changes))
    for e in _future_expectations(conn, ident):
        if _edited_by_owner(conn, e["id"]):
            continue
        month = e["window_from"][:7]
        update = {"title": new["title"], "amount": new["amount"], "currency": new["currency"],
                  "source": new["source"], "account_id": new["account_id"], "note": new["note"],
                  "window_from": str(timeutil.clamp_day(month, new["day_from"])),
                  "window_to": str(timeutil.clamp_day(month, new["day_to"]))}
        update = {k: v for k, v in update.items() if e[k] != v}
        if update:
            common.update(conn, "expected_incomes", e["id"], update, bump_version=True, touch=True)
    return income_plan_out(_income_plan(conn, ident))


def delete_income_plan(conn: sqlite3.Connection, ident: int, actor: str) -> None:
    """Повторяющийся доход выключается; будущие ещё не пришедшие ожидания убираются, прошлые остаются."""
    old = _income_plan(conn, ident)
    common.update(conn, "income_plans", ident, {"active": 0})
    for e in _future_expectations(conn, ident):
        common.update(conn, "expected_incomes", e["id"], {"status": "cancelled"}, bump_version=True, touch=True)
    common.audit(conn, actor, "income_plans", ident, "delete", {"title": [old["title"], None]})


def _check_income(conn: sqlite3.Connection, e: dict) -> None:
    for key in ("window_from", "window_to"):
        _check_date(e[key], key)
    if e["window_from"] > e["window_to"]:
        raise common.invalid({"window_to": "конец окна раньше начала"})
    if e["amount"] <= 0:
        raise common.invalid({"amount": "больше нуля"})
    common.require_ref(conn, "accounts", e.get("account_id"), "account_id")


def create_income(conn: sqlite3.Connection, data: dict, actor: str) -> tuple[dict, bool]:
    existing = common.row(conn, "SELECT * FROM expected_incomes WHERE client_id=?", (data["client_id"],))
    if existing:
        return income_out(conn, existing), True
    data = dict(data, currency=str(data["currency"]))
    _check_income(conn, data)
    now = timeutil.now_ts()
    data.update(include_in_forecast=int(data["include_in_forecast"]), created_at=now, updated_at=now)
    ident = common.insert(conn, "expected_incomes", data)
    common.audit(conn, actor, "expected_incomes", ident, "create")
    return income_out(conn, common.get_or_404(conn, "expected_incomes", ident, "expected_income")), False


def patch_income(conn: sqlite3.Connection, ident: int, changes: dict, actor: str) -> dict:
    e = common.get_or_404(conn, "expected_incomes", ident, "expected_income")
    version = changes.pop("version")
    if common.check_version(e, version, lambda: income_out(conn, e), changes, ("include_in_forecast",)):
        return income_out(conn, e)
    changes = {k: v for k, v in changes.items() if v is not None or k in ("account_id", "note")}
    for key in ("currency", "status"):
        if key in changes:
            changes[key] = str(changes[key])
    _check_income(conn, {**e, **changes})
    if "include_in_forecast" in changes:
        changes["include_in_forecast"] = int(changes["include_in_forecast"])
    if changes.get("status") in ("expected", "cancelled"):
        changes["operation_id"] = None
    common.update(conn, "expected_incomes", ident, changes, bump_version=True, touch=True)
    common.audit(conn, actor, "expected_incomes", ident, "update", common.diff_of(e, changes))
    return income_out(conn, common.get_or_404(conn, "expected_incomes", ident, "expected_income"))


def income_category(conn: sqlite3.Connection, e: dict) -> int | None:
    if e["plan_id"]:
        found = common.scalar(conn, "SELECT category_id FROM income_plans WHERE id=?", (e["plan_id"],))
        if found:
            return found
    return categories.income_by_source(conn, e["source"]) or categories.id_by_code(conn, "income.other")


def recorded_incomes(conn: sqlite3.Connection, e: dict) -> list[dict]:
    """T4-4 / T5-R1: все живые доходы, которые подходят под ожидание, но ещё не закрыли ни одно ожидание.
    Подходит: та же категория (план или источник ожидания), та же валюта (исходная или счёта), сумма ±15%,
    день — с 1-го числа месяца окна до конца окна + 3 дня. Порядок — самый похожий первым (ближе по сумме,
    потом по дате к окну). Одна строка — однозначно; больше — решает человек."""
    category = income_category(conn, e)
    start = e["window_from"][:8] + "01"
    end = str(date.fromisoformat(e["window_to"]) + timedelta(days=3))
    found = []
    for op in common.rows(conn, "SELECT * FROM operations o WHERE o.type='income' AND o.deleted_at IS NULL "
                                "AND o.is_fee=0 AND o.category_id=? AND o.day BETWEEN ? AND ? AND NOT EXISTS "
                                "(SELECT 1 FROM expected_incomes x WHERE x.operation_id=o.id AND x.status='received') "
                                "ORDER BY o.ts, o.id", (category, start, end)):
        amount = op["orig_amount"] if op["orig_currency"] == e["currency"] else (
            op["amount"] if op["currency"] == e["currency"] else None)
        if amount is not None and abs(amount - e["amount"]) * 100 <= e["amount"] * 15:
            day = date.fromisoformat(op["day"])
            away = max((date.fromisoformat(e["window_from"]) - day).days,
                       (day - date.fromisoformat(e["window_to"])).days, 0)
            found.append((abs(amount - e["amount"]), away, op))
    found.sort(key=lambda x: (x[0], x[1]))
    return [op for _, _, op in found]


def recorded_income_for(conn: sqlite3.Connection, e: dict) -> dict | None:
    """«Записан ли уже доход по этому ожиданию?» (T4-4, T5-R1) → самая похожая живая операция дохода или None.
    Спрашивают прогноз (предупреждение income_maybe_received), бот перед «Пришло» и напоминаниями. e — строка
    expected_incomes (dict). Привязать найденное — receive_income(conn, e["id"], {"operation_id": op["id"]}, actor)."""
    found = recorded_incomes(conn, e)
    return found[0] if found else None


def mark_received(conn: sqlite3.Connection, ident: int, operation_id: int, actor: str) -> None:
    common.update(conn, "expected_incomes", ident, {"status": "received", "operation_id": operation_id},
                  bump_version=True, touch=True)
    common.audit(conn, actor, "expected_incomes", ident, "update", {"status": ["expected", "received"]})


def receive_income(conn: sqlite3.Connection, ident: int, data: dict, actor: str) -> dict:
    """«Пришло»: привязать существующую операцию дохода или создать её."""
    from budget.services import operations

    e = common.get_or_404(conn, "expected_incomes", ident, "expected_income")
    if e["status"] != "expected":
        raise ApiError(ErrorCode.IMPORT_STATE, "Этот доход уже отмечен.", {"status": e["status"]})
    op_id = data.get("operation_id")
    if op_id is not None:
        op = common.row(conn, "SELECT * FROM operations WHERE id=? AND deleted_at IS NULL", (op_id,))
        if not op or op["type"] != "income":
            raise common.invalid({"operation_id": "нужна операция дохода"})
        if common.scalar(conn, "SELECT 1 FROM expected_incomes WHERE operation_id=? AND status='received'", (op_id,)):
            raise common.invalid({"operation_id": "эта операция уже закрыла другое ожидание"})
    else:
        if not data.get("client_id"):
            raise common.invalid({"client_id": "нужен, чтобы создать операцию без дублей"})
        account_id = data.get("account_id") or e["account_id"]
        if not account_id:
            raise common.invalid({"account_id": "куда пришли деньги?"})
        account = common.require_ref(conn, "accounts", account_id, "account_id")
        amount, currency = data.get("amount"), data.get("currency")
        if amount is None:
            if account["currency"] != e["currency"]:
                raise common.invalid({"amount": f"счёт в {account['currency']} — напиши, сколько пришло"})
            amount, currency = e["amount"], None
        created, _ = operations.create(conn, {
            "client_id": data["client_id"], "ts": data.get("ts"), "account_id": account_id, "amount": amount,
            "currency": currency,
            "type": "income", "category_id": income_category(conn, e), "person_id": None, "merchant": e["title"],
            "comment": None, "one_off": False, "fee": 0, "fee_to_debt": None, "counter_account_id": None,
            "counter_amount": None, "source": "bot" if actor == "bot" else "manual"}, actor)
        op_id = created["operation"]["id"]
    mark_received(conn, ident, op_id, actor)
    return income_out(conn, common.get_or_404(conn, "expected_incomes", ident, "expected_income"))


# ------------------------------------------------------------------ покупки
def purchase_out(conn: sqlite3.Connection, p: dict) -> dict:
    return {"id": p["id"], "title": p["title"], "amount": p["amount"], "currency": p["currency"],
            "amount_kgs": _kgs(conn, p["amount"], p["currency"]), "target_month": p["target_month"],
            "category_id": p["category_id"], "person_id": p["person_id"],
            "include_in_forecast": bool(p["include_in_forecast"]), "status": p["status"],
            "operation_id": p["operation_id"], "note": p["note"], "version": p["version"]}


def purchase_rows(conn: sqlite3.Connection) -> list[dict]:
    return common.rows(conn, "SELECT * FROM planned_purchases ORDER BY id")


def list_purchases(conn: sqlite3.Connection) -> list[dict]:
    return [purchase_out(conn, p) for p in purchase_rows(conn)]


def _check_purchase(conn: sqlite3.Connection, p: dict) -> None:
    if p.get("amount") is not None and p["amount"] <= 0:
        raise common.invalid({"amount": "больше нуля или пусто (неизвестна)"})
    if p.get("target_month"):
        check_month(p["target_month"], "target_month")
    common.require_ref(conn, "categories", p.get("category_id"), "category_id")
    common.require_ref(conn, "people", p.get("person_id"), "person_id")
    common.require_ref(conn, "operations", p.get("operation_id"), "operation_id")


def create_purchase(conn: sqlite3.Connection, data: dict, actor: str) -> tuple[dict, bool]:
    existing = common.row(conn, "SELECT * FROM planned_purchases WHERE client_id=?", (data["client_id"],))
    if existing:
        return purchase_out(conn, existing), True
    data = dict(data, currency=str(data["currency"]))
    _check_purchase(conn, data)
    now = timeutil.now_ts()
    data.update(include_in_forecast=int(data["include_in_forecast"]), created_at=now, updated_at=now)
    ident = common.insert(conn, "planned_purchases", data)
    common.audit(conn, actor, "planned_purchases", ident, "create")
    return purchase_out(conn, common.get_or_404(conn, "planned_purchases", ident, "purchase")), False


def patch_purchase(conn: sqlite3.Connection, ident: int, changes: dict, actor: str) -> dict:
    p = common.get_or_404(conn, "planned_purchases", ident, "purchase")
    version = changes.pop("version")
    if common.check_version(p, version, lambda: purchase_out(conn, p), changes, ("include_in_forecast",)):
        return purchase_out(conn, p)
    required = ("title", "currency", "include_in_forecast", "status")
    changes = {k: v for k, v in changes.items() if v is not None or k not in required}
    for key in ("currency", "status"):
        if key in changes:
            changes[key] = str(changes[key])
    _check_purchase(conn, {**p, **changes})
    if "include_in_forecast" in changes:
        changes["include_in_forecast"] = int(changes["include_in_forecast"])
    common.update(conn, "planned_purchases", ident, changes, bump_version=True, touch=True)
    common.audit(conn, actor, "planned_purchases", ident, "update", common.diff_of(p, changes))
    return purchase_out(conn, common.get_or_404(conn, "planned_purchases", ident, "purchase"))


def delete_purchase(conn: sqlite3.Connection, ident: int, actor: str) -> None:
    p = common.get_or_404(conn, "planned_purchases", ident, "purchase")
    conn.execute("DELETE FROM planned_purchases WHERE id=?", (ident,))
    common.audit(conn, actor, "planned_purchases", ident, "delete", {"title": [p["title"], None]})


# ------------------------------------------------------------------ лимиты (мягкие: только предупреждают)
def limit_scope(conn: sqlite3.Connection, lim: dict) -> tuple[str, str, str]:
    if lim["group_id"] is not None:
        g = common.row(conn, "SELECT code, name FROM category_groups WHERE id=?", (lim["group_id"],))
        return "group", g["code"], g["name"]
    c = common.row(conn, "SELECT code, name FROM categories WHERE id=?", (lim["category_id"],))
    return "category", c["code"], c["name"]


def limit_out(conn: sqlite3.Connection, lim: dict) -> dict:
    scope, code, name = limit_scope(conn, lim)
    return {"id": lim["id"], "scope": scope, "group_id": lim["group_id"], "category_id": lim["category_id"],
            "code": code, "name": name, "month": lim["month"], "amount": lim["amount"], "warn_pct": lim["warn_pct"]}


def list_limits(conn: sqlite3.Connection) -> list[dict]:
    return [limit_out(conn, x) for x in common.rows(conn, "SELECT * FROM limits ORDER BY id")]


def _check_limit(conn: sqlite3.Connection, data: dict, ident: int | None = None) -> None:
    if (data.get("group_id") is None) == (data.get("category_id") is None):
        raise common.invalid({"group_id": "нужно ровно одно: группа или категория"})
    if data["amount"] <= 0:
        raise common.invalid({"amount": "больше нуля"})
    if not 1 <= data["warn_pct"] <= 100:
        raise common.invalid({"warn_pct": "от 1 до 100"})
    if data.get("month"):
        check_month(data["month"])
    common.require_ref(conn, "category_groups", data.get("group_id"), "group_id")
    common.require_ref(conn, "categories", data.get("category_id"), "category_id")
    twin = common.scalar(conn, "SELECT id FROM limits WHERE group_id IS ? AND category_id IS ? AND month IS ? "
                               "AND id<>?", (data.get("group_id"), data.get("category_id"), data.get("month"),
                                             ident or 0))
    if twin:
        raise common.invalid({"group_id": "такой лимит уже есть — измени его"})


def create_limit(conn: sqlite3.Connection, data: dict, actor: str) -> dict:
    _check_limit(conn, data)
    now = timeutil.now_ts()
    ident = common.insert(conn, "limits", dict(data, created_at=now, updated_at=now))
    common.audit(conn, actor, "limits", ident, "create")
    return limit_out(conn, common.get_or_404(conn, "limits", ident, "limit"))


def replace_limit(conn: sqlite3.Connection, ident: int, data: dict, actor: str) -> dict:
    old = common.get_or_404(conn, "limits", ident, "limit")
    _check_limit(conn, data, ident)
    common.update(conn, "limits", ident, data, touch=True)
    common.audit(conn, actor, "limits", ident, "update", common.diff_of(old, data))
    return limit_out(conn, common.get_or_404(conn, "limits", ident, "limit"))


def delete_limit(conn: sqlite3.Connection, ident: int, actor: str) -> None:
    common.get_or_404(conn, "limits", ident, "limit")
    conn.execute("DELETE FROM limits WHERE id=?", (ident,))
    common.audit(conn, actor, "limits", ident, "delete")


def effective_limits(conn: sqlite3.Connection, month: str) -> list[dict]:
    """Лимит конкретного месяца перекрывает «каждый месяц» для той же группы/категории."""
    chosen: dict[tuple, dict] = {}
    for lim in common.rows(conn, "SELECT * FROM limits WHERE month IS NULL OR month=? ORDER BY month IS NOT NULL, id",
                           (month,)):
        chosen[(lim["group_id"], lim["category_id"])] = lim
    return sorted(chosen.values(), key=lambda x: x["id"])


def limit_status(conn: sqlite3.Connection, lim: dict, month: str) -> dict:
    scope, code, name = limit_scope(conn, lim)
    column = "group_code" if scope == "group" else "category_code"
    spent = -common.scalar(conn, f"SELECT COALESCE(SUM(amount_kgs),0) FROM v_ops WHERE type='expense' "  # noqa: S608
                                 f"AND month=? AND {column}=?", (month, code))
    pct = money.div_round(100 * spent, lim["amount"])
    state = "over" if spent > lim["amount"] else "warn" if pct >= lim["warn_pct"] else "ok"
    return {"limit_id": lim["id"], "scope": scope, "code": code, "name": name, "limit": lim["amount"],
            "spent": spent, "left": lim["amount"] - spent, "pct": max(pct, 0), "state": state}


def limits_status(conn: sqlite3.Connection, month: str) -> dict:
    return {"month": month, "items": [limit_status(conn, x, month) for x in effective_limits(conn, month)]}


def limit_warnings(conn: sqlite3.Connection, month: str, category_id: int | None) -> list[dict]:
    if not category_id:
        return []
    group_id = common.scalar(conn, "SELECT group_id FROM categories WHERE id=?", (category_id,))
    out = []
    month_text = timeutil.MONTHS_ACC[int(month[5:]) - 1]
    for lim in effective_limits(conn, month):
        if lim["category_id"] != category_id and lim["group_id"] != group_id:
            continue
        st = limit_status(conn, lim, month)
        if st["state"] != "ok":
            out.append({"code": "limit", "ref": {"entity": "limit", "id": lim["id"]},
                        "text": f"{st['name']}: потрачено {st['pct']}% лимита на {month_text}."})
    return out


# ------------------------------------------------------------------ «отложил»
def saved_for(conn: sqlite3.Connection, month: str) -> tuple[int, str]:
    """(сколько отложил, откуда): ввод владельца, иначе остаток накоплений; прошлые месяцы — 0.

    T4-1: остаток накоплений вычитается из (а) только за те счета, что в неё вошли (in_forecast) —
    деньги выключенного из прогноза счёта в (а) не входят, второй раз их не вычитают (решение 9).
    """
    from budget.services import accounts

    row = common.row(conn, "SELECT saved_amount FROM month_plans WHERE month=?", (month,))
    if row:
        return row["saved_amount"], "manual"
    if month < timeutil.current_month():
        return 0, "savings_balance"
    total = 0
    for acc in common.rows(conn, "SELECT * FROM accounts WHERE is_archived=0 AND in_forecast=1 "
                                 "AND kind IN (?,?)", SAVINGS_KINDS):
        total += accounts.account_out(conn, acc)["balance_kgs"]
    return max(total, 0), "savings_balance"


def set_month_plan(conn: sqlite3.Connection, month: str, saved_amount: int | None, actor: str) -> None:
    check_month(month)
    if saved_amount is None:
        conn.execute("DELETE FROM month_plans WHERE month=?", (month,))
    else:
        if saved_amount < 0:
            raise common.invalid({"saved_amount": "не меньше нуля"})
        conn.execute("INSERT INTO month_plans (month, saved_amount, updated_at) VALUES (?,?,?) "
                     "ON CONFLICT(month) DO UPDATE SET saved_amount=excluded.saved_amount, "
                     "updated_at=excluded.updated_at", (month, saved_amount, timeutil.now_ts()))
    common.audit(conn, actor, "month_plans", int(month.replace("-", "")), "update",
                 {"saved_amount": [None, saved_amount]})
