"""Тексты ответов бота. Без разметки (parse_mode не нужен — имена и комментарии не надо экранировать).

Все цифры берутся из тех же сервисов, что отдают API ядра.
"""
from __future__ import annotations

import sqlite3
from datetime import timedelta

from budget import money, timeutil
from budget.bot import drafts, fmt
from budget.enums import OP_TYPE_LABELS
from budget.services import (calendar_events, categories, common, debts, forecast, hints, plan, quickparse, rates,
                             reports, settings)

HELP = """Пиши обычным текстом — я разберу и покажу карточку, запишу после кнопки «Сохранить».

Примеры:
350 кофе
такси 280 карта
дал Саше 3000
Саша вернул 5000
+80000 зарплата
Несколько записей — через «;» или с новой строки.
Выписку банка (PDF Симбанка, XLS Мбанка) пришли файлом: загружу и спрошу про непонятное.

Команды:
/onhand — сколько будет на руках к концу месяца
/month — расходы месяца по группам (/month 2026-11)
/today — траты за сегодня
/debts — кто сколько должен
/person имя — коротко из досье
/undo — отменить последнюю запись
/rate — курс $ (/rate 87.5 — ручной, /rate auto — снова НБКР)
/digest weekly | daily | off — сводка
/budget — чей бюджет открыт
/app — открыть приложение
/help — эта справка"""

VIEW_HELP = """Этот бюджет тебе открыт только на просмотр: записывать и менять в нём нельзя.

Команды:
/onhand — сколько будет на руках к концу месяца
/month — расходы месяца по группам (/month 2026-11)
/today — траты за сегодня
/debts — кто сколько должен
/person имя — коротко из досье
/rate — курс $
/digest now — сводка
/budget — выбрать другой бюджет
/app — открыть приложение
/help — эта справка"""

ASK = {"amount": "Нет суммы — напиши ещё раз с суммой.",
       "too_large": "Слишком большая сумма — проверь, не лишние ли цифры, и напиши ещё раз.",
       "unsupported_currency": "Рубли не поддерживаю — напиши в сомах или $.",
       "bad_date": "Нет такой даты — проверь число и напиши ещё раз.", "type": "Кто кому вернул?",
       "person_id": "Кто это?", "account_id": "Какой счёт?", "category_id": "Какая категория?"}


def problem_text(p: dict, first: str) -> str:
    """Что сказать, когда записать нельзя. Причины «нет суммы» и «нет такой даты» приходят из разбора (T5-R3/R5/R6)."""
    reasons = p.get("missing") or []
    if first == "bad_date":
        return ASK["bad_date"]
    if first == "amount":
        for reason in ("too_large", "unsupported_currency"):
            if reason in reasons:
                return ASK[reason]
    return ASK[first]


def _name(conn: sqlite3.Connection, table: str, ident: int | None, column: str = "name") -> str | None:
    if not ident:
        return None
    return common.scalar(conn, f"SELECT {column} FROM {table} WHERE id=?", (ident,))  # noqa: S608


def _category(conn: sqlite3.Connection, ident: int | None) -> str | None:
    cat = categories.cat_by_id(conn, ident) if ident else None
    return cat["name"] if cat else None


# ------------------------------------------------------------------ карточка черновика
def card(conn: sqlite3.Connection, draft: dict) -> str:
    p = draft["parsed"]
    lines = [f"Черновик: {OP_TYPE_LABELS.get(p['type'], p['type'])}"]
    if p["amount"] is not None:
        line = f"Сумма: {fmt.amount(abs(p['amount']), p['currency'])}"
        if p["currency"] == "USD":
            som = money.to_kgs(abs(p["amount"]), rates.rate_e4(conn, "USD", drafts.when(draft)[:10]))
            line += f" (≈ {fmt.som(som)})"
        lines.append(line)
    if p.get("ts"):
        lines.append(f"Дата: {fmt.day(p['ts'][:10])}")
    if p["type"] in ("expense", "income"):
        lines.append(f"Категория: {_category(conn, p['category_id']) or 'не выбрана'}")
    account = _name(conn, "accounts", p["account_id"])
    lines.append(f"Счёт: {account or 'не выбран'}")
    person = _name(conn, "people", p["person_id"], "display_name")
    if person:
        lines.append(f"Человек: {person}")
    elif p.get("new_person"):
        lines.append(f"Человек: «{p['new_person']}» — в людях такого нет")
    elif p["type"] in drafts.NEEDS_PERSON or p["person_candidates"]:
        lines.append("Человек: не выбран")
    if p["comment"]:
        lines.append(f"Комментарий: {p['comment']}")
    if p["type"] == "saving" and p["amount"] is not None and p["account_id"]:
        target = drafts.savings_account(conn, p)
        if target:
            source = common.row(conn, "SELECT * FROM accounts WHERE id=?", (p["account_id"],))
            got = drafts.savings_amount(conn, p, source, target, drafts.when(draft)[:10])
            tail = f" (≈ {fmt.amount(got, target['currency'])})" if got is not None else ""
            lines.append(f"Куда: {target['name']}{tail}")
    if p.get("fee_possible") and p["amount"] is not None:
        acc = common.row(conn, "SELECT transfer_fee_bp FROM accounts WHERE id=?", (p["account_id"],)) \
            if p["account_id"] else None
        pct = f"{acc['transfer_fee_bp'] / 100:g}%" if acc else "3%"
        if p["fee"]:
            if p["type"] == "loan_out" and settings.get(conn, "loan_fee_to_debt"):
                lines.append(f"Кредитные средства +{pct}: да. Комиссия {fmt.amount(p['fee'], p['currency'])}, "
                             f"в долг: {fmt.amount(abs(p['amount']) + p['fee'], p['currency'])}")
            else:
                lines.append(f"Кредитные средства +{pct}: да. Комиссия {fmt.amount(p['fee'], p['currency'])}, "
                             f"со счёта спишется {fmt.amount(abs(p['amount']) + p['fee'], p['currency'])}")
        else:
            lines.append(f"Кредитные средства +{pct}: нет — свои деньги, без комиссии.")
    need = drafts.missing(p)
    if need:
        lines += ["", problem_text(p, need[0])]
        if need[0] == "person_id":
            lines.append("Нужного нет — можно завести нового кнопкой." if p.get("new_person")
                         else "Нет в кнопках — заведи человека в приложении.")
    elif p["confidence"] < 0.7 and p["type"] in ("expense", "income"):
        lines += ["", "Не уверен в категории — проверь."]
    return "\n".join(lines)


def money_text(op: dict) -> str:
    """Доллары видно вместе с сомами: что ввели, и что стало на счёте или в итогах."""
    on_account = fmt.amount(abs(op["amount"]), op["currency"])
    if op.get("orig_currency"):
        return f"{fmt.amount(abs(op['orig_amount']), op['orig_currency'])} (на счёте {on_account})"
    if op["currency"] != "KGS":
        return f"{on_account} (≈ {fmt.som(abs(op['amount_kgs']))})"
    return on_account


def operation_line(op: dict) -> str:
    parts = [OP_TYPE_LABELS.get(op["type"], op["type"]), money_text(op)]
    for value in (op["category_name"], op["person_name"], op["account_name"]):
        if value:
            parts.append(value)
    return " · ".join(parts)


def _warning_text(w: dict) -> str:
    """Текст ядра про комиссию с кредитки: в боте «своими деньгами» — это кнопка на карточке (T5-R7)."""
    if w.get("code") != "fee_applied":
        return w["text"]
    first = w["text"].split(". ")[0].rstrip(".") + "."
    tail = " Добавил к долгу." if "Добавил к долгу" in w["text"] else ""
    return (f"{first}{tail} Если деньги свои — отмени запись и на новой карточке выключи "
            "«Кредитные средства»: комиссии не будет.")


def recorded(conn: sqlite3.Connection, result: dict) -> str:
    lines = [f"Записал: {operation_line(result['operation'])}"]
    event = result["debt_event"]
    if event:
        to_me, mine = debts.owed(conn, event["person_id"])
        name = result["operation"]["person_name"]
        if mine >= debts.DUST:
            lines.append(f"{name}: я должен {fmt.som(mine)}")
        elif to_me <= -debts.DUST:
            lines.append(f"{name}: переплатил мне {fmt.som(-to_me)}")      # T5-13: не «должен мне −2 000»
        else:
            lines.append(f"{name}: должен мне {fmt.som(to_me)}")
    lines += [_warning_text(w) for w in result["warnings"]]
    return "\n".join(lines)


# ------------------------------------------------------------------ «на руках»
def onhand(conn: sqlite3.Connection, month: str) -> str:
    f = forecast.forecast(conn, month)
    lines = [
        f"На руках к концу месяца — {fmt.month_title(f['month'])}",
        "",
        f"(а) все поступления минус обязательные и кредитка: {fmt.som_round(f['on_hand_a'])}",
        f"(б) то же минус обычные траты: {fmt.som_round(f['on_hand_b'])}",
        "",
        f"Отложил: {fmt.som_round(f['saved'])}",
        f"Можно тратить: {fmt.som_round(f['spendable'])}",
        f"В день: {fmt.som_round(f['spendable_per_day'])} (дней осталось: {f['days_left']})",
        "",
        f"Остатки на счетах: {fmt.som_round(f['balances']['total'])}",
        *([f"({f['balances_note'].lower()})"] if f.get("balances_note") else []),
        f"Ждём доходы: {fmt.som_round(f['incomes']['total'])}",
        f"Ждём возвраты: {fmt.som_round(f['returns']['total'])}",
        f"Обязательные: {fmt.som_round(f['obligations']['total'])}",
        f"Погасить кредитку: {fmt.som_round(f['credit_payoff']['total'])}",
    ]
    if f["purchases"]["total"]:
        lines.append(f"Покупки: {fmt.som_round(f['purchases']['total'])}")
    if f["warnings"]:
        lines.append("")
        lines += [w["text"] for w in f["warnings"]]
    return "\n".join(lines)


# ------------------------------------------------------------------ расходы
def month_text(conn: sqlite3.Connection, month: str) -> str:
    r = reports.month_report(conn, month)
    lines = [f"{fmt.month_title(month)}", f"Расходы: {fmt.som_round(r['real_expenses'])}",
             f"Доход: {fmt.som_round(r['income']['total'])}", ""]
    if not r["groups"]:
        lines.append("Расходов пока нет.")
    for g in r["groups"]:
        lines.append(f"{g['name']}: {fmt.som_round(g['total'])} ({g['share_pct']:.0f}%)")
        if g["limit"] and g["limit"]["state"] != "ok":
            lines[-1] += f" — лимит {g['limit']['pct']}%"
    if r["partner_net"]:
        group = next((g["name"] for g in r["groups"] if g.get("code") == "partner"), "группы близкого человека")
        lines += ["", f"Без {group}: {fmt.som_round(r['real_expenses_without_partner'])}"]
    if r["review_count"]:
        lines.append(f"Непонятных операций: {r['review_count']}")
    return "\n".join(lines)


def _groups_between(conn: sqlite3.Connection, first: str, last: str) -> list[dict]:
    return common.rows(conn, """
        SELECT g.name, -SUM(o.amount_kgs) AS total FROM v_ops o JOIN category_groups g ON g.code=o.group_code
        WHERE o.type='expense' AND o.day BETWEEN ? AND ? GROUP BY g.id HAVING total<>0 ORDER BY total DESC""",
                       (first, last))


def _spent_between(conn: sqlite3.Connection, first: str, last: str) -> int:
    return -common.scalar(conn, "SELECT COALESCE(SUM(amount_kgs),0) FROM v_ops WHERE type='expense' "
                                "AND day BETWEEN ? AND ?", (first, last))


def today_text(conn: sqlite3.Connection, hide: bool = False) -> str:
    day = str(timeutil.today())
    ops = common.rows(conn, "SELECT merchant, comment, category_name, amount_kgs FROM v_ops "
                            "WHERE type='expense' AND day=? ORDER BY ts, id", (day,))
    if not ops:
        return f"Сегодня, {fmt.day(day)}, трат не записано."
    lines = [f"Сегодня, {fmt.day(day)}: {fmt.som(_spent_between(conn, day, day))}"]
    for o in ops[-30:]:
        what = (None if hide else o["comment"]) or o["merchant"] or o["category_name"] or "без названия"
        lines.append(f"{fmt.som(-o['amount_kgs'])} — {what}")
    return "\n".join(lines)


# ------------------------------------------------------------------ долги
def _promise_text(promise: dict, hide: bool = False) -> str:
    """hide — просмотрщик (В-2): тексты обещаний («за ноутбук…») ему не показываем, только срок."""
    first, last = promise.get("due_from"), promise.get("due_to")
    when = ""
    if first and last and first != last:
        when = f" ({fmt.day(first)}–{fmt.day(last)})"
    elif first or last:
        when = f" ({fmt.day(first or last)})"
    late = " — просрочено" if promise.get("overdue") else ""
    return f"{'обещал вернуть' if hide else promise.get('text') or 'обещал вернуть'}{when}{late}"


def debts_text(conn: sqlite3.Connection, hide: bool = False) -> str:
    out = debts.debts_out(conn)
    lines = [f"Мне должны: {fmt.som(out['owed_to_me_total'])}"]
    for p in out["people"]:
        if p["owed_to_me"] < debts.DUST:
            continue
        lines.append(f"• {p['display_name']}: {fmt.som(p['owed_to_me'])}")
        if p["promise"]:
            lines.append(f"   {_promise_text(p['promise'], hide)}")
    mine = [p for p in out["people"] if p["i_owe"] >= debts.DUST]
    if mine:
        lines += ["", f"Я должен: {fmt.som(out['i_owe_total'])}"]
        lines += [f"• {p['display_name']}: {fmt.som(p['i_owe'])}" for p in mine]
    if out["overpaid_total"]:
        lines += ["", f"Переплатили мне: {fmt.som(out['overpaid_total'])}"]
    return "\n".join(lines)


def find_people(conn: sqlite3.Connection, query: str) -> list[dict]:
    """Поиск по имени так же, как в быстром вводе (падежи, алиасы)."""
    words = query.split()
    ids, _ = quickparse._People(conn).find(words)  # noqa: SLF001 — тот же разбор имён, что у /quick/parse
    return [common.row(conn, "SELECT id, display_name FROM people WHERE id=?", (i,)) for i in ids]


def person_text(conn: sqlite3.Connection, person_id: int, hide: bool = False) -> tuple[str, bool]:
    """→ (текст досье, есть ли долг — тогда нужна кнопка «Напомнить»)."""
    d = debts.dossier(conn, person_id)
    stats, rel = d["stats"], d["reliability"]
    to_me, mine = debts.owed(conn, person_id)
    lines = [d["person"]["display_name"], ""]
    if mine >= debts.DUST:
        lines.append(f"Я должен: {fmt.som(mine)}")
    elif to_me <= -debts.DUST:
        lines.append(f"Переплатил мне: {fmt.som(-to_me)}")                  # T5-13
    else:
        lines.append(f"Должен мне: {fmt.som(to_me)}")
    lines += [f"Брал всего: {fmt.som(stats['lent_total'])} (займов: {stats['loans_count']})",
              f"Вернул всего: {fmt.som(stats['repaid_total'])}"]
    if stats["forgiven_total"]:
        lines.append(f"Прощено: {fmt.som(stats['forgiven_total'])}")
    if stats["avg_repay_days"] is not None:
        lines.append(f"Средний срок возврата: {stats['avg_repay_days']:g} дн.")
    if stats["open_days"] is not None:
        lines.append(f"Долг висит: {stats['open_days']} дн." + (" — просрочен" if stats["overdue"] else ""))
    score = f" — {rel['score']}/100" if rel["score"] is not None else ""
    lines.append(f"Надёжность: {rel['label_text']}{score}")
    for p in d["promises"]:
        if p["status"] == "open":
            lines.append(f"Обещание: {_promise_text(p, hide)}")
    events = sorted(d["events"], key=lambda e: (e["date"], e["id"]))[-5:]
    if events:
        labels = {"lent": "дал", "repaid": "вернул", "borrowed": "я взял", "repaid_by_me": "я вернул",
                  "forgiven": "простил"}
        lines += ["", "Последнее:"]
        lines += [f"{fmt.day(e['date'])}.{e['date'][:4]} {labels.get(e['kind'], e['kind'])} {fmt.som(e['amount'])}"
                  for e in reversed(events)]
    return "\n".join(lines), to_me >= debts.DUST


# ------------------------------------------------------------------ курс
def rate_text(conn: sqlite3.Connection) -> str:
    out = rates.rates_out(conn)
    effective = out["effective"]
    source = {"manual": "ручной", "nbkr": "НБКР", "fallback": "запасной"}[effective["source"]]
    lines = [f"Курс $: {money.format_rate(effective['rate_e4'])} ({source})"]
    if effective["source"] == "manual" and out["nbkr"]:
        lines.append(f"У НБКР: {money.format_rate(out['nbkr']['rate_e4'])}")
    lines.append("/rate 87.5 — задать вручную, /rate auto — снова НБКР")
    return "\n".join(lines)


# ------------------------------------------------------------------ сводка
def digest(conn: sqlite3.Connection, period: str, *, with_hints: bool = True, hide: bool = False) -> str:
    """with_hints=False — для просмотра чужого бюджета: подсказки видит только владелец (accounts.md §4)."""
    today = timeutil.today()
    first = today - timedelta(days=6 if period == "weekly" else 0)
    title = (f"Сводка за неделю {fmt.day(first)}–{fmt.day(today)}" if period == "weekly"
             else f"Сводка за {fmt.day(today)}")
    lines = [title, "", f"Расходы: {fmt.som_round(_spent_between(conn, str(first), str(today)))}"]
    lines += [f"• {g['name']}: {fmt.som_round(g['total'])}" for g in _groups_between(conn, str(first), str(today))]

    out = debts.debts_out(conn)
    lines += ["", f"Мне должны: {fmt.som(out['owed_to_me_total'])}"]
    lines += [f"• {p['display_name']}: {fmt.som(p['owed_to_me'])}"
              for p in out["people"] if p["owed_to_me"] >= debts.DUST][:8]
    if out["i_owe_total"]:
        lines.append(f"Я должен: {fmt.som(out['i_owe_total'])}")

    f = forecast.forecast(conn, timeutil.current_month())
    lines += ["", f"На руках к концу месяца: (а) {fmt.som_round(f['on_hand_a'])}, "
                  f"(б) {fmt.som_round(f['on_hand_b'])}",
              f"Можно тратить: {fmt.som_round(f['spendable'])}, в день {fmt.som_round(f['spendable_per_day'])}"]

    events = calendar_events.calendar(conn, today, today + timedelta(days=7))["items"]
    if events:
        lines += ["", "Ближайшая неделя:"]
        for e in events[:8]:
            value = "" if e["amount_kgs"] is None else f" — {fmt.som_round(e['amount_kgs'])}"
            title = e["title"].split(":", 1)[0] + ": обещание вернуть долг" if hide and e["kind"] == "promise"                 else e["title"]
            lines.append(f"• {fmt.day(e['date'])} {title}{value}")
    found = hints.hints(conn)["items"] if with_hints else []
    alerts = [h for h in found if h["level"] in ("warn", "alert")]
    if alerts:
        lines += [""] + [f"⚠ {h['title']}: {h['text']}" for h in alerts[:5]]
    return "\n".join(lines)


def months_to_prepare() -> list[str]:
    """Месяцы, для которых перед прогнозом и календарём нужны ожидания из планов доходов."""
    today = timeutil.today()
    return calendar_events.months_between(today, today + timedelta(days=7))


def ensure_months(db, months: list[str]) -> None:
    with db.read() as conn:
        missing = plan.missing_plan_incomes(conn, months)
    if missing:
        with db.write() as conn:
            plan.create_plan_incomes(conn, months)
