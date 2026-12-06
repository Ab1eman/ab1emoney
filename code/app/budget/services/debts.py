"""Долги (debt_events — источник правды), обещания, досье, напоминание (contract.md §4.5, §6.3, §6.6, §6.7).

Напоминание — только текст для владельца: приложение никому ничего не отправляет.
"""
from __future__ import annotations

import sqlite3
from datetime import date, timedelta

from budget import money, timeutil
from budget.errors import ApiError, ErrorCode
from budget.services import common, people, rates, reliability, reminders, settings

DUST = 100            # тыйыны: сальдо по модулю меньше 1 сома = 0 (§6.3)
BROKEN_AFTER_DAYS = 7
SIGN = {"lent": 1, "repaid": -1, "forgiven": -1, "borrowed": -1, "repaid_by_me": 1}  # вклад в «мне должен − я должен»


# ------------------------------------------------------------------ события
def events_of(conn: sqlite3.Connection, person_id: int) -> list[dict]:
    return common.rows(conn, "SELECT * FROM debt_events WHERE person_id=? AND deleted_at IS NULL ORDER BY date, id",
                       (person_id,))


def owed(conn: sqlite3.Connection, person_id: int) -> tuple[int, int]:
    bal = common.row(conn, "SELECT owed_to_me, i_owe FROM v_person_debt WHERE person_id=?", (person_id,))
    return (people.dust_free(bal["owed_to_me"]), people.dust_free(bal["i_owe"])) if bal else (0, 0)


def _op_ids(conn: sqlite3.Connection, event_ids: list[int]) -> dict[int, list[int]]:
    out: dict[int, list[int]] = {}
    if event_ids:
        marks = ",".join("?" * len(event_ids))
        for r in conn.execute(f"SELECT id, debt_event_id FROM operations WHERE deleted_at IS NULL "  # noqa: S608
                              f"AND debt_event_id IN ({marks}) ORDER BY id", event_ids):
            out.setdefault(r["debt_event_id"], []).append(r["id"])
    return out


def _event_dict(e: dict, name: str, op_ids: list[int], balance_after: int) -> dict:
    return {"id": e["id"], "client_id": e["client_id"], "person_id": e["person_id"], "person_name": name,
            "kind": e["kind"], "date": e["date"], "amount": e["amount"], "includes_fee": bool(e["includes_fee"]),
            "operation_ids": op_ids, "comment": e["comment"], "source": e["source"],
            "balance_after": balance_after, "version": e["version"]}


def events_with_balance(conn: sqlite3.Connection, person_id: int) -> list[dict]:
    """История человека с остатком после каждой записи, новые сверху."""
    name = people.get(conn, person_id)["display_name"]
    events = events_of(conn, person_id)
    ops = _op_ids(conn, [e["id"] for e in events])
    running, out = 0, []
    for e in events:
        running += SIGN[e["kind"]] * e["amount"]
        out.append(_event_dict(e, name, ops.get(e["id"], []), running))
    return out[::-1]


def event_out(conn: sqlite3.Connection, event_id: int) -> dict:
    e = common.get_or_404(conn, "debt_events", event_id, "debt_event")
    if e["deleted_at"]:
        # удалённое событие в истории не числится: остаток «после» — на сейчас
        name = people.get(conn, e["person_id"])["display_name"]
        o, i = owed(conn, e["person_id"])
        return _event_dict(e, name, [], o - i)
    return next(x for x in events_with_balance(conn, e["person_id"]) if x["id"] == event_id)


def find_unlinked(conn: sqlite3.Connection, person_id: int, kind: str, amount: int, on: str, days: int = 7) -> int | None:
    """Запись журнала без денег на счёте с той же суммой в пределах ±days — чтобы не задвоить долг."""
    d = date.fromisoformat(on)
    r = conn.execute(
        "SELECT e.id FROM debt_events e WHERE e.person_id=? AND e.kind=? AND e.amount=? AND e.deleted_at IS NULL "
        "AND e.date BETWEEN ? AND ? AND NOT EXISTS (SELECT 1 FROM operations o WHERE o.debt_event_id=e.id "
        "AND o.deleted_at IS NULL) ORDER BY ABS(julianday(e.date) - julianday(?)), e.id LIMIT 1",
        (person_id, kind, amount, str(d - timedelta(days=days)), str(d + timedelta(days=days)), on)).fetchone()
    return r[0] if r else None


def add_event(conn: sqlite3.Connection, *, client_id: str, person_id: int, kind: str, on: str, amount: int,
              includes_fee: bool, comment: str | None, source: str, actor: str) -> tuple[int, dict | None]:
    """Низкий уровень: записать событие и разобраться с обещаниями. → (id, закрытое обещание)."""
    owed_before = owed(conn, person_id)[0]
    now = timeutil.now_ts()
    ident = common.insert(conn, "debt_events", {
        "client_id": client_id, "person_id": person_id, "kind": kind, "date": on, "amount": amount,
        "includes_fee": int(includes_fee), "comment": comment, "source": source, "created_at": now, "updated_at": now})
    common.audit(conn, actor, "debt_events", ident, "create", {"amount": [None, amount], "kind": [None, kind]})
    closed = None
    if kind == "repaid":
        closed = apply_repayment(conn, person_id, ident, amount, on, owed_before, actor)
    return ident, closed


def delete_event_row(conn: sqlite3.Connection, event_id: int, actor: str) -> None:
    now = timeutil.now_ts()
    common.update(conn, "debt_events", event_id, {"deleted_at": now}, bump_version=True, touch=True)
    conn.execute("UPDATE operations SET debt_event_id=NULL, updated_at=?, version=version+1 WHERE debt_event_id=?",
                 (now, event_id))
    common.audit(conn, actor, "debt_events", event_id, "delete")
    reopen_promises(conn, event_id, actor)


def create_event(conn: sqlite3.Connection, data: dict, actor: str, config=None) -> tuple[dict, bool]:
    """POST /debts/events → (DebtEventCreated, replay)."""
    from budget.services import operations

    existing = common.row(conn, "SELECT * FROM debt_events WHERE client_id=?", (data["client_id"],))
    if existing and existing["deleted_at"]:
        # T5-1: удалённая запись не отдаётся повтором — тот же ключ заводит новую (и её операцию)
        operations.free_deleted_client_id(conn, data["client_id"], "debt_events")
        operations.free_deleted_client_id(conn, data["client_id"])
        existing = None
    if existing:
        if (existing["person_id"], existing["kind"]) != (data["person_id"], str(data["kind"])):
            raise ApiError(ErrorCode.IDEMPOTENCY_CONFLICT, "Этот client_id уже использован для другой записи.",
                           {"client_id": data["client_id"]})
        ev = event_out(conn, existing["id"])
        op = operations.get_out(conn, ev["operation_ids"][0]) if ev["operation_ids"] else None
        return {"debt_event": ev, "operation": op, "extra": [], "promise_closed": None}, True

    person = common.require_ref(conn, "people", data["person_id"], "person_id")
    kind = str(data["kind"])
    if person["is_archived"] and kind in ("lent", "borrowed"):      # T1-16
        raise common.invalid({"person_id": "человек в архиве — верни его из архива, чтобы записать займ"})
    entered = data["amount"]
    if entered <= 0:
        raise common.invalid({"amount": "сумма долга больше нуля"})
    spec = data.get("operation")
    if spec and data.get("operation_ids"):
        raise common.invalid({"operation": "или новая операция, или привязка к существующим"})
    ts = None
    if spec and spec.get("ts"):
        ts = timeutil.normalize_ts(spec["ts"])
    on = data.get("date") or (ts[:10] if ts else str(timeutil.today()))
    _check_date(on, "date")
    # долг всегда в сомах: доллары пересчитываются по своему курсу или по курсу дня записи
    currency = str(data.get("currency") or "KGS")
    own_rate = data.get("rate_e4")
    if own_rate is not None and currency == "KGS" and not spec:
        raise common.invalid({"rate_e4": "курс нужен только для долларов"})
    amount = entered if currency == "KGS" else money.to_kgs(entered, own_rate or rates.rate_e4(conn, currency, on))
    if kind == "forgiven":
        if data.get("operation_ids"):
            raise common.invalid({"operation_ids": "прощение долга — без движения денег"})
        left = owed(conn, person["id"])[0]
        if amount > max(left, 0) + DUST:
            raise common.invalid({"amount": f"простить можно не больше долга ({money.format_som(max(left, 0))} сом)"})
    link = []
    for op_id in data.get("operation_ids") or []:
        link.append(_check_linkable(conn, op_id, None, "operation_ids"))
    source = "bot" if actor == "bot" else "manual"
    includes_fee = bool(data.get("includes_fee"))
    op_main, extra = None, []
    plan = None
    if spec:
        plan = operations.plan_debt_operation(conn, person, kind, amount, includes_fee, spec, entered=entered,
                                              currency=currency, rate_e4=own_rate, day=on)
        amount, includes_fee = plan["debt_amount"], plan["includes_fee"]
    event_id, closed = add_event(conn, client_id=data["client_id"], person_id=person["id"], kind=kind, on=on,
                                 amount=amount, includes_fee=includes_fee, comment=data.get("comment"),
                                 source=source, actor=actor)
    if plan:
        if not ts:
            ts = timeutil.now_ts() if on == str(timeutil.today()) else f"{on}T12:00:00+06:00"
        op_main, extra = operations.insert_debt_operation(conn, plan, client_id=data["client_id"], ts=ts,
                                                          person=person, comment=data.get("comment"),
                                                          event_id=event_id, source=source, actor=actor)
    for op in link:
        conn.execute("UPDATE operations SET debt_event_id=?, updated_at=?, version=version+1 WHERE id=?",
                     (event_id, timeutil.now_ts(), op["id"]))
    return {"debt_event": event_out(conn, event_id),
            "operation": operations.get_out(conn, op_main) if op_main else None,
            "extra": [operations.get_out(conn, i) for i in extra], "promise_closed": closed}, False


def _check_date(value: str, field: str) -> None:
    try:
        date.fromisoformat(value)
    except ValueError as exc:
        raise common.invalid({field: "нет такой даты"}) from exc


def _check_linkable(conn: sqlite3.Connection, op_id: int, event_id: int | None, field: str) -> dict:
    op = common.row(conn, "SELECT * FROM operations WHERE id=? AND deleted_at IS NULL", (op_id,))
    if not op:
        raise common.invalid({field: f"нет операции {op_id}"})
    if op["debt_event_id"] not in (None, event_id):
        raise common.invalid({field: f"операция {op_id} уже привязана к другой записи долга"})
    return op


OP_TYPE_OF = {"lent": "loan_out", "repaid": "loan_back", "borrowed": "my_debt", "repaid_by_me": "my_debt"}


def patch_event(conn: sqlite3.Connection, event_id: int, changes: dict, actor: str) -> dict:
    e = common.get_or_404(conn, "debt_events", event_id, "debt_event")
    if e["deleted_at"]:
        raise common.not_found("debt_event", event_id)
    sync = changes.pop("sync_operation", True)
    version = changes.pop("version")
    if common.check_version(e, version, lambda: event_out(conn, event_id), changes):
        return event_out(conn, event_id)
    op_ids = changes.pop("operation_ids", None)
    changes = {k: v for k, v in changes.items() if v is not None or k == "comment"}
    if "amount" in changes and changes["amount"] <= 0:
        raise common.invalid({"amount": "сумма долга больше нуля"})
    if "date" in changes:
        _check_date(changes["date"], "date")
    if "includes_fee" in changes:
        changes["includes_fee"] = int(changes["includes_fee"])
    if op_ids is not None:
        for op_id in op_ids:
            _check_linkable(conn, op_id, event_id, "operation_ids")
        now = timeutil.now_ts()
        conn.execute("UPDATE operations SET debt_event_id=NULL, updated_at=?, version=version+1 WHERE debt_event_id=?",
                     (now, event_id))
        for op_id in op_ids:
            conn.execute("UPDATE operations SET debt_event_id=?, updated_at=?, version=version+1 WHERE id=?",
                         (event_id, now, op_id))
    common.update(conn, "debt_events", event_id, changes, bump_version=True, touch=True)
    common.audit(conn, actor, "debt_events", event_id, "update", common.diff_of(e, changes))
    if sync and op_ids is None and ("amount" in changes or "date" in changes):
        _sync_operation(conn, e, changes, actor)
    return event_out(conn, event_id)


def _sync_operation(conn: sqlite3.Connection, e: dict, changes: dict, actor: str) -> None:
    """T1-12 (решение 5): правка суммы или даты записи долга меняет и её операцию — если она одна и того же
    вида. Долг в сомах: на долларовом счёте сумма пересчитается, введённые сомы останутся точными."""
    from budget.services import operations

    ops = common.rows(conn, "SELECT * FROM operations WHERE debt_event_id=? AND deleted_at IS NULL", (e["id"],))
    if len(ops) != 1 or ops[0]["type"] != OP_TYPE_OF[e["kind"]] or ops[0]["person_id"] != e["person_id"]:
        return
    op = ops[0]
    body: dict = {"version": op["version"]}
    if changes.get("amount") not in (None, e["amount"]) and changes["amount"] != abs(op["amount_kgs"]):
        sign = -1 if e["kind"] in ("lent", "repaid_by_me") else 1
        body.update(amount=sign * changes["amount"], currency="KGS")
    if changes.get("date") not in (None, op["day"]):
        body["ts"] = changes["date"] + op["ts"][10:]
    if len(body) > 1:
        operations.patch(conn, op["id"], body, actor)


def delete_event(conn: sqlite3.Connection, event_id: int, actor: str, keep_operations: bool = False) -> None:
    """T1-4: запись долга уходит вместе со своими деньгами — операции, привязанные к ней, удаляются
    (keep_operations — оставить их, только отвязав)."""
    from budget.services import operations

    e = common.get_or_404(conn, "debt_events", event_id, "debt_event")
    if e["deleted_at"]:
        raise common.not_found("debt_event", event_id)
    linked = [r["id"] for r in common.rows(conn, "SELECT id FROM operations WHERE debt_event_id=? "
                                                 "AND deleted_at IS NULL ORDER BY id", (event_id,))]
    delete_event_row(conn, event_id, actor)
    if not keep_operations:
        for op_id in linked:
            operations.delete(conn, op_id, actor)


# ------------------------------------------------------------------ обещания
def promise_rows(conn: sqlite3.Connection, person_id: int | None = None, status: str | None = None) -> list[dict]:
    sql, args = "SELECT * FROM promises WHERE 1=1", []
    if person_id is not None:
        sql += " AND person_id=?"
        args.append(person_id)
    if status:
        sql += " AND status=?"
        args.append(status)
    return common.rows(conn, sql + " ORDER BY id", args)


def promise_out(conn: sqlite3.Connection, p: dict, owed_now: int | None = None, name: str | None = None) -> dict:
    if owed_now is None:
        owed_now = owed(conn, p["person_id"])[0]
    if name is None:
        name = people.get(conn, p["person_id"])["display_name"]
    is_overdue = bool(p["status"] == "open" and p["due_to"] and date.fromisoformat(p["due_to"]) < timeutil.today())
    return {"id": p["id"], "person_id": p["person_id"], "person_name": name, "amount": p["amount"],
            "expected_amount": p["amount"] if p["amount"] is not None else max(owed_now, 0),
            "due_from": p["due_from"], "due_to": p["due_to"], "trigger": p["trigger"],
            "expected_income_id": p["expected_income_id"], "text": p["text"],
            "include_in_forecast": bool(p["include_in_forecast"]), "status": p["status"], "overdue": is_overdue,
            "created_at": p["created_at"], "closed_at": p["closed_at"], "version": p["version"]}


def list_promises(conn: sqlite3.Connection, status: str | None = None, person_id: int | None = None) -> list[dict]:
    return [promise_out(conn, p) for p in promise_rows(conn, person_id, status)]


def _check_promise(conn: sqlite3.Connection, data: dict) -> None:
    for key in ("due_from", "due_to"):
        if data.get(key):
            _check_date(data[key], key)
    if data.get("due_from") and data.get("due_to") and data["due_from"] > data["due_to"]:
        raise common.invalid({"due_to": "конец окна раньше начала"})
    if data.get("amount") is not None and data["amount"] <= 0:
        raise common.invalid({"amount": "больше нуля или пусто (весь долг)"})
    common.require_ref(conn, "expected_incomes", data.get("expected_income_id"), "expected_income_id")


def create_promise(conn: sqlite3.Connection, data: dict, actor: str) -> tuple[dict, bool]:
    existing = common.row(conn, "SELECT * FROM promises WHERE client_id=?", (data["client_id"],))
    if existing:
        return promise_out(conn, existing), True
    common.require_ref(conn, "people", data["person_id"], "person_id")
    _check_promise(conn, data)
    row = dict(data, trigger=str(data["trigger"]), include_in_forecast=int(data["include_in_forecast"]),
               status="open", created_at=timeutil.now_ts())
    if row["trigger"] == "with_income" and row["expected_income_id"] and not (row["due_from"] or row["due_to"]):
        inc = common.get_or_404(conn, "expected_incomes", row["expected_income_id"], "expected_income")
        row["due_from"], row["due_to"] = inc["window_from"], inc["window_to"]
    ident = common.insert(conn, "promises", row)
    common.audit(conn, actor, "promises", ident, "create")
    return promise_out(conn, common.get_or_404(conn, "promises", ident, "promise")), False


def patch_promise(conn: sqlite3.Connection, ident: int, changes: dict, actor: str) -> dict:
    p = common.get_or_404(conn, "promises", ident, "promise")
    version = changes.pop("version")
    if common.check_version(p, version, lambda: promise_out(conn, p), changes, ("include_in_forecast",)):
        return promise_out(conn, p)
    changes = {k: v for k, v in changes.items()
               if v is not None or k in ("amount", "due_from", "due_to", "expected_income_id", "text")}
    _check_promise(conn, {**p, **changes})
    for key in ("trigger", "status"):
        if key in changes:
            changes[key] = str(changes[key])
    if "include_in_forecast" in changes:
        changes["include_in_forecast"] = int(changes["include_in_forecast"])
    if "status" in changes and changes["status"] != p["status"]:
        changes["closed_at"] = None if changes["status"] == "open" else timeutil.now_ts()
    common.update(conn, "promises", ident, changes, bump_version=True)
    common.audit(conn, actor, "promises", ident, "update", common.diff_of(p, changes))
    return promise_out(conn, common.get_or_404(conn, "promises", ident, "promise"))


def apply_repayment(conn: sqlite3.Connection, person_id: int, event_id: int, amount: int, on: str,
                    owed_before: int, actor: str) -> dict | None:
    """§6.7: возврат закрывает открытое обещание — целиком (kept) или частично (partial + остаток новым)."""
    open_rows = sorted(promise_rows(conn, person_id, "open"), key=lambda p: (p["due_from"] or "9999", p["id"]))
    if not open_rows or owed_before < DUST:
        return None
    first = open_rows[0]
    expected = first["amount"] if first["amount"] is not None else owed_before
    whole_debt_closed = amount >= owed_before - DUST
    now = timeutil.now_ts()
    closed_out = None
    for p in (open_rows if whole_debt_closed else [first]):
        full = whole_debt_closed or amount >= expected - DUST
        changes = {"status": "kept" if full else "partial", "closed_at": now}
        if full and p["due_to"] and on > p["due_to"]:
            changes["text"] = f"{p['text'] or 'обещание'} (вернул с опозданием)"
        common.update(conn, "promises", p["id"], changes, bump_version=True)
        new_id = None
        if not full:
            new_id = common.insert(conn, "promises", {
                "client_id": f"auto:{p['id']}:{event_id}", "person_id": person_id,
                "amount": None if p["amount"] is None else expected - amount,
                "due_from": p["due_from"], "due_to": p["due_to"], "trigger": p["trigger"],
                "expected_income_id": p["expected_income_id"], "text": p["text"],
                "include_in_forecast": p["include_in_forecast"], "status": "open", "created_at": now})
        common.audit(conn, actor, "promises", p["id"], "update",
                     {"closed_by_event": event_id, "new_promise": new_id, "old_text": p["text"]})
        if p["id"] == first["id"]:
            row = common.get_or_404(conn, "promises", p["id"], "promise")
            closed_out = promise_out(conn, row)
    return closed_out


def reopen_promises(conn: sqlite3.Connection, event_id: int, actor: str) -> None:
    """Запись о возврате удалили («Отменить») — обещания, которые она закрыла, снова открыты."""
    found = common.rows(conn, "SELECT entity_id, json_extract(diff,'$.new_promise') AS new_id, "
                              "json_extract(diff,'$.old_text') AS old_text FROM audit_log "
                              "WHERE entity='promises' AND json_extract(diff,'$.closed_by_event')=?", (event_id,))
    for item in found:
        cur = common.row(conn, "SELECT * FROM promises WHERE id=?", (item["entity_id"],))
        if not cur or cur["status"] not in ("kept", "partial"):
            continue
        if item["new_id"]:
            conn.execute("UPDATE promises SET status='cancelled', closed_at=?, version=version+1 "
                         "WHERE id=? AND status='open'", (timeutil.now_ts(), item["new_id"]))
        common.update(conn, "promises", cur["id"], {"status": "open", "closed_at": None, "text": item["old_text"]},
                      bump_version=True)
        common.audit(conn, actor, "promises", cur["id"], "restore", {"reopened_after_event": event_id})


def mark_broken(conn: sqlite3.Connection) -> int:
    """Окно прошло больше недели назад, а возврата нет — обещание не сдержано (§6.7)."""
    border = str(timeutil.today() - timedelta(days=BROKEN_AFTER_DAYS))
    stale = common.rows(conn, "SELECT id FROM promises WHERE status='open' AND due_to IS NOT NULL AND due_to<?", (border,))
    for p in stale:
        common.update(conn, "promises", p["id"], {"status": "broken", "closed_at": timeutil.now_ts()}, bump_version=True)
        common.audit(conn, "system", "promises", p["id"], "update", {"status": ["open", "broken"]})
    return len(stale)


# ------------------------------------------------------------------ статистика, досье, список
def _stats(events: list[dict], promises: list[dict], owed_now: int, overdue_days: int) -> dict:
    today = timeutil.today()
    avg, longest, open_since = reliability.fifo(events)
    if owed_now < DUST:
        open_since = None
    open_days = (today - open_since).days if open_since else None
    is_overdue, reason = reliability.overdue_state(
        open_days, [p for p in promises if p["status"] == "open"], today, overdue_days)

    def total(kind: str) -> int:
        return sum(e["amount"] for e in events if e["kind"] == kind)

    lent_dates = [e["date"] for e in events if e["kind"] == "lent"]
    repaid_dates = [e["date"] for e in events if e["kind"] == "repaid"]
    return {"lent_total": total("lent"), "repaid_total": total("repaid"), "borrowed_total": total("borrowed"),
            "repaid_by_me_total": total("repaid_by_me"), "forgiven_total": total("forgiven"),
            "loans_count": len(lent_dates),
            "repayments_count": len(repaid_dates), "first_date": events[0]["date"] if events else None,
            "last_lent": max(lent_dates, default=None), "last_repaid": max(repaid_dates, default=None),
            "avg_repay_days": avg, "max_repay_days": longest, "open_amount": owed_now,
            "open_since": open_since.isoformat() if open_since else None, "open_days": open_days,
            "overdue": is_overdue, "overdue_reason": reason}


def person_summary(conn: sqlite3.Connection, person_id: int) -> tuple[dict, dict, list[dict]]:
    """→ (DebtStats, Reliability, обещания)."""
    events = events_of(conn, person_id)
    promises = promise_rows(conn, person_id)
    owed_now = owed(conn, person_id)[0]
    stats = _stats(events, promises, owed_now, settings.get(conn, "overdue_days"))
    return stats, reliability.score(events, promises, stats["overdue"]), promises


def dossier(conn: sqlite3.Connection, person_id: int) -> dict:
    from budget.services import operations

    p = people.get(conn, person_id)
    stats, rel, promises = person_summary(conn, person_id)
    return {"person": people.person_out(conn, p), "stats": stats, "reliability": rel,
            "promises": [promise_out(conn, x, stats["open_amount"], p["display_name"]) for x in promises],
            "events": events_with_balance(conn, person_id),
            "other_operations": operations.other_for_person(conn, person_id),
            "spending": spending(conn, person_id)}


def spending(conn: sqlite3.Connection, person_id: int) -> dict | None:
    """Расходы, привязанные к человеку, по категориям (возвраты вычтены)."""
    cats = common.rows(conn, "SELECT category_id, category_code AS code, category_name AS name, "
                             "-SUM(amount_kgs) AS total, COUNT(*) AS count FROM v_ops WHERE person_id=? "
                             "AND type='expense' AND category_id IS NOT NULL GROUP BY category_id "
                             "ORDER BY total DESC, category_id", (person_id,))
    if not cats:
        return None
    return {"total": sum(c["total"] for c in cats), "count": sum(c["count"] for c in cats), "categories": cats}


def debts_out(conn: sqlite3.Connection) -> dict:
    result, owed_total, i_owe_total, overpaid = [], 0, 0, 0
    bal = people.balances(conn)
    for p in common.rows(conn, "SELECT * FROM people ORDER BY id"):
        o, i = bal.get(p["id"], (0, 0))
        if abs(o) < DUST and abs(i) < DUST:
            continue
        if o >= DUST:
            owed_total += o
        elif o <= -DUST:
            overpaid += -o
        if i >= DUST:
            i_owe_total += i
        stats, rel, promises = person_summary(conn, p["id"])
        first = next((x for x in promises if x["status"] == "open"), None)
        result.append({"person_id": p["id"], "display_name": p["display_name"], "full_name": p["full_name"],
                       "photo_url": people.photo_url(p), "owed_to_me": o, "i_owe": i,
                       "last_lent": stats["last_lent"], "last_repaid": stats["last_repaid"],
                       "open_days": stats["open_days"],
                       "promise": promise_out(conn, first, o, p["display_name"]) if first else None,
                       "reliability": rel["label"]})
    result.sort(key=lambda r: (-r["owed_to_me"], r["display_name"]))
    return {"owed_to_me_total": owed_total, "i_owe_total": i_owe_total, "overpaid_total": overpaid, "people": result}


def reminder(conn: sqlite3.Connection, person_id: int, tone: str = "neutral") -> dict:
    """Деловой текст для должника. tone: notice | due | repeat (старые soft | neutral | firm — то же)."""
    p = people.get(conn, person_id)
    amount = owed(conn, person_id)[0]
    if amount < DUST:
        raise ApiError(ErrorCode.VALIDATION_ERROR, "Долга нет — напоминать не о чем.",
                       {"fields": {"person_id": "долга нет"}})
    template = reminders.TEMPLATE_BY_TONE[tone]
    events = events_of(conn, person_id)
    since = reliability.fifo(events)[2]          # дата старейшего непогашенного займа
    if not since:
        lent = [e["date"] for e in events if e["kind"] == "lent"]
        since = date.fromisoformat(max(lent)) if lent else None
    promises = sorted(promise_rows(conn, person_id, "open"), key=lambda x: (x["due_from"] or "9999", x["id"]))
    dated = next((x for x in promises if x["due_from"] or x["due_to"]), None)

    def day(key: str) -> date | None:
        return date.fromisoformat(dated[key]) if dated and dated[key] else None

    text = reminders.render(template, full_name=p["full_name"] or p["display_name"],
                            amount_text=money.format_som(amount), since=since, due_from=day("due_from"),
                            due_to=day("due_to"), today=timeutil.today())
    return {"person_id": person_id, "tone": tone, "template": template, "title": reminders.TITLES[template],
            "amount": amount, "text": text}
