"""«На руках» (а)/(б), средние обычные траты, «можно тратить» (contract.md §6.4, §6.5)."""
from __future__ import annotations

import sqlite3

from budget import money, timeutil
from budget.services import accounts, common, debts, plan, rates, settings


def avg_window(conn: sqlite3.Connection, month: str) -> list[str]:
    """N последних полных месяцев до month (завершённый month входит в своё окно)."""
    n = settings.get(conn, "avg_window_months")
    current = timeutil.current_month()
    end = timeutil.add_months(month, 1) if month < current else min(month, current)
    return timeutil.months_before(end, n)


def months_with_data(conn: sqlite3.Connection, months: list[str]) -> list[str]:
    return [m for m in months if common.scalar(
        conn, "SELECT 1 FROM operations WHERE month=? AND deleted_at IS NULL LIMIT 1", (m,))]


def regular_spend(conn: sqlite3.Connection, month: str, threshold: int) -> int:
    """Обычные траты: без категорий вне средних, разовых и одиночных крупных."""
    return -common.scalar(conn, "SELECT COALESCE(SUM(amount_kgs),0) FROM v_ops WHERE type='expense' AND month=? "
                                "AND one_off=0 AND cat_in_avg=1 AND -amount_kgs < ?", (month, threshold))


def excluded_note(conn: sqlite3.Connection, threshold: int) -> str:
    groups = [r["name"] for r in conn.execute(
        "SELECT name FROM category_groups WHERE kind='expense' AND in_avg=0 ORDER BY sort, id")]
    cats = [r["name"] for r in conn.execute(
        "SELECT c.name FROM categories c JOIN category_groups g ON g.id=c.group_id WHERE g.kind='expense' "
        "AND g.in_avg=1 AND c.in_avg=0 ORDER BY c.sort, c.id")]
    names = ", ".join(groups + cats)
    head = f"без: {names}; " if names else "без "
    return f"{head}разовых трат и трат от {money.format_som(threshold)}"


def avg_spend(conn: sqlite3.Connection, month: str, days_left: int) -> dict:
    threshold = settings.get(conn, "avg_one_off_threshold")
    window = months_with_data(conn, avg_window(conn, month))
    total = sum(regular_spend(conn, m, threshold) for m in window)
    total_days = sum(timeutil.days_in(m) for m in window)
    per_month = money.div_round(total, len(window)) if window else 0
    per_day = money.div_round(total, total_days) if total_days else 0
    per_day = max(per_day, 0)
    return {"months": window, "per_month": per_month, "per_day": per_day, "days_left": days_left,
            "remaining": per_day * days_left, "excluded_note": excluded_note(conn, threshold)}


def _line(title: str, amount: int | None, currency: str, amount_kgs: int, on: str | None, status: str,
          included: bool, entity: str, ident: int, to_savings: bool = False) -> dict:
    return {"title": title, "amount": amount, "currency": currency, "amount_kgs": amount_kgs, "date": on,
            "status": status, "included": included, "ref": {"entity": entity, "id": ident}, "to_savings": to_savings}


def _block(items: list[dict]) -> dict:
    return {"total": sum(i["amount_kgs"] for i in items if i["included"]), "items": items}


def _received_outside(conn: sqlite3.Connection, e: dict) -> dict | None:
    """Операция «пришло» этого ожидания на счёте вне (а) (выключен или в архиве; кредитка — через долг) —
    только чтобы показать фактическую сумму строки. В (а) она не входит (S5, 2026-12-08)."""
    if not e["operation_id"]:
        return None
    return common.row(conn, "SELECT o.amount, o.currency FROM operations o JOIN accounts a ON a.id=o.account_id "
                            "WHERE o.id=? AND o.deleted_at IS NULL AND a.kind<>'credit_card' "
                            "AND (a.in_forecast=0 OR a.is_archived=1)", (e["operation_id"],))


def _to_savings(conn: sqlite3.Connection, e: dict) -> bool:
    """S2: деньги ожидания лежат (пришло) или лягут (ждём) на копилку вне прогноза — это «Отложено», не «На руках».
    Счёт — операции «пришло», иначе указанный в ожидании."""
    acc = None
    if e["operation_id"]:
        acc = common.row(conn, "SELECT a.* FROM operations o JOIN accounts a ON a.id=o.account_id "
                               "WHERE o.id=? AND o.deleted_at IS NULL", (e["operation_id"],))
    if acc is None and e["account_id"]:
        acc = common.row(conn, "SELECT * FROM accounts WHERE id=?", (e["account_id"],))
    return bool(acc) and acc["kind"] in plan.SAVINGS_KINDS and not acc["in_forecast"] and not acc["is_archived"]


def _savings(conn: sqlite3.Connection, accs: list, month: str, at: str, past: bool, kgs) -> dict:
    """S1/S2: «Отложено» — все неархивные копилки, независимо от in_forecast (решение 9 не трогаем).

    Логика владельца (2026-12-07): деньги на копилке — отложены, «на руках» они, только когда выведены
    на банк. Поэтому доход, пришедший на копилку, в доходы месяца не входит — он в остатке копилки. Галочка
    forecast_include_savings добавляет в (а) весь текущий остаток копилок вне прогноза (копилка в прогнозе уже
    в «остатках») и ожидаемые доходы на копилку. this_month_kgs — для подписи «из них в декабре».
    Прошедшие месяцы галочка не меняет.
    """
    start_at = f"{timeutil.month_bounds(month)[0].isoformat()}T00:00:00+06:00"
    items, total, start_total, added = [], 0, 0, 0
    for acc in accs:
        if acc["kind"] not in plan.SAVINGS_KINDS:
            continue
        bal, _ = accounts.balance_at(conn, acc["id"], at)
        start, _ = accounts.balance_at(conn, acc["id"], start_at)
        bal_kgs, start_kgs = kgs(bal, acc["currency"]), kgs(start, acc["currency"])
        total += bal_kgs
        start_total += start_kgs
        if not acc["in_forecast"]:
            added += max(bal_kgs, 0)
        items.append({"account_id": acc["id"], "name": acc["name"], "currency": acc["currency"], "balance": bal,
                      "balance_kgs": bal_kgs, "month_start_kgs": start_kgs, "in_forecast": bool(acc["in_forecast"])})
    included = bool(settings.get(conn, "forecast_include_savings")) and not past
    return {"total_kgs": total, "month_start_kgs": start_total, "this_month_kgs": total - start_total,
            "added_kgs": added, "included": included, "items": items}


def forecast(conn: sqlite3.Connection, month: str | None = None) -> dict:
    """ForecastOut. Ожидания из планов должны быть уже созданы (plan.create_plan_incomes)."""
    month = month or timeutil.current_month()
    today = timeutil.today()
    now = timeutil.now_ts()
    past = month < timeutil.current_month()
    # T4-13: прошедший месяц — остатки и кредитка на его конец, а не на сегодня
    at = f"{timeutil.month_bounds(month)[1].isoformat()}T23:59:59+06:00" if past else now
    days_left = timeutil.days_left(month, today)
    rate = rates.effective(conn, today)
    warnings: list[dict] = []

    def kgs(amount: int, currency: str) -> int:
        return money.convert(amount, currency, rates.rate_e4(conn, currency, today))

    accs = common.rows(conn, "SELECT * FROM accounts WHERE is_archived=0 ORDER BY sort, id")
    balance_items, credit_items, excluded = [], [], []
    for acc in accs:
        out = accounts.account_out(conn, acc, at)
        if acc["kind"] == "credit_card":
            used = out["credit_used"]
            credit_items.append(_line(f"{acc['name']} — погасить целиком", used, acc["currency"],
                                      kgs(used, acc["currency"]), None, "due", True, "account", acc["id"]))
            # S3: карта «в плюсе» — свои деньги сверх лимита; это остаток, как у прочих счетов (in_forecast)
            if out["balance"] > 0:
                balance_items.append(_line(f"{acc['name']} — свои деньги", out["balance"], acc["currency"],
                                           out["balance_kgs"], None, "balance", bool(acc["in_forecast"]),
                                           "account", acc["id"]))
                if not acc["in_forecast"]:
                    excluded.append(acc["name"])
        elif acc["kind"] in plan.SAVINGS_KINDS and not acc["in_forecast"]:
            continue                                  # S3: копилка вне прогноза — в «Отложено», не здесь
        else:
            # S4 (2026-12-08): выключенный счёт остаётся строкой блока (галочка снята) — чтобы включить обратно
            balance_items.append(_line(acc["name"], out["balance"], acc["currency"], out["balance_kgs"], None,
                                       "balance", bool(acc["in_forecast"]), "account", acc["id"]))
            if not acc["in_forecast"]:
                excluded.append(acc["name"])
    # T4-2 (решение 9): выключенные счета — честная тихая строка, без призыва включить
    if excluded and not any(it["included"] for it in balance_items):
        balances_note = "Остатки счетов не учитываются"
    elif excluded:
        balances_note = "Не учитываются остатки: " + ", ".join(excluded)
    else:
        balances_note = None
    savings_block = _savings(conn, accs, month, at, past, kgs)

    income_items = []
    for e in plan.income_rows(conn, month):
        if e["status"] == "cancelled":
            continue
        waiting = e["status"] == "expected"
        amount_kgs, included = plan.income_out(conn, e)["amount_kgs"], waiting and bool(e["include_in_forecast"])
        to_sav = _to_savings(conn, e)
        # S5 (2026-12-08): пришедший доход — это уже остаток своего счёта. Счёт включён — он в «Остатках»; выключен
        # владельцем — значит, без этих денег (снял галочку со счёта — пришедший на него доход не возвращается строкой).
        # Строка остаётся для истории с фактической суммой, в (а) не входит. Было T5-R1: считать её, если счёт выключен.
        got = _received_outside(conn, e) if e["status"] == "received" else None
        if got:
            amount_kgs = kgs(got["amount"], got["currency"])
        if to_sav:       # S2: на копилку — это «Отложено»: ждём → в (а) только с галочкой
            included = included and savings_block["included"]
        income_items.append(_line(e["title"], e["amount"], e["currency"], amount_kgs, e["window_from"], e["status"],
                                  included, "expected_income", e["id"], to_sav))

    return_items = []
    left_to_expect: dict[int, int] = {}
    promise_rows = common.rows(conn, "SELECT * FROM promises WHERE status='open' ORDER BY id")
    for p in promise_rows:
        due = (p["due_from"] or p["due_to"] or "")[:7]
        due_end = (p["due_to"] or p["due_from"] or "")[:7]
        if due and not (due <= month <= due_end):
            continue
        out = debts.promise_out(conn, p)
        pid = p["person_id"]
        if pid not in left_to_expect:
            left_to_expect[pid] = max(debts.owed(conn, pid)[0], 0)
        amount = min(out["expected_amount"], left_to_expect[pid])   # не больше самого долга
        if amount < debts.DUST:
            continue
        left_to_expect[pid] -= amount
        title = f"{out['person_name']} — {p['text'] or 'обещал вернуть'}"
        return_items.append(_line(title, amount, "KGS", amount, p["due_from"], "expected",
                                  bool(p["include_in_forecast"]), "promise", p["id"]))
    if not past:       # все, кто должен, — и без обещания: в (а) только с галочкой владельца на человеке
        rest = [(left_to_expect.get(p["id"], debts.owed(conn, p["id"])[0]), p)
                for p in common.rows(conn, "SELECT * FROM people ORDER BY id")]
        for amount, p in sorted(rest, key=lambda x: -x[0]):
            if amount >= debts.DUST:
                return_items.append(_line(p["display_name"], amount, "KGS", amount, None, "expected",
                                          bool(p["in_forecast"]), "person", p["id"]))

    obligation_items = []
    for ob in plan.obligation_rows(conn):
        due = plan.due_in(ob, month)
        if not due or not ob["mandatory"]:
            continue
        state = plan.payment_state(conn, ob, month)
        counted = bool(ob["include_in_forecast"])
        amount_kgs = 0 if ob["amount"] is None else kgs(ob["amount"], ob["currency"])
        if state == "paid":
            status, included = "paid", False
        elif state == "skipped":
            status, included = "excluded", False
        elif ob["amount"] is None:
            status, included = "unknown_amount", counted
            if counted:
                warnings.append({"code": "amount_unknown", "ref": {"entity": "obligation", "id": ob["id"]},
                                 "text": f"У платежа «{ob['title']}» нет суммы — в прогноз не вошёл."})
        else:
            status, included = "due", counted
        obligation_items.append(_line(ob["title"], ob["amount"], ob["currency"], amount_kgs, str(due), status,
                                      included, "obligation", ob["id"]))

    purchase_items = []
    for p in plan.purchase_rows(conn):
        if p["target_month"] != month or p["status"] != "planned":
            continue
        unknown = p["amount"] is None
        if unknown and p["include_in_forecast"]:
            warnings.append({"code": "amount_unknown", "ref": {"entity": "purchase", "id": p["id"]},
                             "text": f"У покупки «{p['title']}» нет суммы — в прогноз не вошла."})
        purchase_items.append(_line(p["title"], p["amount"], p["currency"],
                                    0 if unknown else kgs(p["amount"], p["currency"]), None,
                                    "unknown_amount" if unknown else "planned", bool(p["include_in_forecast"]),
                                    "purchase", p["id"]))

    balances, incomes, returns = _block(balance_items), _block(income_items), _block(return_items)
    obligations, credit, purchases = _block(obligation_items), _block(credit_items), _block(purchase_items)
    on_hand_a = (balances["total"] + incomes["total"] + returns["total"]
                 - obligations["total"] - credit["total"] - purchases["total"])
    if savings_block["included"]:                     # S1/S2: весь остаток копилок вне прогноза
        on_hand_a += savings_block["added_kgs"]
    avg = avg_spend(conn, month, days_left)
    on_hand_b = on_hand_a - avg["remaining"]
    saved, saved_source = plan.saved_for(conn, month)
    goals_need = 0
    if month == timeutil.current_month():          # цели «учитывать в прогнозе»: нужно отложить в этом месяце
        from budget.services import goals

        goals_need, _ = goals.monthly_need(conn)
    spendable = on_hand_a - saved - goals_need
    after_regular = on_hand_b - saved - goals_need

    for e in plan.income_rows(conn, month):              # T4-4: деньги, похоже, уже записаны доходом
        if e["status"] != "expected" or not e["include_in_forecast"]:
            continue
        op = plan.recorded_income_for(conn, e)
        if op:
            warnings.append({"code": "income_maybe_received", "ref": {"entity": "expected_income", "id": e["id"],
                                                                         "operation_id": op["id"], "day": op["day"]},
                             "text": f"«{e['title']}», похоже, уже пришло — запись {timeutil.ru_date(op['day'])}. "
                                     f"Отметь «пришло», иначе эти деньги посчитаются дважды."})
    if past:
        warnings.append({"code": "past_month", "ref": None,
                         "text": f"Прошедший месяц: остатки на {timeutil.ru_date(at)}, дней не осталось."})
    if rate["source"] == "manual":
        text = f"Курс $ ручной: {money.format_rate(rate['rate_e4'])} с {timeutil.ru_date(rate['date'])}."
        nbkr = rates.rates_out(conn, today)["nbkr"]
        text += (f" У НБКР — {money.format_rate(nbkr['rate_e4'])}." if nbkr
                 else " Автокурс НБКР ещё не загружен.")
        warnings.append({"code": "rate_manual", "ref": None, "text": text})
    elif rate["source"] == "fallback":
        warnings.append({"code": "rate_fallback", "ref": None,
                         "text": f"Курса $ нет — считаю по запасному {money.format_rate(rate['rate_e4'])}."})

    def per_day(value: int) -> int:
        return value // days_left if days_left else 0

    return {"month": month, "as_of": at, "days_left": days_left, "rate": rate, "balances": balances,
            "balances_excluded": len(excluded), "balances_note": balances_note,
            "incomes": incomes, "returns": returns, "obligations": obligations, "credit_payoff": credit,
            "purchases": purchases, "savings": savings_block, "on_hand_a": on_hand_a, "avg_spend": avg, "on_hand_b": on_hand_b,
            "saved": saved, "saved_source": saved_source, "goals": goals_need, "spendable": spendable,
            "spendable_per_day": per_day(spendable), "after_regular": after_regular,
            "after_regular_per_day": per_day(after_regular), "warnings": warnings}
