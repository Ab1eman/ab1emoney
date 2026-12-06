"""Операции: проверки и знаки (§4.6), авто-комиссия (§6.9), ноги перевода, связь с долгом,
предупреждения (§5.4), мягкое удаление, audit_log."""
from __future__ import annotations

import base64
import json
import sqlite3
from datetime import date, datetime, timedelta

from budget import money, timeutil
from budget.errors import ApiError, ErrorCode
from budget.services import categories, common, debts, people, places, rates, settings

CATEGORY_TYPES = {"expense": "expense", "income": "income"}   # тип → вид группы категорий
PERSON_REQUIRED = ("loan_out", "loan_back")
LEG_TYPES = ("transfer", "saving")
SAVINGS_KINDS = ("crypto", "savings")
POSITIVE_ONLY = ("income", "loan_back", "inflow")
NEGATIVE_ONLY = ("loan_out", "saving")
FEE_CATEGORY = "bank.fee3"
MAX_AMOUNT = 10_000_000_000   # T5-15: 100 млн в валюте записи — больше в личном бюджете не бывает (опечатка)

SELECT = """
SELECT o.*, a.name AS account_name, c.code AS category_code, c.name AS category_name,
       g.code AS group_code, g.name AS group_name, p.display_name AS person_name,
       (SELECT f.id FROM operations f WHERE f.parent_id = o.id AND f.is_fee = 1
          AND (f.deleted_at IS NULL) = (o.deleted_at IS NULL) ORDER BY f.id LIMIT 1) AS fee_operation_id,
       (EXISTS (SELECT 1 FROM operations f WHERE f.parent_id = o.id AND f.is_fee = 1
                  AND (f.deleted_at IS NULL) = (o.deleted_at IS NULL))
        OR (o.type = 'loan_out' AND EXISTS (SELECT 1 FROM debt_events e WHERE e.id = o.debt_event_id
                                              AND e.includes_fee = 1))) AS credit_fee
FROM operations o
JOIN accounts a ON a.id = o.account_id
LEFT JOIN categories c ON c.id = o.category_id
LEFT JOIN category_groups g ON g.id = c.group_id
LEFT JOIN people p ON p.id = o.person_id
"""

OUT_KEYS = ("id", "client_id", "ts", "day", "month", "account_id", "account_name", "amount", "currency", "rate_e4",
            "amount_kgs", "type", "category_id", "category_code", "category_name", "group_code", "group_name",
            "person_id", "person_name", "merchant", "comment", "parent_id", "is_fee", "fee_operation_id",
            "transfer_group", "one_off", "source", "import_id", "status", "question", "debt_event_id",
            "created_at", "updated_at", "deleted_at", "version", "orig_amount", "orig_currency", "orig_rate_e4",
            "credit_fee", "place_key", "place_name")


def op_out(r: dict) -> dict:
    out = {k: r[k] for k in OUT_KEYS}
    out["is_fee"] = bool(out["is_fee"])
    out["one_off"] = bool(out["one_off"])
    out["credit_fee"] = bool(out["credit_fee"])
    return out


def with_places(conn: sqlite3.Connection, found: list[dict], resolver: places.Resolver | None = None) -> list[dict]:
    """Дописать строкам операций место (place_key, place_name) — для ленты и карточек (п. 20)."""
    resolver = resolver or places.Resolver(conn)
    for r in found:
        r["place_key"], r["place_name"] = resolver.of_operation(r)
    return found


def get_row(conn: sqlite3.Connection, op_id: int) -> dict:
    r = common.row(conn, SELECT + " WHERE o.id = ?", (op_id,))
    if not r:
        raise common.not_found("operation", op_id)
    return with_places(conn, [r])[0]


def get_out(conn: sqlite3.Connection, op_id: int) -> dict:
    return op_out(get_row(conn, op_id))


# ------------------------------------------------------------------ список
def encode_cursor(ts: str, ident: int) -> str:
    raw = json.dumps({"ts": ts, "id": ident}, separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_cursor(cursor: str) -> tuple[str, int]:
    try:
        data = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
        return str(data["ts"]), int(data["id"])
    except (ValueError, KeyError, TypeError) as exc:
        raise common.invalid({"cursor": "испорченный курсор"}) from exc


def _in(column: str, values: list) -> tuple[str, list]:
    return f"{column} IN ({','.join('?' * len(values))})", values


def list_ops(conn: sqlite3.Connection, f: dict, limit: int = 100, cursor: str | None = None) -> dict:
    where, args = [], []
    if not f.get("include_deleted") and not f.get("updated_since"):
        where.append("o.deleted_at IS NULL")
    for key, sql in (("month", "o.month = ?"), ("from", "o.day >= ?"), ("to", "o.day <= ?"),
                     ("status", "o.status = ?"), ("source", "o.source = ?")):
        if f.get(key):
            where.append(sql)
            args.append(f[key])
    if f.get("type"):
        clause, vals = _in("o.type", [t.strip() for t in str(f["type"]).split(",") if t.strip()])
        where.append(clause)
        args += vals
    if f.get("group"):
        where.append("g.code = ?")
        args.append(f["group"])
    for key, id_col, code_col in (("category", "o.category_id", "c.code"), ("account", "o.account_id", "a.code")):
        value = f.get(key)
        if value not in (None, ""):
            where.append(f"{id_col} = ?" if str(value).isdigit() else f"{code_col} = ?")
            args.append(int(value) if str(value).isdigit() else value)
    if f.get("person") is not None:
        where.append("o.person_id = ?")
        args.append(f["person"])
    if f.get("place"):
        resolver = places.Resolver(conn)
        ids = [r["id"] for r in common.rows(conn, "SELECT id, type, person_id, is_fee, merchant FROM operations "
                                                  "WHERE type='expense' AND person_id IS NULL AND is_fee=0")
               if resolver.of_operation(r)[0] == f["place"]]
        where.append(f"o.id IN ({','.join('?' * len(ids))})" if ids else "0")
        args += ids
    if f.get("q"):
        needle = f["q"].lower().replace("ё", "е").replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        where.append("(lower_u(o.merchant) LIKE ? ESCAPE '\\' OR lower_u(o.comment) LIKE ? ESCAPE '\\')")
        args += [f"%{needle}%"] * 2
    if f.get("updated_since"):
        where.append("o.updated_at > ?")
        args.append(f["updated_since"])
    base = " WHERE " + " AND ".join(where) if where else ""
    total = common.scalar(conn, "SELECT COUNT(*) FROM operations o JOIN accounts a ON a.id=o.account_id "
                                "LEFT JOIN categories c ON c.id=o.category_id "
                                "LEFT JOIN category_groups g ON g.id=c.group_id" + base, args)
    if cursor:
        ts, ident = decode_cursor(cursor)
        base += (" AND " if where else " WHERE ") + "(o.ts < ? OR (o.ts = ? AND o.id < ?))"
        args = args + [ts, ts, ident]
    found = common.rows(conn, SELECT + base + " ORDER BY o.ts DESC, o.id DESC LIMIT ?", args + [limit + 1])
    more = len(found) > limit
    found = found[:limit]
    return {"items": [op_out(r) for r in with_places(conn, found)],
            "next_cursor": encode_cursor(found[-1]["ts"], found[-1]["id"]) if more else None, "total": total}


def other_for_person(conn: sqlite3.Connection, person_id: int, limit: int = 5000) -> list[dict]:
    found = common.rows(conn, SELECT + " WHERE o.person_id=? AND o.deleted_at IS NULL AND o.type NOT IN "
                                       "('loan_out','loan_back','my_debt') ORDER BY o.ts DESC, o.id DESC LIMIT ?",
                        (person_id, limit))
    return [op_out(r) for r in with_places(conn, found)]


# ------------------------------------------------------------------ проверки
def debt_kind(op_type: str, amount: int, person_id: int | None) -> str | None:
    """Какая запись в журнале долгов соответствует операции."""
    if not person_id:
        return None
    if op_type == "loan_out":
        return "lent"
    if op_type == "loan_back":
        return "repaid"
    if op_type == "my_debt":
        return "borrowed" if amount > 0 else "repaid_by_me"
    return None


def check_fields(op_type: str, amount: int, category: dict | None, person_id: int | None, status: str,
                 *, is_leg: bool = False) -> dict[str, str]:
    errors: dict[str, str] = {}
    if amount == 0:
        errors["amount"] = "не может быть 0"
    elif abs(amount) > MAX_AMOUNT:
        errors["amount"] = "слишком большая сумма — проверь, не лишние ли цифры"
    elif not is_leg and op_type in POSITIVE_ONLY and amount < 0:
        errors["amount"] = "для этого типа сумма с плюсом (деньги пришли)"
    elif not is_leg and op_type in NEGATIVE_ONLY and amount > 0:
        errors["amount"] = "для этого типа сумма с минусом (деньги ушли)"
    if op_type in CATEGORY_TYPES:
        if not category:
            if status != "review":
                errors["category_id"] = ("нужна категория для расхода" if op_type == "expense"
                                         else "нужна категория дохода")
        elif category["group_kind"] != CATEGORY_TYPES[op_type]:
            errors["category_id"] = ("это категория дохода" if op_type == "expense" else "это категория расхода")
    if op_type in PERSON_REQUIRED and not person_id and status != "review":
        errors["person_id"] = "нужен человек"
    return errors


def auto_fee(account: dict, op_type: str, amount: int, person_id: int | None, category_code: str | None) -> int:
    """§6.9: включена ли галочка «кредитные средства +3%», если запись о ней не говорит.

    Да — для переводов с кредитки (людям и между своими). Покупки и оплата по QR (без человека) — нет.
    Явное credit_fee или fee в записи всегда главнее: свои деньги с кредитки уходят без комиссии.
    """
    if account["transfer_fee_bp"] <= 0 or amount >= 0 or op_type == "found":
        return 0
    if op_type in (*LEG_TYPES, "loan_out", "for_other") or person_id or category_code == "food.treats":
        return money.fee(amount, account["transfer_fee_bp"])
    return 0


def _no_fee_here() -> ApiError:
    return common.invalid({"credit_fee": "на этом счёте комиссии нет — это не кредитные средства"})


def _account(conn: sqlite3.Connection, account_id: int | None, field: str = "account_id") -> dict:
    account_id = account_id or settings.get(conn, "default_account_id")
    acc = common.require_ref(conn, "accounts", account_id, field)
    if not acc:
        raise common.invalid({field: "счёт не выбран"})
    if acc["is_archived"]:
        raise common.invalid({field: "счёт в архиве"})
    return acc


# ------------------------------------------------------------------ валюта записи (п. 17)
def money_on_account(conn: sqlite3.Connection, account: dict, amount: int, currency: str, day: str,
                     rate_e4: int | None = None) -> dict:
    """Сумма, введённая в currency, на счёте account → поля денег операции.

    amount в ответе — всегда в валюте счёта, amount_kgs — в сомах. Если ввели не в валюте счёта,
    orig_* хранит то, что ввели, и курс пересчёта; введённые сомы в amount_kgs остаются точными.
    rate_e4 — свой курс доллара для этой записи, иначе курс дня (ручной или НБКР).
    """
    own = account["currency"]
    usd = rate_e4 or (rates.rate_e4(conn, "USD", day) if "USD" in (own, currency) else money.RATE_SCALE)
    out = {"orig_amount": None, "orig_currency": None, "orig_rate_e4": None}
    if currency == own:
        rate = usd if own == "USD" else money.RATE_SCALE
        return {**out, "amount": amount, "currency": own, "rate_e4": rate,
                "amount_kgs": money.convert(amount, own, rate)}
    out.update(orig_amount=amount, orig_currency=currency, orig_rate_e4=usd)
    if own == "KGS":                                    # ввели $, счёт в сомах
        som = money.to_kgs(amount, usd)
        return {**out, "amount": som, "currency": own, "rate_e4": money.RATE_SCALE, "amount_kgs": som}
    cents = money.div_round(amount * money.RATE_SCALE, usd)    # ввели сомы, счёт в $
    return {**out, "amount": cents, "currency": own, "rate_e4": usd, "amount_kgs": amount}


def _rate_needs_dollars(rate_e4: int | None, *currencies: str) -> None:
    if rate_e4 is not None and "USD" not in currencies:
        raise common.invalid({"rate_e4": "курс нужен только для долларов"})


def account_for_currency(conn: sqlite3.Connection, currency: str | None) -> int | None:
    """Счёт, когда его не назвали: обычный по умолчанию, а для другой валюты — первый счёт в ней
    ($ — долларовый счёт). Нет такого — остаётся обычный, ядро пересчитает."""
    default = settings.get(conn, "default_account_id")
    if not currency:
        return default
    if common.scalar(conn, "SELECT currency FROM accounts WHERE id=?", (default,)) == currency:
        return default
    return common.scalar(conn, "SELECT id FROM accounts WHERE currency=? AND is_archived=0 ORDER BY sort, id LIMIT 1",
                         (currency,)) or default


def _insert_op(conn: sqlite3.Connection, *, client_id: str, ts: str, account: dict, amount: int, op_type: str,
               source: str, actor: str, category_id: int | None = None, person_id: int | None = None,
               merchant: str | None = None, comment: str | None = None, parent_id: int | None = None,
               is_fee: bool = False, transfer_group: str | None = None, one_off: bool = False,
               debt_event_id: int | None = None, status: str = "ok", question: str | None = None,
               rate_e4: int | None = None, import_id: int | None = None, statement_line_id: int | None = None,
               rule_id: int | None = None, audit: bool = True, converted: dict | None = None) -> int:
    """amount — в валюте счёта. converted — готовые поля денег из money_on_account (тогда amount из них)."""
    if converted is None:
        rate = rate_e4 if rate_e4 and account["currency"] != "KGS" else None
        converted = money_on_account(conn, account, amount, account["currency"], ts[:10], rate)
    amount = converted["amount"]
    now = timeutil.now_ts()
    ident = common.insert(conn, "operations", {
        "client_id": client_id, "ts": ts, "account_id": account["id"], **converted, "type": op_type,
        "category_id": category_id, "person_id": person_id, "merchant": merchant, "comment": comment,
        "parent_id": parent_id, "is_fee": int(is_fee), "transfer_group": transfer_group, "one_off": int(one_off),
        "source": source, "import_id": import_id, "statement_line_id": statement_line_id, "rule_id": rule_id,
        "debt_event_id": debt_event_id, "status": status, "question": question, "created_at": now,
        "updated_at": now})
    if audit:
        common.audit(conn, actor, "operations", ident, "create", {"amount": [None, amount], "type": [None, op_type]})
    return ident


insert_op = _insert_op  # используют импорт и перенос


def insert_fee_child(conn: sqlite3.Connection, *, parent_id: int, client_id: str, ts: str, account: dict, fee: int,
                     merchant: str | None, source: str, actor: str, **extra) -> int:
    category_id = categories.id_by_code(conn, FEE_CATEGORY)
    percent = account["transfer_fee_bp"] / 100
    comment = f"комиссия {percent:g}% за перевод с кредитки" if percent else "комиссия за перевод"
    return _insert_op(conn, client_id=client_id + ":fee", ts=ts, account=account, amount=-fee, op_type="expense",
                      category_id=category_id, merchant=merchant, comment=comment, parent_id=parent_id, is_fee=True,
                      source=source, actor=actor, **extra)


# ------------------------------------------------------------------ предупреждения
def _warnings_for(conn: sqlite3.Connection, op: dict, *, check_income: bool = False) -> list[dict]:
    from budget.services import plan

    out: list[dict] = []
    if op["type"] == "expense":
        out += plan.limit_warnings(conn, op["month"], op["category_id"])
        from budget.services import group_plan          # план по группам (волна 6) — тоже мягко

        out += group_plan.warnings_for(conn, op["month"], op["category_id"])
    dollars = op["currency"] != "KGS" or op["orig_currency"]
    if dollars and rates.effective(conn, op["day"])["source"] == "fallback":
        used = op["orig_rate_e4"] or op["rate_e4"]
        if used == rates.rate_e4(conn, "USD", op["day"]):       # свой курс записи не ругаем
            out.append({"code": "rate_fallback", "ref": {"entity": "operation", "id": op["id"]},
                        "text": f"Курса на эту дату нет — посчитано по запасному {money.format_rate(used)}."})
    if check_income and op["type"] == "income":
        match = matching_expected_income(conn, op)
        if match:
            out.append({"code": "expected_income", "ref": {"entity": "expected_income", "id": match["id"]},
                        "text": f"Похоже на ожидаемое «{match['title']}». Отметь «пришло», "
                                f"иначе прогноз посчитает эти деньги дважды."})
    return out


def matching_expected_income(conn: sqlite3.Connection, op: dict) -> dict | None:
    """Ожидаемое поступление, на которое похож записанный доход: категория, валюта, окно ±3 дня, сумма ±15%."""
    day = date.fromisoformat(op["day"])
    # сравниваем с тем, что ввели: $500, записанные на счёт в сомах, — всё равно ожидаемые $500
    currency = op.get("orig_currency") or op["currency"]
    amount = op["orig_amount"] if op.get("orig_currency") else op["amount"]
    found = common.rows(conn, "SELECT e.*, p.category_id AS plan_category FROM expected_incomes e "
                              "LEFT JOIN income_plans p ON p.id=e.plan_id WHERE e.status='expected' "
                              "AND e.currency=? AND e.window_from<=? AND e.window_to>=? ORDER BY e.window_from",
                        (currency, str(day + timedelta(days=3)), str(day - timedelta(days=3))))
    for e in found:
        category = e["plan_category"] or categories.income_by_source(conn, e["source"])
        if category == op["category_id"] and abs(amount - e["amount"]) * 100 <= e["amount"] * 15:
            return e
    return None


# ------------------------------------------------------------------ создание
def free_deleted_client_id(conn: sqlite3.Connection, client_id: str, table: str = "operations") -> bool:
    """T5-1: ключ удалённой записи не держит повтор. Тот же client_id после удаления — новая запись
    (бот «Пришло» второй раз, «как вчера»), а удалённая получает ключ «<ключ>~del<id>» вместе со своей
    семьёй (вторая нога, комиссии). Сеть-повторы одного запроса до этого не доходят: их отдаёт
    idempotency_keys с сохранённым ответом. → True, если ключ освобождён."""
    row = common.row(conn, f"SELECT id, deleted_at FROM {table} WHERE client_id=?", (client_id,))  # noqa: S608
    if not row or not row["deleted_at"]:
        return False
    suffix = f"~del{row['id']}"
    if table == "operations":
        for tail in ("", ":to", ":fee", ":to:fee"):
            conn.execute("UPDATE operations SET client_id=? WHERE client_id=? AND deleted_at IS NOT NULL",
                         (client_id + suffix + tail, client_id + tail))
    else:
        conn.execute(f"UPDATE {table} SET client_id=? WHERE id=?", (client_id + suffix, row["id"]))  # noqa: S608
    return True


PAIR_GAP_SECONDS = 120


def pair_transfer_legs(conn: sqlite3.Connection, ids: list[int] | None = None) -> list[tuple[int, int]]:
    """T4-9: ноги перевода между своими из выписок (каждый банк — своей строкой) связать transfer_group,
    чтобы удаление и правка шли парой. Пара — та же сумма в сомах с обратным знаком, другой счёт, не дальше
    2 минут, и обе ноги друг для друга ближайшие и единственные (то же правило, что миграция 012).
    ids — только пары, где есть хотя бы одна из этих операций (после импорта). → [(списание, зачисление)].
    Нога, чья пара «pair:…» удалена (откат импорта), снова свободна; новая группа не совпадает со старой,
    чтобы восстановление удалённой ноги не собрало троих."""
    legs = common.rows(conn, "SELECT id, account_id, amount_kgs, ts FROM operations o WHERE type IN ('transfer','saving') "
                             "AND deleted_at IS NULL AND is_fee=0 AND (transfer_group IS NULL OR "
                             "(transfer_group LIKE 'pair:%' AND NOT EXISTS (SELECT 1 FROM operations x WHERE "
                             "x.transfer_group=o.transfer_group AND x.id<>o.id AND x.deleted_at IS NULL)))")
    moment = {r["id"]: datetime.fromisoformat(r["ts"]) for r in legs}
    cand: list[tuple[int, int, float]] = []
    for a in legs:
        if a["amount_kgs"] >= 0:
            continue
        for b in legs:
            if b["amount_kgs"] == -a["amount_kgs"] and b["account_id"] != a["account_id"]:
                gap = abs((moment[a["id"]] - moment[b["id"]]).total_seconds())
                if gap <= PAIR_GAP_SECONDS:
                    cand.append((a["id"], b["id"], gap))
    made = []
    for a, b, gap in cand:
        best_a = [c for c in cand if c[0] == a]
        best_b = [c for c in cand if c[1] == b]
        if min(c[2] for c in best_a) != gap or min(c[2] for c in best_b) != gap:
            continue
        if sum(c[2] == gap for c in best_a) != 1 or sum(c[2] == gap for c in best_b) != 1:
            continue
        if ids is not None and a not in ids and b not in ids:
            continue
        group = f"pair:{a}"
        if common.row(conn, "SELECT 1 FROM operations WHERE transfer_group=? AND id NOT IN (?, ?)", (group, a, b)):
            group = f"pair:{a}-{b}"
        for ident in (a, b):
            row = common.row(conn, "SELECT * FROM operations WHERE id=?", (ident,))
            _save(conn, row, {"transfer_group": group}, "system")
        made.append((a, b))
    return made


def _check_person_active(person: dict | None, op_type: str, amount: int) -> None:
    """T1-16: архивному человеку новых займов не дают (возвраты от него — можно)."""
    if person and person["is_archived"] and (op_type == "loan_out" or (op_type == "my_debt" and amount > 0)):
        raise common.invalid({"person_id": "человек в архиве — верни его из архива, чтобы записать займ"})


def create(conn: sqlite3.Connection, data: dict, actor: str) -> tuple[dict, bool]:
    """→ (OperationCreated, replay). data — поля OperationCreate."""
    existing = common.row(conn, "SELECT * FROM operations WHERE client_id=?", (data["client_id"],))
    if existing and not free_deleted_client_id(conn, data["client_id"]):
        return _replay(conn, existing, data), True

    op_type = str(data["type"])
    stated = str(data["currency"]) if data.get("currency") else None    # в какой валюте ввели
    account_id = data.get("account_id")
    if not account_id and op_type not in LEG_TYPES:     # перевод $ без счёта идёт с обычного на накопления
        account_id = account_for_currency(conn, stated)
    account = _account(conn, account_id)
    currency = stated or account["currency"]
    rate_given = data.get("rate_e4")
    amount = data["amount"]                             # в currency; ниже пересчитается в валюту счёта
    counter = common.require_ref(conn, "accounts", data.get("counter_account_id"), "counter_account_id")
    if (op_type == "transfer" and amount < 0 and counter and counter["kind"] in SAVINGS_KINDS
            and account["kind"] not in SAVINGS_KINDS):
        op_type = "saving"  # перевод на накопления = «Отложил»
    category = None
    if data.get("category_id") is not None:
        category = categories.cat_by_id(conn, data["category_id"])
        if not category:
            raise common.invalid({"category_id": "нет такой категории"})
    person = common.require_ref(conn, "people", data.get("person_id"), "person_id")
    if op_type not in CATEGORY_TYPES:
        category = None
    if op_type in LEG_TYPES:
        person = None
    _check_person_active(person, op_type, amount)
    person_id = person["id"] if person else None
    errors = check_fields(op_type, amount, category, person_id, "ok")
    try:
        ts = timeutil.normalize_ts(data["ts"]) if data.get("ts") else timeutil.now_ts()
    except ValueError:
        errors["ts"] = "нет такой даты"
        ts = timeutil.now_ts()

    given = data.get("counter_amount")
    if op_type in LEG_TYPES:
        if not counter:
            errors["counter_account_id"] = "куда переводим?"
        elif counter["id"] == account["id"]:
            errors["counter_account_id"] = "это тот же счёт"
        elif given is None and counter["currency"] not in (account["currency"], currency):
            errors["counter_amount"] = "валюты разные — напиши, сколько пришло"
        elif given is not None and given == 0:
            errors["counter_amount"] = "не может быть 0"
    elif data.get("counter_account_id") is not None:
        errors["counter_account_id"] = "второй счёт бывает только у перевода"

    explicit_fee, wanted = data.get("fee"), data.get("credit_fee")
    outgoing = op_type in LEG_TYPES or amount < 0      # у перевода сторона списания есть всегда
    if explicit_fee is not None and (explicit_fee < 0 or (explicit_fee > 0 and not outgoing)):
        errors["fee"] = "комиссия бывает только у списания и не меньше нуля"
    elif wanted and not outgoing:
        errors["credit_fee"] = "комиссия бывает только у списания"
    elif explicit_fee is not None and wanted is not None and bool(explicit_fee) != wanted:
        errors["credit_fee"] = "галочка «кредитные средства» и сумма комиссии противоречат друг другу"
    if errors:
        raise common.invalid(errors)
    _rate_needs_dollars(rate_given, currency, account["currency"], counter["currency"] if counter else "")

    value = money_on_account(conn, account, amount, currency, ts[:10], rate_given)
    amount = value["amount"]
    if not amount:
        raise common.invalid({"amount": "сумма слишком маленькая: после пересчёта по курсу выходит 0"})
    counter_amount = None
    if op_type in LEG_TYPES:
        if given is not None:
            size = abs(given)                           # в валюте второго счёта
        elif counter["currency"] == currency:
            size = abs(data["amount"])                  # пришло ровно столько, сколько назвали
        else:
            size = abs(amount)
        counter_amount = size if amount < 0 else -size

    # комиссию платит сторона списания: у перевода, записанного «пришло на счёт», это второй счёт
    payer, paid = (counter, counter_amount) if op_type in LEG_TYPES and amount > 0 else (account, amount)
    if explicit_fee:                                    # комиссию называют в той же валюте, что и сумму
        explicit_fee = abs(money_on_account(conn, payer, explicit_fee, currency, ts[:10], rate_given)["amount"])
    if explicit_fee is not None:
        fee = explicit_fee
    elif wanted:
        if payer["transfer_fee_bp"] <= 0:
            raise _no_fee_here()
        fee = money.fee(paid, payer["transfer_fee_bp"])
    elif wanted is False:
        fee = 0
    else:
        fee = auto_fee(payer, op_type, paid, person_id, category["code"] if category else None)
    fee_folded = False
    if op_type == "loan_out" and fee:
        to_debt = data.get("fee_to_debt")
        if to_debt is None:
            to_debt = settings.get(conn, "loan_fee_to_debt")
        if to_debt:
            fee_folded, amount = True, amount - fee
            value = _with_fee(value, fee)

    client_id = data["client_id"]
    source = str(data.get("source") or "manual")
    merchant = data.get("merchant") or (person["display_name"] if person else None)
    if op_type == "expense" and not person_id and category:
        # «группа про одного человека» (код partner). После расчёта комиссии: покупка — не перевод ему
        person_id = people.default_person_for(conn, category["id"])
    if op_type in LEG_TYPES:
        merchant = data.get("merchant") or counter["name"]
    group = client_id if op_type in LEG_TYPES else None
    op_id = _insert_op(conn, client_id=client_id, ts=ts, account=account, amount=amount, op_type=op_type,
                       category_id=category["id"] if category else None, person_id=person_id, merchant=merchant,
                       comment=data.get("comment"), transfer_group=group, one_off=bool(data.get("one_off")),
                       source=source, actor=actor, converted=value)
    extra_ids: list[int] = []
    leg_id = None
    if op_type in LEG_TYPES:
        leg_id = _insert_op(conn, client_id=client_id + ":to", ts=ts, account=counter, amount=counter_amount,
                            op_type=op_type, merchant=account["name"], comment=data.get("comment"),
                            transfer_group=group, source=source, actor=actor, rate_e4=rate_given)
        extra_ids.append(leg_id)
    payer_id = leg_id if payer is not account else op_id
    fee_child = _adopt_fee_row(conn, client_id, payer_id, payer, actor)
    if not fee_child and fee and not fee_folded:
        fee_child = insert_fee_child(conn, parent_id=payer_id, client_id=client_id, ts=ts, account=payer, fee=fee,
                                     merchant=merchant, source=source, actor=actor, rate_e4=rate_given)
    if fee_child:
        extra_ids.append(fee_child)
    event_out = None
    kind = debt_kind(op_type, amount, person_id)
    if kind:
        event_id = _create_event_for(conn, op_id, kind, fee_folded, source, actor)
        event_out = debts.event_out(conn, event_id)

    row = get_row(conn, op_id)
    warnings = []
    if fee and payer["transfer_fee_bp"]:
        if op_type in LEG_TYPES:
            tail = (f" Спишется {money.format_som(abs(paid) + fee)}, на другой счёт придёт без комиссии. "
                    f"Это свои деньги — выключи «кредитные средства».")
        else:
            tail = " Своими деньгами было бы бесплатно." + (" Добавил к долгу." if fee_folded else "")
        warnings.append({"code": "fee_applied", "ref": {"entity": "operation", "id": fee_child or op_id},
                         "text": f"С кредитки взята комиссия {payer['transfer_fee_bp'] / 100:g}% = "
                                 f"{money.format_som(fee)} сом.{tail}"})
    warnings += _warnings_for(conn, row, check_income=True)
    return {"operation": op_out(row), "extra": [get_out(conn, i) for i in extra_ids], "debt_event": event_out,
            "rule_created": None, "warnings": warnings}, False


def _adopt_fee_row(conn: sqlite3.Connection, client_id: str, parent_id: int, payer: dict, actor: str) -> int | None:
    """Клиент мог прислать комиссию отдельным расходом «<ключ>:fee» раньше самой записи (обход, пока ядро
    не принимало fee у перевода). Тогда она и становится строкой комиссии — второй не создаём."""
    row = common.row(conn, "SELECT * FROM operations WHERE client_id=?", (client_id + ":fee",))
    if not row:
        return None
    if (row["type"], row["account_id"], row["parent_id"], row["deleted_at"]) != ("expense", payer["id"], None, None) \
            or row["category_id"] != categories.id_by_code(conn, FEE_CATEGORY):
        raise ApiError(ErrorCode.IDEMPOTENCY_CONFLICT, "Этот client_id уже использован для другой записи.",
                       {"client_id": client_id + ":fee"})
    _save(conn, row, {"parent_id": parent_id, "is_fee": 1}, actor)
    return row["id"]


def _with_fee(value: dict, fee: int) -> dict:
    """Комиссия, сложенная в сумму займа: списано больше на fee (в валюте счёта). Введённое не меняется."""
    return {**value, "amount": value["amount"] - fee,
            "amount_kgs": value["amount_kgs"] - money.convert(fee, value["currency"], value["rate_e4"])}


def _create_event_for(conn: sqlite3.Connection, op_id: int, kind: str, includes_fee: bool, source: str,
                      actor: str) -> int:
    row = get_row(conn, op_id)
    event_id, _ = debts.add_event(
        conn, client_id=_event_client_id(conn, row["client_id"]), person_id=row["person_id"], kind=kind,
        on=row["day"], amount=abs(row["amount_kgs"]),       # долг всегда в сомах
        includes_fee=includes_fee, comment=row["comment"],
        source={"template": "manual"}.get(source, source), actor=actor)
    conn.execute("UPDATE operations SET debt_event_id=? WHERE id=?", (event_id, op_id))
    return event_id


def _event_client_id(conn: sqlite3.Connection, op_client_id: str) -> str:
    base = ident = f"op:{op_client_id}"
    n = 1
    while common.scalar(conn, "SELECT 1 FROM debt_events WHERE client_id=?", (ident,)):
        n += 1
        ident = f"{base}:{n}"
    return ident


def _replay(conn: sqlite3.Connection, existing: dict, data: dict) -> dict:
    """Тот же client_id пришёл снова (после чистки idempotency_keys или от бота) — отдаём записанное."""
    asked = str(data["type"])
    same_type = existing["type"] == asked or (asked == "transfer" and existing["type"] == "saving")
    if not same_type or (existing["amount"] < 0) != (data["amount"] < 0):
        raise ApiError(ErrorCode.IDEMPOTENCY_CONFLICT, "Этот client_id уже использован для другой записи.",
                       {"client_id": data["client_id"]})
    leg = existing["client_id"] + ":to"                  # комиссия может висеть и на второй ноге
    related = common.rows(conn, "SELECT id FROM operations WHERE id<>? AND (parent_id=? OR client_id=? OR parent_id="
                                "(SELECT id FROM operations WHERE client_id=?)) ORDER BY is_fee, id",
                          (existing["id"], existing["id"], leg, leg))
    event = None
    if existing["debt_event_id"]:
        event = debts.event_out(conn, existing["debt_event_id"])
    return {"operation": get_out(conn, existing["id"]), "extra": [get_out(conn, r["id"]) for r in related],
            "debt_event": event, "rule_created": None, "warnings": []}


# ------------------------------------------------------------------ операции из записи долга
def plan_debt_operation(conn: sqlite3.Connection, person: dict, kind: str, debt_amount: int, includes_fee: bool,
                        spec: dict, *, entered: int, currency: str, rate_e4: int | None, day: str) -> dict:
    """POST /debts/events с operation: какой операцией это отразить и сколько записать в долг.

    debt_amount — долг в сомах; entered в currency — то, что ввели (деньги на счёте считаются от него).
    """
    if kind == "forgiven":
        raise common.invalid({"operation": "прощение долга — без движения денег"})
    account = _account(conn, spec.get("account_id") or account_for_currency(conn, currency), "operation")
    _rate_needs_dollars(rate_e4, currency, account["currency"])
    op_type = {"lent": "loan_out", "repaid": "loan_back"}.get(kind, "my_debt")
    sign = 1 if kind in ("repaid", "borrowed") else -1
    value = money_on_account(conn, account, sign * entered, currency, day, rate_e4)
    if not value["amount"]:
        raise common.invalid({"amount": "сумма слишком маленькая: после пересчёта по курсу выходит 0"})
    fee, wanted = spec.get("fee"), spec.get("credit_fee")
    if fee is not None and wanted is not None and bool(fee) != wanted:
        raise common.invalid({"credit_fee": "галочка «кредитные средства» и сумма комиссии противоречат друг другу"})
    if fee is None:
        if (kind == "lent" and includes_fee) or wanted is False:
            fee = 0
        elif wanted:
            if account["transfer_fee_bp"] <= 0 or sign > 0:
                raise _no_fee_here()
            fee = money.fee(value["amount"], account["transfer_fee_bp"])
        else:
            fee = auto_fee(account, op_type, value["amount"], person["id"], None)
    elif fee > 0:
        fee = abs(money_on_account(conn, account, fee, currency, day, rate_e4)["amount"])
    if fee < 0 or (fee and sign > 0):
        raise common.invalid({"operation": "комиссия бывает только у списания и не меньше нуля"})
    folded = bool(kind == "lent" and fee and not includes_fee and settings.get(conn, "loan_fee_to_debt"))
    if folded:
        debt_amount += money.convert(fee, value["currency"], value["rate_e4"])
        value, includes_fee = _with_fee(value, fee), True
    return {"account": account, "type": op_type, "value": value, "fee_child": 0 if folded else fee,
            "debt_amount": debt_amount, "includes_fee": includes_fee, "rate_e4": rate_e4}


def insert_debt_operation(conn: sqlite3.Connection, plan_: dict, *, client_id: str, ts: str, person: dict,
                          comment: str | None, event_id: int, source: str, actor: str) -> tuple[int, list[int]]:
    if common.scalar(conn, "SELECT 1 FROM operations WHERE client_id=?", (client_id,)):
        raise ApiError(ErrorCode.IDEMPOTENCY_CONFLICT, "Этот client_id уже использован для другой записи.",
                       {"client_id": client_id})
    op_id = _insert_op(conn, client_id=client_id, ts=ts, account=plan_["account"], amount=plan_["value"]["amount"],
                       op_type=plan_["type"], person_id=person["id"], merchant=person["display_name"],
                       comment=comment, debt_event_id=event_id, source=source, actor=actor, converted=plan_["value"])
    extra = []
    if plan_["fee_child"]:
        extra.append(insert_fee_child(conn, parent_id=op_id, client_id=client_id, ts=ts, account=plan_["account"],
                                      fee=plan_["fee_child"], merchant=person["display_name"], source=source,
                                      actor=actor, rate_e4=plan_["rate_e4"]))
    return op_id, extra


# ------------------------------------------------------------------ правка
def _fee_children(conn: sqlite3.Connection, op_id: int) -> list[dict]:
    return common.rows(conn, "SELECT * FROM operations WHERE parent_id=? AND is_fee=1 AND deleted_at IS NULL "
                             "ORDER BY id", (op_id,))


def _other_leg(conn: sqlite3.Connection, op: dict) -> dict | None:
    if not op["transfer_group"]:
        return None
    return common.row(conn, "SELECT * FROM operations WHERE transfer_group=? AND id<>? AND is_fee=0 "
                            "AND deleted_at IS NULL LIMIT 1", (op["transfer_group"], op["id"]))


def _save(conn: sqlite3.Connection, op: dict, changes: dict, actor: str, action: str = "update") -> None:
    if not changes:
        return
    common.update(conn, "operations", op["id"], changes, bump_version=True, touch=True)
    common.audit(conn, actor, "operations", op["id"], action, common.diff_of(op, changes))


def _merchant_after_person(conn: sqlite3.Connection, before: dict, new: dict, changes: dict) -> tuple[str, str] | None:
    """T1-R1: у записи с человеком название — его имя (так её заводит ядро). Сменили человека, а название
    осталось именем прежнего и его не правят в этом же запросе — название тоже меняется на имя нового.
    Своё название записи не трогается. → (было, стало) или None."""
    if changes.get("merchant", before["merchant"]) != before["merchant"] or not before["merchant"]:
        return None
    if not new["person_id"] or not before["person_id"] or new["person_id"] == before["person_id"]:
        return None
    old = common.scalar(conn, "SELECT display_name FROM people WHERE id=?", (before["person_id"],))
    name = common.scalar(conn, "SELECT display_name FROM people WHERE id=?", (new["person_id"],))
    if old is None or before["merchant"] != old or not name:
        return None
    changes["merchant"] = new["merchant"] = name
    return old, name


def patch(conn: sqlite3.Connection, op_id: int, data: dict, actor: str, config=None) -> dict:
    """→ OperationUpdated. data — только присланные поля OperationPatch."""
    before = get_row(conn, op_id)
    if before["deleted_at"]:
        raise common.not_found("operation", op_id)
    changes = dict(data)
    version = changes.pop("version")
    learn = changes.pop("learn", True)
    if common.check_version(before, version, lambda: op_out(before), changes, ("one_off",)):
        return {"operation": op_out(before), "extra": [], "rule_created": None, "similar_count": 0, "warnings": []}
    nullable = ("category_id", "person_id", "merchant", "comment")
    changes = {k: v for k, v in changes.items() if v is not None or k in nullable}
    stated = changes.pop("currency", None)          # деньги считаются отдельно: _repriced
    own_rate = changes.pop("rate_e4", None)
    credit_fee = changes.pop("credit_fee", None)    # галочка — после остальных правок: _set_credit_fee
    if stated is not None and "amount" not in changes:
        raise common.invalid({"currency": "напиши сумму вместе с валютой"})
    for key in ("type", "status"):
        if key in changes:
            changes[key] = str(changes[key])
    if "ts" in changes:
        try:
            changes["ts"] = timeutil.normalize_ts(changes["ts"])
        except ValueError as exc:
            raise common.invalid({"ts": "нет такой даты"}) from exc

    new = {**before, **changes}
    account = common.require_ref(conn, "accounts", new["account_id"], "account_id")
    priced = _repriced(conn, before, changes, account, str(stated) if stated else None, own_rate, new["ts"][:10])
    changes.pop("amount", None)
    changes.update(priced)
    new = {**before, **changes}
    category = None
    if new["category_id"] is not None:
        category = categories.cat_by_id(conn, new["category_id"])
        if not category:
            raise common.invalid({"category_id": "нет такой категории"})
    common.require_ref(conn, "people", new["person_id"], "person_id")
    if new["type"] not in CATEGORY_TYPES and new["category_id"] is not None:
        changes["category_id"] = new["category_id"] = None
        category = None
    if new["type"] in LEG_TYPES and new["person_id"] is not None:
        changes["person_id"] = new["person_id"] = None
    if new["type"] == "expense" and new["person_id"] is None and new["category_id"] != before["category_id"]:
        owner = people.default_person_for(conn, new["category_id"])
        if owner:
            changes["person_id"] = new["person_id"] = owner
    if before["is_fee"] and new["type"] != "expense":
        raise common.invalid({"type": "строка комиссии — всегда расход"})
    renamed = _merchant_after_person(conn, before, new, changes)

    meaning_changed = any(k in changes and changes[k] != before[k] for k in ("type", "category_id", "person_id"))
    if "status" not in changes and before["status"] == "review" and meaning_changed:
        if not check_fields(new["type"], new["amount"], category, new["person_id"], "ok",
                            is_leg=new["type"] in LEG_TYPES):
            changes["status"] = new["status"] = "ok"
    if changes.get("status") == "ok":
        changes["question"] = new["question"] = None
    errors = check_fields(new["type"], new["amount"], category, new["person_id"], new["status"],
                          is_leg=new["type"] in LEG_TYPES)
    leg = _other_leg(conn, before)
    if leg and new["account_id"] == leg["account_id"]:
        errors["account_id"] = "на этом счёте уже вторая сторона перевода"
    if leg and "amount" in changes and (new["amount"] > 0) != (before["amount"] > 0):
        errors["amount"] = "у перевода знак стороны не меняется"
    if errors:
        raise common.invalid(errors)

    money_changed = any(k in changes and changes[k] != before[k]
                        for k in ("account_id", "amount", "ts", "rate_e4", "amount_kgs"))
    if "one_off" in changes:
        changes["one_off"] = int(changes["one_off"])
    if meaning_changed and before["rule_id"]:
        changes["rule_id"] = None  # поправлено руками: правило это больше не перекрасит
    changes = {k: v for k, v in changes.items() if v != before.get(k)}
    _save(conn, before, changes, actor)
    if renamed:      # T1-R1: у строки комиссии то же название — следом
        conn.execute("UPDATE operations SET merchant=?, updated_at=?, version=version+1 WHERE parent_id=? "
                     "AND is_fee=1 AND merchant=?", (renamed[1], timeutil.now_ts(), op_id, renamed[0]))

    extra_ids: list[int] = []
    if money_changed:
        extra_ids += _sync_fee(conn, before, new, account, actor)
    extra_ids += _sync_leg(conn, before, new, actor)
    _sync_debt(conn, before, new, actor)
    if credit_fee is None and new["account_id"] != before["account_id"] and not before["is_fee"]:
        credit_fee = _fee_after_move(conn, op_id, before, account, actor)
    if credit_fee is not None:
        touched = _set_credit_fee(conn, op_id, bool(credit_fee), actor)
        extra_ids += [i for i in touched if i != op_id and i not in extra_ids]

    rule_created, similar = None, 0
    if learn and meaning_changed and before["statement_line_id"]:
        from budget.services import rules

        rule_created, similar = rules.learn_from_patch(conn, before, get_row(conn, op_id), actor)
    row = get_row(conn, op_id)
    return {"operation": op_out(row), "extra": [get_out(conn, i) for i in extra_ids], "rule_created": rule_created,
            "similar_count": similar, "warnings": _warnings_for(conn, row)}


def _fee_after_move(conn: sqlite3.Connection, op_id: int, before: dict, account: dict, actor: str) -> bool | None:
    """Запись перенесли на другой счёт, а про галочку «кредитные средства» не сказали.

    T1-10: займ «с 3% в долге» ушёл на счёт без комиссии — 3% выходят из суммы и из долга.
    T1-11: запись вернулась на кредитку — галочка как при создании (§6.9 auto_fee).
    → что сделать с галочкой дальше (None — ничего).
    """
    old_bp = common.scalar(conn, "SELECT transfer_fee_bp FROM accounts WHERE id=?", (before["account_id"],)) or 0
    if account["transfer_fee_bp"] <= 0 < old_bp and before["credit_fee"]:
        op = get_row(conn, op_id)
        event = _own_event(conn, op) if op["type"] == "loan_out" else None
        if event and event["includes_fee"]:
            amount = -money.div_round(-op["amount"] * 10_000, 10_000 + old_bp)    # сумма без сложенных 3%
            shift = money.convert(amount - op["amount"], op["currency"], op["rate_e4"])
            _save(conn, op, {"amount": amount, "amount_kgs": op["amount_kgs"] + shift}, actor)
            upd = {"amount": abs(op["amount_kgs"] + shift), "includes_fee": 0}
            common.update(conn, "debt_events", event["id"], upd, bump_version=True, touch=True)
            common.audit(conn, actor, "debt_events", event["id"], "update", common.diff_of(event, upd))
        return None
    if account["transfer_fee_bp"] > 0 >= old_bp and not before["credit_fee"]:
        op = get_row(conn, op_id)
        if op["type"] in LEG_TYPES or _fee_children(conn, op_id):
            return None
        if auto_fee(account, op["type"], op["amount"], op["person_id"], op["category_code"]):
            return True
    return None


MONEY_KEYS = ("amount", "currency", "rate_e4", "amount_kgs", "orig_amount", "orig_currency", "orig_rate_e4")


def _repriced(conn: sqlite3.Connection, before: dict, changes: dict, account: dict, stated: str | None,
              own_rate: int | None, day: str) -> dict:
    """Поля денег после правки. Пусто — деньги не трогаем.

    Пересчёт нужен, если назвали другую сумму или валюту, задали свой курс, перенесли на счёт в другой
    валюте (то, что вводили, сохраняется) или сменили день долларовой записи. Правка только даты не
    меняет уже пересчитанную по курсу запись.
    """
    amount = changes.get("amount")
    if amount is not None:
        currency = stated or account["currency"]
        same = (amount, currency) == (before["amount"], before["currency"]) or \
               (stated is not None and (amount, currency) == (before["orig_amount"], before["orig_currency"]))
        if same:
            amount = None
    moved = account["currency"] != before["currency"]
    kept = before["orig_rate_e4"] if before["orig_currency"] else (
        before["rate_e4"] if before["currency"] == "USD" else None)
    if amount is None:
        entered, currency = ((before["orig_amount"], before["orig_currency"]) if before["orig_currency"]
                             else (before["amount"], before["currency"]))
        plain_usd_new_day = before["currency"] == "USD" and not before["orig_currency"] and day != before["day"]
        if plain_usd_new_day and not moved:
            kept = None                                 # курс нового дня
        if own_rate is None and not moved and not plain_usd_new_day:
            return {}
    else:
        entered = amount
    _rate_needs_dollars(own_rate, currency, account["currency"])
    value = money_on_account(conn, account, entered, currency, day, own_rate or kept)
    if not value["amount"] and entered:
        raise common.invalid({"amount": "сумма слишком маленькая: после пересчёта по курсу выходит 0"})
    return {k: value[k] for k in MONEY_KEYS if value[k] != before[k]}


def _sync_fee(conn: sqlite3.Connection, before: dict, new: dict, account: dict, actor: str) -> list[int]:
    """Строка комиссии едет за основной: время, счёт и сумма, если комиссия была авто."""
    touched = []
    old_account = common.row(conn, "SELECT * FROM accounts WHERE id=?", (before["account_id"],))
    for child in _fee_children(conn, before["id"]):
        if account["transfer_fee_bp"] == 0 and new["account_id"] != before["account_id"]:
            _save(conn, child, {"deleted_at": timeutil.now_ts()}, actor, "delete")
            continue
        amount = child["amount"]
        if amount == -money.fee(before["amount"], old_account["transfer_fee_bp"]) and new["amount"] != before["amount"]:
            amount = -money.fee(new["amount"], account["transfer_fee_bp"])
        if not amount:
            _save(conn, child, {"deleted_at": timeutil.now_ts()}, actor, "delete")
            continue
        if account["currency"] == new["currency"] == "USD":
            rate = new["rate_e4"]                       # тот же курс, что у основной строки
        else:
            rate = rates.rate_e4(conn, account["currency"], new["ts"][:10])
        upd = {"ts": new["ts"], "account_id": account["id"], "amount": amount, "currency": account["currency"],
               "rate_e4": rate, "amount_kgs": money.convert(amount, account["currency"], rate)}
        _save(conn, child, {k: v for k, v in upd.items() if child[k] != v}, actor)
        touched.append(child["id"])
    return touched


def _sync_leg(conn: sqlite3.Connection, before: dict, new: dict, actor: str) -> list[int]:
    other = _other_leg(conn, before)
    if not other:
        return []
    if new["type"] not in LEG_TYPES:
        # перестало быть переводом: вторая нога (и её комиссия) больше не нужна
        for child in _fee_children(conn, other["id"]):
            _save(conn, child, {"deleted_at": timeutil.now_ts()}, actor, "delete")
        _save(conn, other, {"deleted_at": timeutil.now_ts()}, actor, "delete")
        conn.execute("UPDATE operations SET transfer_group=NULL WHERE id=?", (before["id"],))
        return []
    upd = {}
    if new["ts"] != before["ts"]:
        upd["ts"] = new["ts"]
    if new["type"] != before["type"]:
        upd["type"] = new["type"]
    if new["amount"] != before["amount"] and other["currency"] == before["currency"]:
        upd["amount"] = -new["amount"]
    elif new["orig_currency"] == other["currency"] and new["orig_amount"] != before["orig_amount"]:
        upd["amount"] = -new["orig_amount"]             # «отложил $30» вместо $20 — на накоплениях тоже 30
    own_rate = new["rate_e4"] if new["currency"] == other["currency"] == "USD" else (
        new["orig_rate_e4"] if other["currency"] == "USD" and new["orig_rate_e4"] != before["orig_rate_e4"] else None)
    if "amount" in upd or "ts" in upd or (own_rate and own_rate != other["rate_e4"]):
        amount, ts = upd.get("amount", other["amount"]), upd.get("ts", other["ts"])
        rate = own_rate or (other["rate_e4"] if ts[:10] == other["day"]
                            else rates.rate_e4(conn, other["currency"], ts[:10]))
        upd.update(rate_e4=rate, amount_kgs=money.convert(amount, other["currency"], rate))
        upd = {k: v for k, v in upd.items() if other.get(k) != v}
    _save(conn, other, upd, actor)
    touched = [other["id"]] if upd else []
    if upd and _fee_children(conn, other["id"]):        # поправили «пришло» — комиссия списания едет следом
        account = common.row(conn, "SELECT * FROM accounts WHERE id=?", (other["account_id"],))
        after = common.row(conn, "SELECT * FROM operations WHERE id=?", (other["id"],))
        touched += _sync_fee(conn, other, after, account, actor)
    return touched


def _own_event(conn: sqlite3.Connection, op: dict) -> dict | None:
    """Запись долга, созданная этой самой операцией (лист и ручные записи долга не переписываются)."""
    if not op["debt_event_id"]:
        return None
    event = common.row(conn, "SELECT * FROM debt_events WHERE id=? AND deleted_at IS NULL", (op["debt_event_id"],))
    if not event or common.scalar(conn, "SELECT COUNT(*) FROM operations WHERE debt_event_id=? AND deleted_at IS NULL",
                                  (event["id"],)) != 1:
        return None
    return event if owns_event(event, op["client_id"]) else None


def _set_credit_fee(conn: sqlite3.Connection, op_id: int, wanted: bool, actor: str) -> list[int]:
    """Галочка «кредитные средства +3%» задним числом. Сумма самой записи — то, что получил получатель.

    Комиссия — дочерняя строка; у займа с «3% в долг» она сложена в саму сумму и в долг.
    → id изменённых строк.
    """
    op = get_row(conn, op_id)
    if op["is_fee"]:
        raise common.invalid({"credit_fee": "это сама строка комиссии"})
    if op["type"] in LEG_TYPES and op["amount"] > 0:      # нажали на «пришло» — комиссия у стороны списания
        other = _other_leg(conn, op)
        if other:
            op = get_row(conn, other["id"])
    if bool(op["credit_fee"]) == wanted:
        return []
    account = common.row(conn, "SELECT * FROM accounts WHERE id=?", (op["account_id"],))
    bp = account["transfer_fee_bp"]
    children = _fee_children(conn, op["id"])

    def bump() -> None:          # у самой записи поменялся признак — клиенту нужна новая version
        _save(conn, common.row(conn, "SELECT * FROM operations WHERE id=?", (op["id"],)),
              {"updated_at": timeutil.now_ts()}, actor)

    if not wanted and children:
        for child in children:
            _save(conn, child, {"deleted_at": timeutil.now_ts()}, actor, "delete")
        bump()
        return [op["id"], *(c["id"] for c in children)]

    event = _own_event(conn, op) if op["type"] == "loan_out" else None
    if wanted and (bp <= 0 or op["amount"] >= 0):
        raise _no_fee_here()
    fold = (bool(event) and settings.get(conn, "loan_fee_to_debt")) if wanted else True
    if fold and op["type"] == "loan_out":
        if not event:
            raise common.invalid({"credit_fee": "комиссия внесена в долг отдельной записью — поправь долг в досье"})
        if wanted:
            amount = op["amount"] - money.fee(op["amount"], bp)
        else:
            amount = -money.div_round(-op["amount"] * 10_000, 10_000 + bp)    # сумма без сложенных 3%
        shift = money.convert(amount - op["amount"], op["currency"], op["rate_e4"])
        _save(conn, op, {"amount": amount, "amount_kgs": op["amount_kgs"] + shift}, actor)
        upd = {"amount": abs(op["amount_kgs"] + shift), "includes_fee": int(wanted)}
        common.update(conn, "debt_events", event["id"], upd, bump_version=True, touch=True)
        common.audit(conn, actor, "debt_events", event["id"], "update", common.diff_of(event, upd))
        return [op["id"]]
    if not wanted:
        raise common.invalid({"credit_fee": "комиссия записана не отдельной строкой — поправь сумму"})

    fee = money.fee(op["amount"], bp)
    base = op["transfer_group"] or op["client_id"]
    rate = op["rate_e4"] if account["currency"] != "KGS" else None
    old = common.row(conn, "SELECT * FROM operations WHERE client_id=?", (base + ":fee",))
    if old and old["deleted_at"] and old["parent_id"] == op["id"]:       # выключали и включили снова
        own_rate = rate or money.RATE_SCALE
        _save(conn, old, {"deleted_at": None, "ts": op["ts"], "amount": -fee, "rate_e4": own_rate,
                          "amount_kgs": money.convert(-fee, account["currency"], own_rate)}, actor, "restore")
        bump()
        return [op["id"], old["id"]]
    child = insert_fee_child(conn, parent_id=op["id"], client_id=base if not old else f"{base}:{op['version']}",
                             ts=op["ts"], account=account, fee=fee, merchant=op["merchant"], source=op["source"],
                             actor=actor, rate_e4=rate)
    bump()
    return [op["id"], child]


def _sync_debt(conn: sqlite3.Connection, before: dict, new: dict, actor: str) -> None:
    """Правка операции меняет журнал только там, где запись долга создана этой же операцией.

    Записи листа (и ручные записи долга) не переписываются: операция от них только отвязывается.
    Прежде чем завести новую запись, ищем уже существующую без денег — иначе долг задвоится.
    """
    kind = debt_kind(new["type"], new["amount"], new["person_id"])
    changed = {k: new[k] != before[k] for k in ("type", "person_id", "amount_kgs", "ts")}
    if not any(changed.values()):
        return
    if before["debt_event_id"]:
        event = common.row(conn, "SELECT * FROM debt_events WHERE id=?", (before["debt_event_id"],))
        linked = common.scalar(conn, "SELECT COUNT(*) FROM operations WHERE debt_event_id=? AND deleted_at IS NULL",
                               (event["id"],))
        own = linked == 1 and owns_event(event, before["client_id"])
        if kind == event["kind"] and new["person_id"] == event["person_id"]:
            if own:
                upd = {}
                if changed["amount_kgs"]:
                    upd["amount"] = abs(new["amount_kgs"])      # долг в сомах, даже если счёт в $
                if changed["ts"]:
                    upd["date"] = new["ts"][:10]
                if upd:
                    common.update(conn, "debt_events", event["id"], upd, bump_version=True, touch=True)
                    common.audit(conn, actor, "debt_events", event["id"], "update", common.diff_of(event, upd))
            return
        # T1-2: займ «с 3% в долге» переехал к другому человеку — 3% в долге едут с ним
        carry_fee = bool(own and kind == "lent" == event["kind"] and event["includes_fee"])
        if own:
            debts.delete_event_row(conn, event["id"], actor)
        conn.execute("UPDATE operations SET debt_event_id=NULL WHERE id=?", (before["id"],))
    elif not (changed["type"] or changed["person_id"]):
        return
    else:
        carry_fee = False
    if kind:
        found = debts.find_unlinked(conn, new["person_id"], kind, abs(new["amount_kgs"]), new["ts"][:10])
        if found:
            conn.execute("UPDATE operations SET debt_event_id=? WHERE id=?", (found, before["id"]))
        else:
            _create_event_for(conn, before["id"], kind, carry_fee, before["source"], actor)


# ------------------------------------------------------------------ удаление и восстановление
def _family(conn: sqlite3.Connection, op: dict, deleted_at: str | None) -> list[dict]:
    """Операция + её комиссии + вторая нога (с комиссиями) в том же состоянии удалённости."""
    cond, args = ("deleted_at IS NULL", []) if deleted_at is None else ("deleted_at = ?", [deleted_at])
    ids = {op["id"]}
    if op["transfer_group"]:
        ids |= {r["id"] for r in common.rows(
            conn, f"SELECT id FROM operations WHERE transfer_group=? AND {cond}", [op["transfer_group"], *args])}
    for ident in list(ids):
        ids |= {r["id"] for r in common.rows(
            conn, f"SELECT id FROM operations WHERE parent_id=? AND is_fee=1 AND {cond}", [ident, *args])}
    return [common.row(conn, "SELECT * FROM operations WHERE id=?", (i,)) for i in sorted(ids)]


def owns_event(event: dict, op_client_id: str) -> bool:
    """Запись долга заведена самой операцией: тем же ключом (POST /debts/events с operation) или
    «op:<ключ>» / «op:<ключ>:<n>» (операция с человеком, правка типа). Лист и ручные записи — нет."""
    cid = event["client_id"]
    base = f"op:{op_client_id}"
    return cid == op_client_id or cid == base or (cid.startswith(base + ":") and cid[len(base) + 1:].isdigit())


def _drop_own_event(conn: sqlite3.Connection, item: dict, stamp: str, actor: str) -> None:
    """T1-1: удалили займ / возврат / «мой долг» — уходит и его запись долга (если она только его).
    Помечается тем же временем удаления — по нему restore вернёт её вместе с операцией."""
    if not item["debt_event_id"]:
        return
    event = common.row(conn, "SELECT * FROM debt_events WHERE id=? AND deleted_at IS NULL", (item["debt_event_id"],))
    if not event or not owns_event(event, item["client_id"]):
        return
    if common.scalar(conn, "SELECT COUNT(*) FROM operations WHERE debt_event_id=? AND deleted_at IS NULL AND id<>?",
                     (event["id"], item["id"])):
        return
    common.update(conn, "debt_events", event["id"], {"deleted_at": stamp}, bump_version=True, touch=True)
    common.audit(conn, actor, "debt_events", event["id"], "delete", {"with_operation": item["id"]})
    debts.reopen_promises(conn, event["id"], actor)


def _restore_own_event(conn: sqlite3.Connection, item: dict, actor: str) -> bool:
    """Запись долга, удалённая вместе с операцией (то же время), возвращается. → False — её нет и связь снять."""
    event = common.row(conn, "SELECT * FROM debt_events WHERE id=?", (item["debt_event_id"],))
    if not event:
        return False
    if not event["deleted_at"]:
        return True
    if event["deleted_at"] != item["deleted_at"]:
        return False
    owed_before = debts.owed(conn, event["person_id"])[0]
    common.update(conn, "debt_events", event["id"], {"deleted_at": None}, bump_version=True, touch=True)
    common.audit(conn, actor, "debt_events", event["id"], "restore", {"with_operation": item["id"]})
    if event["kind"] == "repaid":
        debts.apply_repayment(conn, event["person_id"], event["id"], event["amount"], event["date"], owed_before, actor)
    return True


def delete(conn: sqlite3.Connection, op_id: int, actor: str) -> dict:
    """Мягко. Комиссия и вторая нога уходят вместе; запись долга, заведённая этой операцией, — тоже (T1-1).
    Запись долга листа или ручная (операцию к ней только привязали) остаётся."""
    op = get_row(conn, op_id)
    if op["deleted_at"]:
        return op_out(op)
    stamp = timeutil.now_ts()
    for item in _family(conn, op, None):
        _drop_own_event(conn, item, stamp, actor)
        _save(conn, item, {"deleted_at": stamp}, actor, "delete")
        # «пришло» и «куплено», подтверждённые этой операцией, отменяются вместе с ней; связь снимается (T4-4),
        # а в audit_log остаётся, чтобы restore вернул «пришло»
        for e in common.rows(conn, "SELECT id FROM expected_incomes WHERE operation_id=?", (item["id"],)):
            conn.execute("UPDATE expected_incomes SET status=CASE status WHEN 'received' THEN 'expected' "
                         "ELSE status END, operation_id=NULL, version=version+1, updated_at=? WHERE id=?",
                         (stamp, e["id"]))
            common.audit(conn, actor, "expected_incomes", e["id"], "update", {"unlinked_operation": item["id"]})
        conn.execute("UPDATE planned_purchases SET status='planned', version=version+1, updated_at=? "
                     "WHERE operation_id=? AND status='bought'", (stamp, item["id"]))
        conn.execute("DELETE FROM obligation_payments WHERE operation_id=?", (item["id"],))
    return get_out(conn, op_id)


def restore(conn: sqlite3.Connection, op_id: int, actor: str) -> dict:
    op = get_row(conn, op_id)
    if not op["deleted_at"]:
        return op_out(op)
    for item in _family(conn, op, op["deleted_at"]):
        upd = {"deleted_at": None}
        if item["debt_event_id"] and not _restore_own_event(conn, item, actor):
            upd["debt_event_id"] = None
        _save(conn, item, upd, actor, "restore")
        now = timeutil.now_ts()
        conn.execute("UPDATE expected_incomes SET status='received', version=version+1, updated_at=? "
                     "WHERE operation_id=? AND status='expected'", (now, item["id"]))
        for e in common.rows(conn, "SELECT entity_id FROM audit_log WHERE entity='expected_incomes' "
                                   "AND json_extract(diff,'$.unlinked_operation')=?", (item["id"],)):
            conn.execute("UPDATE expected_incomes SET status='received', operation_id=?, version=version+1, "
                         "updated_at=? WHERE id=? AND status='expected' AND operation_id IS NULL",
                         (item["id"], now, e["entity_id"]))
    return get_out(conn, op_id)
