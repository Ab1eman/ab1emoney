"""Импорт выписок: ядро вызывает чистый модуль B2 (budget.importer, §8.1) и пишет результат (§8).

Предпросмотр лежит в imports + statement_lines и операций не создаёт. Ключи строк предпросмотра
хранятся с хвостом «|p<id импорта>»: настоящий line_key строка получает только при «Записать»,
поэтому черновики и отменённые загрузки не мешают загрузить выписку снова.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import sqlite3
from dataclasses import asdict
from datetime import date, timedelta
from pathlib import Path

from budget import timeutil
from budget.errors import ApiError, ErrorCode
from budget.services import categories, common, debts, operations, people, plan, rules, settings

log = logging.getLogger("budget.imports")
MAX_FILE_BYTES = 20 * 1024 * 1024
DEBT_SIGN = {"loan_out": -1, "loan_back": 1}


def _engine():
    """Модуль B2. Нет его или он ещё заглушка → понятное «импорт не подключён»."""
    try:
        from budget.importer import base
    except ImportError as exc:
        raise _not_connected() from exc
    return base


def _not_connected() -> ApiError:
    return ApiError(ErrorCode.NOT_IMPLEMENTED, "Импорт выписок не подключён.")


def _call(fn, *args):
    try:
        return fn(*args)
    except NotImplementedError as exc:
        raise _not_connected() from exc


def _clean_key(key: str) -> str:
    return re.sub(r"\|(p|rb)\d+$", "", key)


def _shift(day: str, days: int) -> str:
    return str(date.fromisoformat(day) + timedelta(days=days))


# ------------------------------------------------------------------ контекст для B2
def build_context(conn: sqlite3.Connection, account_id: int, period_from: str, period_to: str,
                  parser: str | None = None):
    """parser — формат разбираемой выписки: у счёта, выбранного вручную, по названию он может не читаться."""
    base = _engine()
    from budget.importer.accounts import statement_format
    accounts = [base.AccountRef(a["id"], a["code"], a["kind"], a["currency"], a["transfer_fee_bp"],
                                parser if parser and a["id"] == account_id else statement_format(a))
                for a in common.rows(conn, "SELECT * FROM accounts ORDER BY id")]
    balances = people.balances(conn)
    aliases: dict[int, list[str]] = {}
    for r in conn.execute("SELECT person_id, alias_norm FROM person_aliases ORDER BY id"):
        aliases.setdefault(r["person_id"], []).append(r["alias_norm"])
    persons = [base.PersonRef(p["id"], p["display_name"], p["full_name"], tuple(aliases.get(p["id"], [])),
                              max(balances.get(p["id"], (0, 0))[0], 0))
               for p in common.rows(conn, "SELECT * FROM people ORDER BY id")]
    rule_refs = [rules.to_ref(r) for r in common.rows(conn, "SELECT * FROM rules WHERE active=1 "
                                                            "ORDER BY priority, id")]
    ops = [base.OpRef(o["id"], o["ts"], o["account_id"], o["amount"], o["type"], o["category_id"], o["person_id"],
                      o["merchant"], o["source"], o["statement_line_id"])
           for o in common.rows(conn, "SELECT * FROM operations WHERE deleted_at IS NULL AND is_fee=0 "
                                      "AND day BETWEEN ? AND ? ORDER BY ts, id",
                                (_shift(period_from, -3), _shift(period_to, 3)))]
    keys = {r[0] for r in conn.execute(
        "SELECT s.line_key FROM statement_lines s JOIN imports i ON i.id=s.import_id "
        "WHERE i.status='committed' AND s.decision<>'duplicate'")}
    events = [base.DebtEventRef(e["id"], e["person_id"], e["kind"], e["date"], e["amount"], bool(e["linked"]))
              for e in common.rows(
                  conn, "SELECT e.*, EXISTS(SELECT 1 FROM operations o WHERE o.debt_event_id=e.id "
                        "AND o.deleted_at IS NULL) AS linked FROM debt_events e WHERE e.deleted_at IS NULL "
                        "AND e.kind<>'forgiven' AND e.date BETWEEN ? AND ? ORDER BY e.date, e.id",
                  (_shift(period_from, -60), _shift(period_to, 7)))]
    incomes = []
    for e in common.rows(conn, "SELECT * FROM expected_incomes WHERE status='expected' ORDER BY id"):
        incomes.append(base.ExpectedIncomeRef(e["id"], e["title"], plan.income_category(conn, e),
                                              plan.income_out(conn, e)["amount_kgs"], e["window_from"],
                                              e["window_to"]))
    return base.ImportContext(
        account=next(a for a in accounts if a.id == account_id), accounts=accounts, people=persons,
        anonymous_counterparties=settings.get(conn, "anonymous_counterparties"), rules=rule_refs, existing_ops=ops,
        existing_line_keys=keys, debt_events=events, expected_incomes=incomes,
        category_ids=categories.code_map(conn),
        category_names={r["id"]: r["name"] for r in conn.execute("SELECT id, name FROM categories")},
        income_category_ids=frozenset(r[0] for r in conn.execute(
            "SELECT c.id FROM categories c JOIN category_groups g ON g.id=c.group_id WHERE g.kind='income'")))


# ------------------------------------------------------------------ загрузка файла (предпросмотр)
def create(db, data_dir: Path, file_name: str, data: bytes, account_code: str | None, actor: str) -> dict:
    base = _engine()
    if len(data) > MAX_FILE_BYTES:
        raise ApiError(ErrorCode.FILE_TOO_LARGE, "Выписка больше 20 МБ.", {"max_bytes": MAX_FILE_BYTES})
    safe_name = re.sub(r"[^\w .()-]+", "_", Path(file_name or "statement").name)[-120:] or "statement"
    from budget.importer.accounts import AccountNotFound, resolve
    try:
        info = _call(base.detect, safe_name, data)
        with db.read() as conn:                 # чей это счёт — по счетам пользователя или по его выбору
            info = resolve(info, common.rows(conn, "SELECT * FROM accounts"), account_code)
        rows = _call(base.parse, data, info)
    except AccountNotFound as exc:
        raise common.invalid({"account_code": str(exc)},
                             "Выписка не от того счёта." if account_code else "Выбери счёт этой выписки.") from exc
    except base.UnsupportedFile as exc:
        message = str(exc) or "Не узнал файл: нужна выписка поддерживаемого формата."
        raise ApiError(ErrorCode.UNSUPPORTED_FILE, message) from exc
    if not rows:
        raise ApiError(ErrorCode.UNSUPPORTED_FILE, "В выписке нет операций.")
    digest = hashlib.sha256(data).hexdigest()
    days = sorted(r.ts[:10] for r in rows)

    with db.write() as conn:
        account = common.row(conn, "SELECT * FROM accounts WHERE code=?", (info.account_code,))
        old = common.row(conn, "SELECT * FROM imports WHERE file_sha256=? AND account_id=?", (digest, account["id"]))
        if old:
            if old["status"] == "committed":
                raise ApiError(ErrorCode.DUPLICATE_FILE,
                               f"Эта выписка уже загружена {date.fromisoformat(old['created_at'][:10]):%d.%m.%Y}.",
                               {"import_id": old["id"]})
            # черновик, отменённый или откатанный импорт: освобождаем пару (файл, счёт)
            conn.execute("UPDATE imports SET file_sha256=?, status=CASE status WHEN 'parsed' THEN 'discarded' "
                         "ELSE status END WHERE id=?", (f"{digest}:old{old['id']}", old["id"]))
        context = build_context(conn, account["id"], days[0], days[-1], info.parser)
        planned = _call(base.plan_import, rows, context)
        import_id = common.insert(conn, "imports", {
            "file_name": safe_name, "file_sha256": digest, "parser": info.parser, "account_id": account["id"],
            "period_from": days[0], "period_to": days[-1], "status": "parsed", "created_at": timeutil.now_ts()})
        stored = f"imports/{timeutil.today()}_{import_id}_{safe_name}"
        conn.execute("UPDATE imports SET stored_path=? WHERE id=?", (stored, import_id))
        for line in planned.lines:
            row = line.row
            extra = {"raw": row.raw, "line_key": row.line_key, "proposal": asdict(line.proposal),
                     "original": asdict(line.proposal), "merge_with": line.merge_with}
            question = None
            if line.question and line.decision != "duplicate":
                question = json.dumps(asdict(line.question), ensure_ascii=False)
            common.insert(conn, "statement_lines", {
                "import_id": import_id, "account_id": account["id"], "line_key": f"{row.line_key}|p{import_id}",
                "ts": row.ts, "amount": row.amount, "fee": row.fee, "counterparty": row.counterparty,
                "description": row.description, "raw": json.dumps(extra, ensure_ascii=False, default=str),
                "decision": line.decision, "question": question})
        _recount(conn, import_id)
        common.audit(conn, actor, "imports", import_id, "create", {"rows": [None, len(planned.lines)]})
        target = data_dir / stored
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        return import_out(conn, import_id)


def _recount(conn: sqlite3.Connection, import_id: int) -> None:
    r = conn.execute(
        "SELECT COUNT(*), COALESCE(SUM(decision='new'),0), COALESCE(SUM(decision='merge'),0), "
        "COALESCE(SUM(decision='duplicate'),0), "
        "COALESCE(SUM(question IS NOT NULL AND answered_at IS NULL),0) FROM statement_lines WHERE import_id=?",
        (import_id,)).fetchone()
    conn.execute("UPDATE imports SET rows_total=?, rows_new=?, rows_merged=?, rows_duplicate=?, questions_open=? "
                 "WHERE id=?", (*r, import_id))


# ------------------------------------------------------------------ ответы API
def _lines(conn: sqlite3.Connection, import_id: int) -> list[dict]:
    return common.rows(conn, "SELECT * FROM statement_lines WHERE import_id=? ORDER BY ts, id", (import_id,))


def _line_out(conn: sqlite3.Connection, line: dict) -> dict:
    extra = json.loads(line["raw"] or "{}")
    proposal = extra.get("proposal", {})
    merge = extra.get("merge_with")
    merge_out = None
    if line["decision"] == "merge" and merge:
        found = common.row(conn, operations.SELECT + " WHERE o.id=?", (merge,))
        merge_out = operations.op_out(operations.with_places(conn, [found])[0]) if found else None
    question = None
    if line["question"] and not line["answered_at"]:
        q = json.loads(line["question"])
        question = {"line_id": line["id"], "kind": q["kind"], "text": q["text"], "options": q["options"]}
    return {"line_id": line["id"], "ts": line["ts"], "amount": line["amount"], "fee": line["fee"],
            "counterparty": line["counterparty"], "description": line["description"], "decision": line["decision"],
            "proposed": {k: proposal.get(k) for k in ("type", "category_id", "person_id", "comment", "rule_id")},
            "merge_with": merge_out, "question": question, "operation_id": line["operation_id"]}


def _get(conn: sqlite3.Connection, import_id: int) -> dict:
    return common.get_or_404(conn, "imports", import_id, "import")


def import_out(conn: sqlite3.Connection, import_id: int, *, only_questions: bool = False,
               with_lines: bool = True) -> dict:
    imp = _get(conn, import_id)
    lines = _lines(conn, import_id) if with_lines else []
    if only_questions:
        lines = [x for x in lines if x["question"] and not x["answered_at"]]
    skipped = common.scalar(conn, "SELECT COUNT(*) FROM statement_lines WHERE import_id=? AND decision='skip'",
                            (import_id,))
    from budget.importer.detect import label as parser_label
    return {"id": imp["id"], "file_name": imp["file_name"], "parser": imp["parser"],
            "parser_label": parser_label(imp["parser"]), "account_id": imp["account_id"],
            "period_from": imp["period_from"], "period_to": imp["period_to"], "status": imp["status"],
            "counts": {"total": imp["rows_total"], "new": imp["rows_new"], "merged": imp["rows_merged"],
                       "duplicate": imp["rows_duplicate"], "skipped": skipped,
                       "questions_open": imp["questions_open"]},
            "lines": [_line_out(conn, x) for x in lines], "created_at": imp["created_at"],
            "committed_at": imp["committed_at"]}


def list_out(conn: sqlite3.Connection) -> list[dict]:
    return [import_out(conn, r["id"], with_lines=False)
            for r in common.rows(conn, "SELECT id FROM imports ORDER BY id DESC")]


def _require_status(imp: dict, status: str) -> None:
    if imp["status"] != status:
        names = {"parsed": "ждёт записи", "committed": "уже записан", "discarded": "отменён",
                 "rolled_back": "откатан"}
        raise ApiError(ErrorCode.IMPORT_STATE, f"Этот импорт {names[imp['status']]}.", {"status": imp["status"]})


# ------------------------------------------------------------------ ответы на вопросы
def _fee_needed(line: dict, event_amount: int) -> bool:
    """Займ по журналу: записана вся сумма списания (±1 сом) → комиссия внутри; иначе отдельной строкой.
    У возврата (деньги пришли) отдельной комиссии нет."""
    return bool(line["fee"]) and line["amount"] < 0 and abs(abs(line["amount"]) - event_amount) > 100


def _apply_choice(conn: sqlite3.Connection, line: dict, extra: dict, answer: dict, kind: str | None) -> str:
    """Меняет extra['proposal'] по коду варианта; → decision."""
    proposal, decision = extra["proposal"], line["decision"]
    choice = answer["choice"]
    name, _, tail = choice.partition(":")
    ident = int(tail) if tail.isdigit() else None
    bad = common.invalid({"choice": f"непонятный вариант {choice!r}"})
    incoming = line["amount"] > 0
    if name == "cat" and ident:
        cat = categories.cat_by_id(conn, ident)
        if not cat:
            raise bad
        proposal.update(category_id=ident, type="income" if cat["group_kind"] == "income" else "expense",
                        debt_event_id=None)
    elif name == "person" and ident:
        if not common.scalar(conn, "SELECT 1 FROM people WHERE id=?", (ident,)):
            raise bad
        proposal["person_id"] = ident
        if kind == "category" and not incoming:      # вариант «Дал в долг: X»
            proposal.update(type="loan_out", category_id=None, debt_event_id=None)
        elif kind in ("person", "debt_match"):
            owed, mine = debts.owed(conn, ident)
            if incoming:
                proposal.update(type="loan_back" if owed >= debts.DUST else "inflow", category_id=None)
            elif proposal.get("type") in (None, "inflow"):
                proposal.update(type="my_debt" if mine >= debts.DUST else "loan_out", category_id=None)
    elif name == "debt" and ident:
        event = common.row(conn, "SELECT * FROM debt_events WHERE id=? AND deleted_at IS NULL", (ident,))
        types = {"lent": ("loan_out", -1), "repaid": ("loan_back", 1), "borrowed": ("my_debt", 1),
                 "repaid_by_me": ("my_debt", -1)}
        if not event or event["kind"] not in types or (types[event["kind"]][1] > 0) != incoming:
            raise bad
        proposal.update(type=types[event["kind"]][0], person_id=event["person_id"], category_id=None,
                        debt_event_id=ident, is_fee_row_needed=_fee_needed(line, event["amount"]))
    elif name == "merge" and ident:
        op = common.row(conn, "SELECT * FROM operations WHERE id=? AND deleted_at IS NULL "
                              "AND statement_line_id IS NULL AND account_id=?", (ident, line["account_id"]))
        if not op:
            raise common.invalid({"choice": "эту запись уже нельзя склеить"})
        extra["merge_with"] = ident
        decision = "merge"
    elif choice == "new":
        if decision == "merge":
            extra["merge_with"] = None
            decision = "new"
        elif decision == "skip":
            decision = "new"
    elif choice == "transfer":
        proposal.update(type="transfer", category_id=None, person_id=None, debt_event_id=None)
    elif choice == "skip":
        decision = "skip"
    else:
        raise bad
    if answer.get("type"):
        proposal["type"] = str(answer["type"])
    for key in ("category_id", "person_id", "comment"):
        if answer.get(key) is not None:
            if key == "category_id" and not categories.cat_by_id(conn, answer[key]):
                raise common.invalid({key: "нет такой категории"})
            if key == "person_id" and not common.scalar(conn, "SELECT 1 FROM people WHERE id=?", (answer[key],)):
                raise common.invalid({key: "нет такого человека"})
            proposal[key] = answer[key]
    return decision


def answer(conn: sqlite3.Connection, import_id: int, answers: list[dict], actor: str) -> dict:
    _require_status(_get(conn, import_id), "parsed")
    for item in answers:
        line = common.row(conn, "SELECT * FROM statement_lines WHERE id=? AND import_id=?",
                          (item["line_id"], import_id))
        if not line:
            raise common.invalid({"line_id": f"в этом импорте нет строки {item['line_id']}"})
        if line["decision"] == "duplicate":
            raise common.invalid({"line_id": "эта строка уже загружена"})
        extra = json.loads(line["raw"])
        question = json.loads(line["question"]) if line["question"] else None
        decision = _apply_choice(conn, line, extra, item, question["kind"] if question else None)
        extra["learn"] = bool(item.get("learn", True))
        conn.execute("UPDATE statement_lines SET raw=?, decision=?, answered_at=? WHERE id=?",
                     (json.dumps(extra, ensure_ascii=False), decision, timeutil.now_ts(), line["id"]))
    _recount(conn, import_id)
    return import_out(conn, import_id)


# ------------------------------------------------------------------ запись
def commit(conn: sqlite3.Connection, import_id: int, actor: str) -> dict:
    imp = _get(conn, import_id)
    _require_status(imp, "parsed")
    account = common.get_or_404(conn, "accounts", imp["account_id"], "account")
    created = merged = rules_created = aliases_created = 0
    created_ids: list[int] = []
    for line in _lines(conn, import_id):
        if line["decision"] == "duplicate":
            continue
        extra = json.loads(line["raw"])
        key = extra["line_key"]
        if common.scalar(conn, "SELECT 1 FROM statement_lines WHERE line_key=?", (key,)):
            conn.execute("UPDATE statement_lines SET decision='duplicate' WHERE id=?", (line["id"],))
            continue
        conn.execute("UPDATE statement_lines SET line_key=? WHERE id=?", (key, line["id"]))
        if line["decision"] == "skip":
            continue
        op_id = None
        if line["decision"] == "merge":
            op_id = _merge(conn, imp, account, line, extra, actor)
            if op_id:
                merged += 1
            else:
                conn.execute("UPDATE statement_lines SET decision='new' WHERE id=?", (line["id"],))
        if not op_id:
            op_id = _create_op(conn, imp, account, line, extra, actor)
            if op_id is None:
                conn.execute("UPDATE statement_lines SET decision='duplicate' WHERE id=?", (line["id"],))
                continue
            created += 1
            created_ids.append(op_id)
        conn.execute("UPDATE statement_lines SET operation_id=? WHERE id=?", (op_id, line["id"]))
        if extra.get("learn") and line["answered_at"]:
            saved = _learn_ex(conn, imp, line, extra, actor)
            if saved:
                rules_created += saved[0] == "rule"
                aliases_created += saved[0] == "alias"
                if saved[2]:        # новое (не обновлённое прежнее): откат импорта уберёт его (T5-9)
                    extra["learned"] = {"kind": saved[0], "id": saved[1]}
                    conn.execute("UPDATE statement_lines SET raw=? WHERE id=?",
                                 (json.dumps(extra, ensure_ascii=False, default=str), line["id"]))
    if created_ids:         # T4-9: ноги переводов между своими из разных выписок связываются в пару (заявка FM)
        operations.pair_transfer_legs(conn, created_ids)
    _recount(conn, import_id)
    conn.execute("UPDATE imports SET status='committed', committed_at=? WHERE id=?", (timeutil.now_ts(), import_id))
    common.audit(conn, actor, "imports", import_id, "update", {"status": ["parsed", "committed"]})
    return {"import": import_out(conn, import_id), "created": created, "merged": merged,
            "rules_created": rules_created, "aliases_created": aliases_created}


def _client_id(line_key: str) -> str:
    return "imp:" + hashlib.sha1(line_key.encode()).hexdigest()[:20]


def _principal(line: dict, proposal: dict) -> tuple[int, int]:
    """(сумма основной операции, комиссия отдельной строкой). amount строки — всё списание с комиссией."""
    if proposal.get("is_fee_row_needed") and line["fee"] and line["amount"] < 0:
        return line["amount"] + line["fee"], line["fee"]
    return line["amount"], 0


def _merge(conn: sqlite3.Connection, imp: dict, account: dict, line: dict, extra: dict, actor: str) -> int | None:
    """Склейка: категория, человек и комментарий владельца остаются; из выписки — время и название."""
    op = common.row(conn, "SELECT * FROM operations WHERE id=? AND deleted_at IS NULL AND statement_line_id IS NULL "
                          "AND account_id=?", (extra.get("merge_with"), account["id"]))
    if not op:
        return None
    rate = op["rate_e4"]
    changes = {"statement_line_id": line["id"], "import_id": imp["id"], "ts": line["ts"],
               "merchant": line["counterparty"] or op["merchant"]}
    common.update(conn, "operations", op["id"], changes, bump_version=True, touch=True)
    common.audit(conn, "import", "operations", op["id"], "update", common.diff_of(op, changes))
    children = common.rows(conn, "SELECT * FROM operations WHERE parent_id=? AND is_fee=1 AND deleted_at IS NULL",
                           (op["id"],))
    for child in children:
        common.update(conn, "operations", child["id"], {"ts": line["ts"]}, bump_version=True, touch=True)
    if not children and line["fee"] and op["amount"] == line["amount"] + line["fee"]:
        operations.insert_fee_child(conn, parent_id=op["id"], client_id=_client_id(extra["line_key"]), ts=line["ts"],
                                    account=account, fee=line["fee"], merchant=changes["merchant"], source="import",
                                    actor="import", import_id=imp["id"], rate_e4=rate)
    return op["id"]


def _create_op(conn: sqlite3.Connection, imp: dict, account: dict, line: dict, extra: dict,
               actor: str) -> int | None:
    proposal = extra["proposal"]
    client_id = _client_id(extra["line_key"])
    if common.scalar(conn, "SELECT 1 FROM operations WHERE client_id=?", (client_id,)):
        return None
    amount, fee = _principal(line, proposal)
    op_type = proposal.get("type") or ("inflow" if amount > 0 else "expense")
    if (op_type in operations.POSITIVE_ONLY and amount < 0) or (op_type in operations.NEGATIVE_ONLY and amount > 0):
        op_type = "inflow" if amount > 0 else "expense"
    category = categories.cat_by_id(conn, proposal["category_id"]) if proposal.get("category_id") else None
    if op_type not in operations.CATEGORY_TYPES:
        category = None
    elif category and category["group_kind"] != operations.CATEGORY_TYPES[op_type]:
        category = None
    person_id = proposal.get("person_id")
    if person_id and not common.scalar(conn, "SELECT 1 FROM people WHERE id=?", (person_id,)):
        person_id = None
    if op_type in operations.LEG_TYPES:
        person_id = None
    question = None
    open_question = line["question"] and not line["answered_at"]
    errors = operations.check_fields(op_type, amount, category, person_id, "ok",
                                     is_leg=op_type in operations.LEG_TYPES)
    if open_question:
        question = json.loads(line["question"])["text"]
    elif errors:
        question = "; ".join(errors.values())
    elif category and category["code"] == "other.unsorted" and not line["answered_at"]:
        question = "Не разобрано: выбери, что это было."    # висит, пока владелец не выберет категорию
    status = "review" if question else "ok"
    if op_type == "expense" and not person_id and category:
        person_id = people.default_person_for(conn, category["id"])     # расход группы «близкий человек» — его
    rule_id = proposal.get("rule_id")
    if rule_id and not common.scalar(conn, "SELECT 1 FROM rules WHERE id=?", (rule_id,)):
        rule_id = None
    op_id = operations.insert_op(
        conn, client_id=client_id, ts=line["ts"], account=account, amount=amount, op_type=op_type, source="import",
        actor="import", category_id=category["id"] if category else None, person_id=person_id,
        merchant=line["counterparty"], comment=proposal.get("comment"), status=status, question=question,
        import_id=imp["id"], statement_line_id=line["id"], rule_id=rule_id)
    if rule_id:
        conn.execute("UPDATE rules SET hits=hits+1, last_hit_at=? WHERE id=?", (timeutil.now_ts(), rule_id))
    if fee:
        operations.insert_fee_child(conn, parent_id=op_id, client_id=client_id, ts=line["ts"], account=account,
                                    fee=fee, merchant=line["counterparty"], source="import", actor="import",
                                    import_id=imp["id"])
    _link_debt(conn, op_id, client_id, line, proposal, op_type, amount, person_id, status)
    income_id = proposal.get("expected_income_id")
    if income_id and op_type == "income" and common.scalar(
            conn, "SELECT 1 FROM expected_incomes WHERE id=? AND status='expected'", (income_id,)):
        plan.mark_received(conn, income_id, op_id, "import")
    return op_id


def _link_debt(conn: sqlite3.Connection, op_id: int, client_id: str, line: dict, proposal: dict, op_type: str,
               amount: int, person_id: int | None, status: str) -> None:
    """Деньги → журнал долгов. Сначала ищем существующую запись: журнал не должен задвоиться."""
    event_id = proposal.get("debt_event_id")
    if event_id and common.scalar(conn, "SELECT 1 FROM debt_events WHERE id=? AND deleted_at IS NULL", (event_id,)):
        conn.execute("UPDATE operations SET debt_event_id=? WHERE id=?", (event_id, op_id))
        return
    kind = operations.debt_kind(op_type, amount, person_id)
    if not kind or status == "review":
        return
    on = line["ts"][:10]
    for candidate in dict.fromkeys((abs(amount), abs(line["amount"]))):
        found = debts.find_unlinked(conn, person_id, kind, candidate, on)
        if found:
            conn.execute("UPDATE operations SET debt_event_id=? WHERE id=?", (found, op_id))
            return
    if not line["answered_at"]:
        return   # долг в журнал добавляется только по ответу владельца
    new_id, _ = debts.add_event(conn, client_id=f"op:{client_id}", person_id=person_id, kind=kind, on=on,
                                amount=abs(amount), includes_fee=False, comment=proposal.get("comment"),
                                source="import", actor="import")
    conn.execute("UPDATE operations SET debt_event_id=? WHERE id=?", (new_id, op_id))


def _learn(conn: sqlite3.Connection, imp: dict, line: dict, extra: dict, actor: str) -> str | None:
    """→ 'rule' | 'alias' | None (что выучили; сигнатура прежняя — на неё опираются тесты)."""
    saved = _learn_ex(conn, imp, line, extra, actor)
    return saved[0] if saved else None


def _learn_ex(conn: sqlite3.Connection, imp: dict, line: dict, extra: dict,
              actor: str) -> tuple[str, int, bool] | None:
    """→ ('rule' | 'alias', id, создано_ли_новое). Новое — чтобы откат импорта знал, что убирать (T5-9)."""
    base = _engine()
    original, chosen = extra.get("original", {}), extra["proposal"]
    snapshot = base.OperationSnapshot(
        line["operation_id"] or 0, line["account_id"], line["amount"],
        original.get("type") or ("inflow" if line["amount"] > 0 else "expense"), original.get("category_id"),
        original.get("person_id"), line["counterparty"], original.get("rule_id"), "import", ts=line["ts"])

    def changed(key: str):
        return chosen.get(key) if chosen.get(key) != original.get(key) else None

    correction = base.Correction(type=changed("type"), category_id=changed("category_id"),
                                 person_id=changed("person_id"))
    if correction == base.Correction():
        return None
    try:
        context = build_context(conn, imp["account_id"], line["ts"][:10], line["ts"][:10], imp.get("parser"))
        last_rule = common.scalar(conn, "SELECT COALESCE(MAX(id), 0) FROM rules")
        last_alias = common.scalar(conn, "SELECT COALESCE(MAX(id), 0) FROM person_aliases")
        saved = rules.save_draft(conn, base.learn_from_correction(snapshot, correction, context), actor)
    except NotImplementedError:
        return None
    if not saved:
        return None
    return saved[0], saved[1], saved[1] > (last_rule if saved[0] == "rule" else last_alias)


def _unlearn(conn: sqlite3.Connection, import_id: int, actor: str) -> None:
    """Откат импорта убирает правила и алиасы, которые выучились на его ответах. Правило, которое уже
    существовало и лишь обновилось, остаётся."""
    for line in _lines(conn, import_id):
        learned = json.loads(line["raw"]).get("learned")
        if not learned:
            continue
        try:
            if learned["kind"] == "rule":
                if common.scalar(conn, "SELECT 1 FROM rules WHERE id=? AND origin='learned'", (learned["id"],)):
                    rules.delete(conn, learned["id"], actor)
            else:
                owner = common.scalar(conn, "SELECT person_id FROM person_aliases WHERE id=? AND source='learned'",
                                      (learned["id"],))
                if owner:
                    people.delete_alias(conn, owner, learned["id"], actor)
        except ApiError:
            log.warning("выученное при импорте %s не убрано: %s", import_id, learned)


def discard(conn: sqlite3.Connection, import_id: int, actor: str) -> dict:
    _require_status(_get(conn, import_id), "parsed")
    conn.execute("UPDATE imports SET status='discarded' WHERE id=?", (import_id,))
    common.audit(conn, actor, "imports", import_id, "update", {"status": ["parsed", "discarded"]})
    return import_out(conn, import_id)


def rollback(conn: sqlite3.Connection, import_id: int, actor: str) -> dict:
    """Мягко удалить созданное импортом; склеенные ручные записи остаются."""
    imp = _get(conn, import_id)
    _require_status(imp, "committed")
    if common.scalar(conn, "SELECT 1 FROM operations WHERE import_id=? AND source='migration' LIMIT 1", (import_id,)):
        raise ApiError(ErrorCode.IMPORT_STATE, "Это перенос старых данных — откатить его нельзя.",
                       {"status": "committed"})
    created = common.rows(conn, "SELECT * FROM operations WHERE import_id=? AND source='import' ORDER BY is_fee, id",
                          (import_id,))
    event_ids = {o["debt_event_id"] for o in created if o["debt_event_id"]}
    own_events = set()
    for event_id in event_ids:
        event = common.row(conn, "SELECT * FROM debt_events WHERE id=?", (event_id,))
        if event["source"] == "import" and not event["deleted_at"]:
            own_events.add(event_id)
    for op in created:
        if not common.scalar(conn, "SELECT deleted_at FROM operations WHERE id=?", (op["id"],)):
            operations.delete(conn, op["id"], actor)
    for op in created:
        # освобождаем client_id и связь со строкой: ту же выписку можно будет загрузить снова
        conn.execute("UPDATE operations SET client_id=? WHERE id=?", (f"{op['client_id']}:rb{import_id}", op["id"]))
    for event_id in own_events:
        if not common.scalar(conn, "SELECT 1 FROM operations WHERE debt_event_id=? AND deleted_at IS NULL",
                             (event_id,)):
            debts.delete_event_row(conn, event_id, actor)
            conn.execute("UPDATE debt_events SET client_id=client_id || ? WHERE id=?", (f":rb{import_id}", event_id))
    conn.execute("UPDATE operations SET statement_line_id=NULL, import_id=NULL, updated_at=?, version=version+1 "
                 "WHERE import_id=? AND source<>'import'", (timeutil.now_ts(), import_id))
    _unlearn(conn, import_id, actor)
    for line in _lines(conn, import_id):
        if _clean_key(line["line_key"]) == line["line_key"]:
            conn.execute("UPDATE statement_lines SET line_key=? WHERE id=?",
                         (f"{line['line_key']}|rb{import_id}", line["id"]))
    conn.execute("UPDATE imports SET status='rolled_back' WHERE id=?", (import_id,))
    common.audit(conn, actor, "imports", import_id, "update", {"status": ["committed", "rolled_back"]})
    return import_out(conn, import_id)
