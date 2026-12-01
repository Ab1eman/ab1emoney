"""Разбивка трат за окно месяцев по группе, категории, месту или человеку (п. 20, contract.md §6.12).

Один ответ питает экраны разбивки и группировки ленты. Считается как реальные расходы (§6.1): type='expense',
сумма = −amount_kgs, возвраты уменьшают; count и средний чек — по списаниям. Форма согласована с интерфейсом (B3).
"""
from __future__ import annotations

import sqlite3
from datetime import date

from budget import money, timeutil
from budget.services import common, operations, places

DEFAULT_MONTHS = 6
MAX_MONTHS = 36
TOP_CATEGORIES = 50
TOP_ROWS = 300            # мест и людей: лента берёт отсюда мини-графики для каждой своей группы
SCOPES = ("group", "category", "place", "person")


def resolve_window(month: str | None, month_from: str | None, month_to: str | None) -> tuple[str, list[str]]:
    """→ (месяц в фокусе, месяцы окна по порядку)."""
    for value, field in ((month, "month"), (month_from, "from"), (month_to, "to")):
        if value:
            try:
                timeutil.parse_month(value)
            except ValueError as exc:
                raise common.invalid({field: "месяц в виде 2026-12"}) from exc
    month = month or month_to or timeutil.current_month()
    last = month_to or month
    first = month_from or timeutil.add_months(last, 1 - DEFAULT_MONTHS)
    if first > last:
        raise common.invalid({"from": "начало окна позже конца"})
    window = [first]
    while window[-1] < last:
        window.append(timeutil.add_months(window[-1], 1))
        if len(window) > MAX_MONTHS:
            raise common.invalid({"from": f"не больше {MAX_MONTHS} месяцев"})
    return month, window


def _spent(row: dict) -> int:
    return -row["amount_kgs"]


def _total(rows: list[dict]) -> int:
    return sum(_spent(r) for r in rows)


def _count(rows: list[dict]) -> int:
    return sum(1 for r in rows if _spent(r) > 0)


def _avg(rows: list[dict]) -> int:
    bought = [_spent(r) for r in rows if _spent(r) > 0]
    return money.div_round(sum(bought), len(bought)) if bought else 0


def _series(rows: list[dict], window: list[str]) -> list[int]:
    by_month = dict.fromkeys(window, 0)
    for r in rows:
        if r["month"] in by_month:
            by_month[r["month"]] += _spent(r)
    return [by_month[m] for m in window]


def _point(rows: list[dict]) -> dict:
    return {"total": _total(rows), "count": _count(rows)}


def _cut(rows: list[dict], key_of, window: list[str], limit: int) -> list[tuple[str, dict, list[dict]]]:
    """Разрез по признаку: [(ключ, готовая строка, её операции)], крупные сверху; нулевые итоги не показываем."""
    parts: dict[str, list[dict]] = {}
    for r in rows:
        key = key_of(r)
        if key is not None:
            parts.setdefault(key, []).append(r)
    out = []
    for key, own in parts.items():
        total = _total(own)
        if total:
            out.append((key, {"key": key, "total": total, "count": _count(own), "avg": _avg(own),
                              "last_day": max(r["day"] for r in own), "series": _series(own, window)}, own))
    out.sort(key=lambda x: (-x[1]["total"], x[0]))
    return out[:limit]


def _main_category(rows: list[dict]) -> tuple[str | None, str | None]:
    """Самая частая категория покупок в этом месте (при равенстве — где ушло больше) — для значка."""
    seen: dict[tuple, tuple[int, int]] = {}
    for r in rows:
        pair = (r["category_code"], r["group_code"])
        times, money_ = seen.get(pair, (0, 0))
        seen[pair] = (times + (_spent(r) > 0), money_ + _spent(r))
    return max(seen, key=lambda k: (*seen[k], k[0] or ""))


def breakdown(conn: sqlite3.Connection, month: str, window: list[str], *, group: str | None = None,
              category: str | None = None, place: str | None = None, person: int | None = None) -> dict:
    given = [name for name, value in zip(SCOPES, (group, category, place, person)) if value not in (None, "")]
    if len(given) > 1:
        raise common.invalid({given[1]: "только один отбор: group, category, place или person"})

    sql, args = operations.SELECT + " WHERE o.deleted_at IS NULL AND o.type='expense'", []
    if group:
        sql += " AND g.code=?"
        args.append(group)
    if category:
        sql += " AND " + ("c.id=?" if str(category).isdigit() else "c.code=?")
        args.append(int(category) if str(category).isdigit() else category)
    if person is not None:
        sql += " AND o.person_id=?"
        args.append(person)
    found = operations.with_places(conn, common.rows(conn, sql + " ORDER BY o.ts, o.id", args))
    if place:
        found = [r for r in found if r["place_key"] == place]

    # пустые месяцы до начала учёта в окно не берём: они занизили бы среднее
    started = common.scalar(conn, "SELECT MIN(month) FROM operations WHERE deleted_at IS NULL")
    window = [m for m in window if not started or m >= started]
    if month not in window:
        window = sorted([*window, month])

    in_window = set(window)
    inside = [r for r in found if r["month"] in in_window]
    by_month = [{"month": m, **_point([r for r in inside if r["month"] == m])} for m in window]
    current_month, today = timeutil.current_month(), timeutil.today()
    complete = [x["total"] for x in by_month if x["month"] < current_month]

    own = [r for r in found if r["month"] == month]
    previous = timeutil.add_months(month, -1)
    before = [r for r in found if r["month"] == previous]
    month_total = _total(own)
    prev_total = _total(before) if before else None
    first_day, last_day = timeutil.month_bounds(month)
    running = month == current_month
    gone = today.day if running else last_day.day if month < current_month else 0
    to_date = None
    if running and before:      # идущий месяц честнее сравнивать с тем же числом дней прошлого
        cut = str(timeutil.clamp_day(previous, today.day))
        to_date = _total([r for r in before if r["day"] <= cut])

    days: dict[str, list] = {str(first_day.replace(day=d)): [] for d in range(1, last_day.day + 1)}
    for r in own:
        days[r["day"]].append(r)
    weekdays, hours = [[] for _ in range(7)], [[] for _ in range(24)]
    for r in inside:
        if _spent(r) > 0:       # «когда трачу» — по покупкам, возвраты не в счёт
            weekdays[date.fromisoformat(r["day"]).weekday()].append(r)
            hours[int(r["ts"][11:13])].append(r)

    total = _total(inside)
    categories = []
    for _, row, rows in _cut(inside, lambda r: r["category_code"], window, TOP_CATEGORIES):
        first = rows[0]
        categories.append({**row, "category_id": first["category_id"], "code": first["category_code"],
                           "name": first["category_name"], "group_code": first["group_code"],
                           "share_pct": round(100 * row["total"] / total, 1) if total > 0 else 0.0})
    place_rows = []
    for key, row, rows in _cut(inside, lambda r: r["place_key"], window, TOP_ROWS):
        spellings: dict[str, int] = {}
        for r in rows:
            if r["merchant"]:
                spellings[r["merchant"]] = spellings.get(r["merchant"], 0) + 1
        ordered = sorted(spellings, key=lambda s: (-spellings[s], s))
        # несведённое место называется самым частым написанием
        name = places.shown_name(ordered[0]) if key.startswith("r") and ordered else rows[0]["place_name"]
        code, group_code = _main_category(rows)
        place_rows.append({**row, "place_key": key, "place": name, "name": name, "category_code": code,
                           "group_code": group_code, "merchant_id": int(key[1:]) if key.startswith("m") else None,
                           "spellings": ordered[:20]})
    people = [{**row, "person_id": rows[0]["person_id"], "name": rows[0]["person_name"]}
              for _, row, rows in _cut(inside, lambda r: str(r["person_id"]) if r["person_id"] else None, window,
                                       TOP_ROWS)]

    largest = sorted((r for r in inside if _spent(r) > 0), key=lambda r: (-_spent(r), r["id"]))[:5]
    return {
        "month": month, "total": total, "count": _count(inside), "avg_check": _avg(inside),
        "returns": -sum(_spent(r) for r in inside if _spent(r) < 0),
        "largest": [operations.op_out(r) for r in largest],
        "avg_month": money.div_round(sum(complete), len(complete)) if complete else None,
        "avg_day": money.div_round(month_total, gone) if gone else 0,
        "by_month": by_month, "month_total": month_total, "prev_month_total": prev_total,
        "prev_to_date_total": to_date,
        "delta_pct": round(100 * (month_total - prev_total) / prev_total) if prev_total else None,
        "days": [{"day": d, **_point(rows)} for d, rows in days.items()],
        "by_weekday": [_point(x) for x in weekdays], "by_hour": [_point(x) for x in hours],
        "categories": categories, "places": place_rows, "people": people,
        "first_day": min((r["day"] for r in inside), default=None),
        "last_day": max((r["day"] for r in inside), default=None),
    }
