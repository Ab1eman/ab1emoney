"""Подсказки (contract.md §6.11). Только читают базу и ничего не отправляют."""
from __future__ import annotations

import sqlite3
from datetime import date, datetime, timedelta

from budget import money, timeutil
from budget.services import common, debts, plan, rates, settings

SOON_DAYS = 3
BACKUP_OLD_DAYS = 7


def _hint(code: str, level: str, title: str, text: str, amount: int | None = None, entity: str | None = None,
          ident: int | None = None) -> dict:
    return {"code": code, "level": level, "title": title, "text": text, "amount": amount,
            "ref": {"entity": entity, "id": ident} if entity else None}


def _plural(n: int, one: str, few: str, many: str) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return one
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return few
    return many


def _credit_fee(conn: sqlite3.Connection, months: list[str]) -> list[dict]:
    for month in months:
        total = -common.scalar(conn, "SELECT COALESCE(SUM(amount_kgs),0) FROM v_ops WHERE is_fee=1 AND month=?",
                               (month,))
        if total > 0:
            name = timeutil.MONTHS_ACC[int(month[5:]) - 1]
            return [_hint("credit_fee", "info", "Переводы людям — своими деньгами",
                          f"За {name} 3% кредитки за переводы людям стоили {money.format_som(total)} сом. "
                          f"Переводы со своих денег такой комиссии не берут.", total)]
    return []


def _duplicate_subscriptions(conn: sqlite3.Connection, months: list[str]) -> list[dict]:
    """Два списания одной подписки за месяц. «Прочие сервисы» сравниваем по названию: там разные услуги."""
    for month in months:
        charges = common.rows(conn, "SELECT id, day, amount_kgs, category_code, category_name, merchant "
                                    "FROM v_ops WHERE type='expense' AND amount<0 AND group_code='subs' AND month=? "
                                    "ORDER BY ts, id", (month,))
        found: dict[tuple, list[dict]] = {}
        for c in charges:
            key = (c["category_code"], c["merchant"] if c["category_code"] == "subs.other" else None)
            found.setdefault(key, []).append(c)
        out = []
        for (code, merchant), items in found.items():
            if len(items) < 2:
                continue
            name = merchant or items[0]["category_name"]
            listed = " и ".join(f"{money.format_som(-c['amount_kgs'])} ({timeutil.ru_date(c['day'])})" for c in items)
            title = f"Две подписки {name}" if len(items) == 2 else f"{name}: списаний — {len(items)}"
            month_text = timeutil.MONTHS_PREP[int(month[5:]) - 1]
            out.append(_hint("duplicate_subscription", "warn", title,
                             f"В {month_text} «{name}» списали {len(items)} раза: {listed}. "
                             f"Проверь, не осталась ли лишняя подписка.", -items[0]["amount_kgs"], "operation",
                             items[0]["id"]))
        if out:
            return out
    return []


def _promises(conn: sqlite3.Connection, today: date) -> list[dict]:
    overdue, soon = [], {}
    for p in debts.promise_rows(conn, status="open"):
        out = debts.promise_out(conn, p)
        if out["expected_amount"] < debts.DUST:
            continue
        who = f"{out['person_name']} {money.format_som(out['expected_amount'])}"
        if out["overdue"]:
            overdue.append(_hint("promise_overdue", "alert", "Обещали вернуть — срок прошёл",
                                 f"{who} сом: срок был до {timeutil.ru_date(p['due_to'])}.",
                                 out["expected_amount"], "promise", p["id"]))
            continue
        start = p["due_from"] or p["due_to"]
        if start and date.fromisoformat(start) <= today + timedelta(days=SOON_DAYS):
            soon.setdefault((start, p["due_to"] or start), []).append((p["id"], who, out["expected_amount"]))
    due = []
    for (start, end), items in sorted(soon.items()):
        window = timeutil.ru_date(start) if start == end else f"{timeutil.ru_date(start)}–{timeutil.ru_date(end)}"
        names = ", ".join(who for _, who, _ in items)
        due.append(_hint("promise_due", "info", "Скоро вернут долги", f"{window} обещали вернуть: {names}.",
                         sum(a for _, _, a in items), "promise", items[0][0]))
    return overdue + due


def _obligations(conn: sqlite3.Connection, today: date) -> list[dict]:
    out = []
    months = sorted({timeutil.month_of(today), timeutil.month_of(today + timedelta(days=SOON_DAYS))})
    for ob in plan.obligation_rows(conn):
        for month in months:
            due = plan.due_in(ob, month)
            if not due or not today <= due <= today + timedelta(days=SOON_DAYS) or plan.payment_state(conn, ob, month):
                continue
            kgs = plan.obligation_out(conn, ob)["amount_kgs"]
            amount = "" if kgs is None else f" ≈ {money.format_som(kgs)} сом"
            out.append(_hint("obligation_due", "info", f"{ob['title']} {timeutil.ru_date(due)}",
                             f"{ob['title']}{amount} спишется {timeutil.ru_date(due)}.", kgs, "obligation", ob["id"]))
    return out


def hints(conn: sqlite3.Connection, last_backup: str | None = None, check_backup: bool = False) -> dict:
    if not settings.get(conn, "hints_enabled"):
        return {"items": []}
    today = timeutil.today()
    current = timeutil.month_of(today)
    months = [current, timeutil.add_months(current, -1)]
    items = _promises(conn, today)
    items += _credit_fee(conn, months)
    items += _duplicate_subscriptions(conn, months)

    for status in plan.limits_status(conn, current)["items"]:
        if status["state"] != "ok":
            over = status["state"] == "over"
            items.append(_hint("limit", "alert" if over else "warn",
                               f"Лимит «{status['name']}»: {status['pct']}%",
                               f"Потрачено {money.format_som(status['spent'])} из "
                               f"{money.format_som(status['limit'])} сом.", status["spent"], "limit",
                               status["limit_id"]))
    items += _obligations(conn, today)

    rate = rates.effective(conn, today)
    if rate["source"] == "manual":
        items.append(_hint("rate_manual", "info", "Курс $ ручной",
                           f"Действует ручной курс {money.format_rate(rate['rate_e4'])} с "
                           f"{date.fromisoformat(rate['date']):%d.%m.%Y}."))
    review = common.scalar(conn, "SELECT COUNT(*) FROM v_ops WHERE status='review'")
    if review:
        word = _plural(review, "операция ждёт", "операции ждут", "операций ждут")
        items.append(_hint("review_pending", "warn", "Есть непонятные операции", f"{review} {word} ответа."))
    if check_backup:
        old = last_backup is None or \
            timeutil.now() - datetime.fromisoformat(last_backup) > timedelta(days=BACKUP_OLD_DAYS)
        if old:
            items.append(_hint("backup_old", "warn", "Давно не было копии",
                               "Резервной копии нет больше недели — сделай её в «Выгрузке и копиях»."))
    return {"items": items}
