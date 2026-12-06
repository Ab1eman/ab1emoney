"""Срок возврата (FIFO), просрочка и оценка надёжности 0–100 (contract.md §6.6).

Чистые функции от списка событий: базу не трогают.
"""
from __future__ import annotations

from datetime import date

from budget import timeutil
from budget.enums import RELIABILITY_LABELS


def fifo(events: list[dict]) -> tuple[float | None, int | None, date | None]:
    """События по (date, id) → (средний срок возврата, максимальный, дата старейшего непогашенного займа)."""
    avg, longest, open_since = _fifo(events)
    return (None if avg is None else round(avg, 1)), longest, open_since


def _fifo(events: list[dict]) -> tuple[float | None, int | None, date | None]:
    """Как fifo, но средний срок не округлён (T4-7: округляется только итог надёжности).

    T4-5: прощено больше, чем было долга на тот день (простил вперёд, займ записан позже) — излишек гасит
    следующие займы (так же считает остаток §6.3: lent − repaid − forgiven). Иначе долг числился бы открытым
    с даты давно закрытого займа. Излишек возврата (переплата) остаётся как был — на сроки возврата он влияет.
    """
    queue: list[list] = []          # [дата займа, остаток]
    chunks: list[tuple[int, int]] = []  # (сумма, дней)
    ahead = 0                       # прощено больше, чем было долга: погасит будущие займы
    for e in events:
        d = date.fromisoformat(e["date"])
        if e["kind"] == "lent":
            lot = [d, e["amount"]]
            part = min(ahead, lot[1])           # прощённый излишек закрывает следующий займ
            ahead -= part
            lot[1] -= part
            if lot[1] > 0:
                queue.append(lot)
        elif e["kind"] in ("repaid", "forgiven"):
            left = e["amount"]
            while left > 0 and queue:
                head = queue[0]
                part = min(left, head[1])
                if e["kind"] == "repaid":     # прощение гасит займ, но это не возврат и не «срок возврата»
                    chunks.append((part, max(0, (d - head[0]).days)))
                head[1] -= part
                left -= part
                if head[1] == 0:
                    queue.pop(0)
            if e["kind"] == "forgiven":
                ahead += left
    # копейки (< 1 сома) не держат долг «открытым»
    open_since = next((d for d, rest in queue if rest >= 100), None)
    total = sum(a for a, _ in chunks)
    avg = sum(a * n for a, n in chunks) / total if total else None
    return avg, max((n for _, n in chunks), default=None), open_since


def overdue_state(open_days: int | None, open_promises: list[dict], today: date, limit_days: int) -> tuple[bool, str | None]:
    """Просрочка: прошло открытое обещание, или обещаний нет и долг висит дольше limit_days."""
    if open_days is None:
        return False, None
    if open_promises:
        for p in open_promises:
            if p["due_to"] and date.fromisoformat(p["due_to"]) < today:
                return True, f"обещал вернуть до {timeutil.ru_date(p['due_to'])} — срок прошёл"
        return False, None
    if open_days > limit_days:
        return True, f"долг висит {open_days} дн. без обещания"
    return False, None


def score(events: list[dict], promises: list[dict], overdue: bool) -> dict:
    """→ schemas.Reliability. promises — все обещания человека (нужны закрытые)."""
    lent = sum(e["amount"] for e in events if e["kind"] == "lent")
    repaid = sum(e["amount"] for e in events if e["kind"] == "repaid")
    loans = sum(1 for e in events if e["kind"] == "lent")
    if loans < 2 or lent == 0:
        return {"score": None, "label": "no_data", "label_text": RELIABILITY_LABELS["no_data"], "components": {},
                "explanation": "Меньше двух займов — оценивать рано."}
    avg, _, _ = _fifo(events)
    forgiven = sum(e["amount"] for e in events if e["kind"] == "forgiven")
    share = min(1.0, repaid / max(lent - forgiven, 1))  # прощённое не ставится должнику в минус
    speed = 0.5 if avg is None else max(0.0, min(1.0, (90 - avg) / (90 - 14)))
    closed = [p for p in promises if p["status"] in ("kept", "partial", "broken")]
    weights = {"kept": 1, "partial": 0.5, "broken": 0}
    kept = 0.5 if not closed else sum(weights[p["status"]] for p in closed) / len(closed)
    in_time = 0.0 if overdue else 1.0
    value = round(100 * (0.4 * share + 0.3 * speed + 0.2 * kept + 0.1 * in_time))
    label = "reliable" if value >= 75 else "usually" if value >= 50 else "slow" if value >= 25 else "risky"
    explanation = (
        f"Вернул {round(share * 100)}% от всего, что брал; средний срок возврата "
        + (f"{round(avg, 1):g} дн." if avg is not None else "— нет данных") + "; "
        + ("обещаний с итогом нет" if not closed
           else f"обещаний сдержано {sum(1 for p in closed if p['status'] == 'kept')} из {len(closed)}")
        + ("; есть просрочка" if overdue else "") + "."
    )
    return {"score": value, "label": label, "label_text": RELIABILITY_LABELS[label],
            "components": {"repaid_share": round(share, 3), "speed": round(speed, 3), "promises": round(kept, 3),
                           "overdue": in_time},
            "explanation": explanation}
