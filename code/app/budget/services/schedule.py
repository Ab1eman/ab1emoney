"""Расписание напоминаний (волна 6, п. 5; contract.md §4.24): что напомнить сегодня и завтра. Только чтение.

Виды (`kind`):
* `promise`      — обещание должника со сроком сегодня или уже просроченное (открытое);
* `income_start` — окно ожидаемого дохода начинается сегодня или завтра;
* `income_end`   — окно ожидаемого дохода закончилось сегодня, а «пришло» не отмечено;
* `obligation`   — обязательный платёж / подписка спишется завтра (ещё не оплачен и не пропущен);
* `credit`       — кредитка использована на 80% лимита и больше.
Готовая строка `text` — деловым тоном; кнопки и отправку делает бот (B4). Какие виды слать — настройки
пользователя (настройки человека в core, GET/PATCH /me/reminders; сюда приходят готовым списком kinds).
"""
from __future__ import annotations

import sqlite3
from datetime import date, timedelta

from budget import money, timeutil
from budget.services import common, debts, plan

KINDS = ("promise", "income_start", "income_end", "obligation", "credit")
SETTING_OF = {"promise": "promises", "income_start": "incomes", "income_end": "incomes",
              "obligation": "obligations", "credit": "credit"}
CREDIT_PCT = 80


def _ru(d: str | date) -> str:
    d = date.fromisoformat(d) if isinstance(d, str) else d
    return f"{d.day:02d}.{d.month:02d}"


def _som(x: int) -> str:
    """T5-10: в напоминаниях — целые сомы с «сом» (половина — от нуля вверх, как fmt.som_round в боте)."""
    whole = (abs(x) + 50) // 100 * 100
    return money.format_som(-whole if x < 0 and whole else whole) + " сом"


def _usd(cents: int) -> str:
    """T5-10: доллары через запятую — «$4,99», «$100»."""
    return "$" + money.format_som(cents)


def _item(kind: str, on: str, title: str, text: str, amount, currency: str, amount_kgs, entity: str, ident: int,
          person_id: int | None = None) -> dict:
    return {"kind": kind, "date": on, "title": title, "text": text, "amount": amount, "currency": currency,
            "amount_kgs": amount_kgs, "person_id": person_id, "ref": {"entity": entity, "id": ident}}


def events(conn: sqlite3.Connection, today: date | None = None, kinds: tuple[str, ...] = KINDS) -> dict:
    today = today or timeutil.today()
    tomorrow = today + timedelta(days=1)
    t, tm = today.isoformat(), tomorrow.isoformat()
    items: list[dict] = []

    if "promise" in kinds:
        for p in debts.promise_rows(conn, status="open"):
            due = p["due_to"] or p["due_from"]
            if not due or due > t:
                continue
            out = debts.promise_out(conn, p)
            # T5-13: обещанное — не больше самого долга (переплатил или вернул — напоминать не о чем)
            out["expected_amount"] = min(out["expected_amount"], max(debts.owed(conn, p["person_id"])[0], 0))
            if out["expected_amount"] < debts.DUST:
                continue
            when = "сегодня" if due == t else f"срок прошёл {_ru(due)}"
            items.append(_item("promise", due, out["person_name"],
                               f"{out['person_name']}: обещал вернуть {_som(out['expected_amount'])} — {when}.",
                               out["expected_amount"], "KGS", out["expected_amount"], "promise", p["id"], p["person_id"]))

    if "income_start" in kinds or "income_end" in kinds:
        for e in common.rows(conn, "SELECT * FROM expected_incomes WHERE status='expected' AND "
                                   "(window_from IN (?, ?) OR window_to=?) ORDER BY window_from, id", (t, tm, t)):
            out = plan.income_out(conn, e)
            amount = _som(out["amount_kgs"]) if out["amount_kgs"] else "сумма не указана"
            if "income_start" in kinds and e["window_from"] in (t, tm):
                when = "сегодня" if e["window_from"] == t else "завтра"
                items.append(_item("income_start", e["window_from"], e["title"],
                                   f"Ожидается доход «{e['title']}» ({amount}): окно начинается {when}.",
                                   e["amount"], e["currency"], out["amount_kgs"], "expected_income", e["id"]))
            if "income_end" in kinds and e["window_to"] == t:
                items.append(_item("income_end", e["window_to"], e["title"],
                                   f"Доход «{e['title']}» ({amount}) не отмечен, а окно заканчивается сегодня.",
                                   e["amount"], e["currency"], out["amount_kgs"], "expected_income", e["id"]))

    if "obligation" in kinds:
        month = timeutil.month_of(tomorrow)
        for ob in plan.obligation_rows(conn):
            if plan.due_in(ob, month) != tomorrow or plan.payment_state(conn, ob, month) in ("paid", "skipped"):
                continue
            out = plan.obligation_out(conn, ob)
            shown = (_som(out["amount_kgs"]) if ob["currency"] == "KGS"
                     else f"{_usd(ob['amount'])} ≈ {_som(out['amount_kgs'])}")
            items.append(_item("obligation", tm, ob["title"], f"Завтра списание «{ob['title']}»: {shown}.",
                               ob["amount"], ob["currency"], out["amount_kgs"], "obligation", ob["id"]))

    if "credit" in kinds:
        from budget.services import accounts

        for acc in common.rows(conn, "SELECT * FROM accounts WHERE kind='credit_card' AND is_archived=0 "
                                     "AND credit_limit>0 ORDER BY sort, id"):
            out = accounts.account_out(conn, acc)
            used = out["credit_used"] or 0
            pct = money.div_round(100 * used, acc["credit_limit"])
            if pct >= CREDIT_PCT:
                items.append(_item("credit", t, acc["name"],
                                   f"Кредитка «{acc['name']}» использована на {pct}%: {_som(used)} из "
                                   f"{_som(acc['credit_limit'])}.", used, acc["currency"], used,
                                   "account", acc["id"]))

    order = {k: i for i, k in enumerate(KINDS)}
    items.sort(key=lambda x: (order[x["kind"]], x["date"], x["ref"]["id"]))
    return {"today": t, "tomorrow": tm, "items": items}
