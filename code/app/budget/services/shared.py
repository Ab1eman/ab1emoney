"""Общие траты с соседом — раздел «Квартира» (contract.md §4.27).

Суммы здесь не дублируются: трата раздела — это связь двух обычных операций.
  платил я     — мой расход (моя доля + личная часть чека) и «Займ выдан» соседу (его доля);
  платил сосед — «Мой долг» (моя доля, +) и мой расход на неё же (−) на одном счёте: остаток счёта не меняется.
Кто кому должен — сальдо долгов с этим человеком (v_person_debt сворачивает его в одну сумму).
Правка или удаление операции в ленте сразу видны и здесь.
"""
from __future__ import annotations

import json
import sqlite3

from budget import timeutil
from budget.services import common, debts, operations

KINDS = ("rent", "internet", "utilities", "groceries", "household", "deposit", "other")
PUBLIC_MONTHS = 6


# ------------------------------------------------------------------ чтение
def _space(conn: sqlite3.Connection, ident: int) -> dict:
    return common.get_or_404(conn, "shared_spaces", ident, "shared_space")


def balance(conn: sqlite3.Connection, person_id: int) -> int:
    """> 0 — сосед должен мне, < 0 — я ему."""
    owed_to_me, i_owe = debts.owed(conn, person_id)
    return owed_to_me - i_owe


def space_out(conn: sqlite3.Connection, s: dict) -> dict:
    name = common.scalar(conn, "SELECT display_name FROM people WHERE id=?", (s["person_id"],))
    return {"id": s["id"], "title": s["title"], "person_id": s["person_id"], "person_name": name,
            "balance": balance(conn, s["person_id"]), "version": s["version"]}


def list_spaces(conn: sqlite3.Connection) -> list[dict]:
    return [space_out(conn, s) for s in common.rows(conn, "SELECT * FROM shared_spaces ORDER BY id")]


# трата видна, пока жива операция соседа: удалили её в ленте — делить больше нечего
EXPENSES = ("SELECT e.*, t.ts AS ts, t.month AS month, t.account_id AS account_id, m.merchant AS merchant, "
            "abs(t.amount_kgs) AS their_op, CASE WHEN m.deleted_at IS NULL THEN abs(m.amount_kgs) END AS my_op, "
            "CASE WHEN m.deleted_at IS NULL THEN m.category_id END AS category_id "
            "FROM shared_expenses e JOIN operations t ON t.id=e.their_op_id AND t.deleted_at IS NULL "
            "LEFT JOIN operations m ON m.id=e.my_op_id WHERE e.deleted_at IS NULL ")


def expense_out(r: dict) -> dict:
    mine = r["my_op"] or 0
    if r["paid_by"] == "me":
        my_share, their_share = max(mine - r["personal"], 0), r["their_op"]
    else:
        my_share, their_share = r["their_op"], r["other_share"]
    return {"id": r["id"], "space_id": r["space_id"], "kind": r["kind"], "title": r["title"] or r["merchant"],
            "ts": r["ts"], "paid_by": r["paid_by"], "total": my_share + their_share, "my_share": my_share,
            "their_share": their_share, "personal": r["personal"], "account_id": r["account_id"],
            "category_id": r["category_id"], "items": json.loads(r["items"]) if r["items"] else [],
            "note": r["note"], "my_operation_id": r["my_op_id"], "their_operation_id": r["their_op_id"],
            "version": r["version"]}


def _expense(conn: sqlite3.Connection, ident: int) -> dict:
    r = common.row(conn, EXPENSES + "AND e.id=?", (ident,))
    if not r:
        raise common.not_found("shared_expense", ident)
    return r


def _settlements(conn: sqlite3.Connection, s: dict) -> list[dict]:
    """Деньги между нами, которые не часть общей траты: он мне (+) или я ему (−). С первого дня раздела:
    прежние займы этого человека к квартире не относятся (в сальдо они есть). За день — одной строкой: перевод,
    который закрыл долг с излишком, в базе лежит двумя записями."""
    first = common.scalar(conn, "SELECT MIN(substr(t.ts,1,10)) FROM shared_expenses e JOIN operations t "
                                "ON t.id=e.their_op_id AND t.deleted_at IS NULL WHERE e.space_id=? "
                                "AND e.deleted_at IS NULL", (s["id"],))
    since = min(first or "9999", s["created_at"][:10])
    found = common.rows(conn, "SELECT d.date, d.kind IN ('lent','repaid_by_me','forgiven') AS from_me, "
                              "SUM(d.amount) AS amount FROM debt_events d "
                              "WHERE d.person_id=? AND d.date>=? AND d.deleted_at IS NULL AND NOT EXISTS (SELECT 1 FROM operations o "
                              "JOIN shared_expenses e ON e.their_op_id=o.id AND e.deleted_at IS NULL "
                              "WHERE o.debt_event_id=d.id AND o.deleted_at IS NULL) "
                              "GROUP BY 1, 2 ORDER BY d.date DESC, MAX(d.id) DESC",
                        (s["person_id"], since))
    return [{"date": r["date"], "from_me": bool(r["from_me"]), "amount": r["amount"]} for r in found]


def _by_kind(items: list[dict]) -> list[dict]:
    out = []
    for kind in KINDS:
        group = [i for i in items if i["kind"] == kind]
        if group and kind != "deposit":
            out.append({"kind": kind, "count": len(group), "total": sum(i["total"] for i in group),
                        "i_paid": sum(i["total"] for i in group if i["paid_by"] == "me"),
                        "they_paid": sum(i["total"] for i in group if i["paid_by"] == "them")})
    return out


def detail(conn: sqlite3.Connection, ident: int, month: str | None = None) -> dict:
    s = _space(conn, ident)
    every = common.rows(conn, EXPENSES + "AND e.space_id=? ORDER BY t.ts DESC, e.id DESC", (ident,))
    month = month or timeutil.current_month()
    shown = [expense_out(r) for r in every if r["month"] == month and r["kind"] != "deposit"]
    moves = _settlements(conn, s)
    return {"space": space_out(conn, s), "month": month,
            "months": sorted({r["month"] for r in every} | {m["date"][:7] for m in moves}
                             | {timeutil.current_month()}, reverse=True),
            "by_kind": _by_kind(shown), "total": sum(i["total"] for i in shown),
            "my_total": sum(i["my_share"] for i in shown), "expenses": shown,
            "settlements": [m for m in moves if m["date"][:7] == month],
            "deposits": [expense_out(r) for r in every if r["kind"] == "deposit"]}


# ------------------------------------------------------------------ раздел
def create_space(conn: sqlite3.Connection, data: dict, actor: str) -> tuple[dict, bool]:
    existing = common.row(conn, "SELECT * FROM shared_spaces WHERE client_id=?", (data["client_id"],))
    if existing:
        return space_out(conn, existing), True
    person = common.require_ref(conn, "people", data["person_id"], "person_id")
    if person["is_archived"]:
        raise common.invalid({"person_id": "человек в архиве"})
    if common.row(conn, "SELECT 1 AS x FROM shared_spaces WHERE person_id=?", (person["id"],)):
        raise common.invalid({"person_id": "с этим человеком раздел уже есть"})
    now = timeutil.now_ts()
    ident = common.insert(conn, "shared_spaces", {"client_id": data["client_id"], "title": data["title"],
                                                  "person_id": person["id"], "created_at": now, "updated_at": now})
    common.audit(conn, actor, "shared_spaces", ident, "create")
    return space_out(conn, _space(conn, ident)), False


def patch_space(conn: sqlite3.Connection, ident: int, changes: dict, actor: str) -> dict:
    s = _space(conn, ident)
    version = changes.pop("version")
    if common.check_version(s, version, lambda: space_out(conn, s), changes):
        return space_out(conn, s)
    common.update(conn, "shared_spaces", ident, changes, bump_version=True, touch=True)
    common.audit(conn, actor, "shared_spaces", ident, "update", common.diff_of(s, changes))
    return space_out(conn, _space(conn, ident))


# ------------------------------------------------------------------ траты
def _split(total: int, personal: int, their_share: int | None) -> tuple[int, int]:
    """total — весь чек, personal — только моё. → (моя доля общего, доля соседа); лишний тыйын — мне."""
    common_part = total - personal
    if total <= 0:
        raise common.invalid({"total": "сумма больше нуля"})
    if personal < 0 or common_part <= 0:
        raise common.invalid({"personal": "личная часть меньше суммы чека"})
    theirs = common_part // 2 if their_share is None else their_share
    if theirs < 0 or theirs > common_part:
        raise common.invalid({"their_share": "доля не больше общей части"})
    return common_part - theirs, theirs


def _their_account(conn: sqlite3.Connection) -> int | None:
    """Платил сосед: пара «взял в долг» и «потратил» в сумме 0, лучше — на наличных, чтобы не мешать сверке карт."""
    r = common.row(conn, "SELECT id FROM accounts WHERE kind='cash' AND currency='KGS' AND is_archived=0 "
                         "ORDER BY sort, id LIMIT 1")
    return r["id"] if r else None


def _kgs(conn: sqlite3.Connection, account_id: int | None) -> None:
    acc = common.require_ref(conn, "accounts", account_id, "account_id")
    if acc and acc["currency"] != "KGS":
        raise common.invalid({"account_id": "общие траты — только с сомового счёта"})


def _linkable(conn: sqlite3.Connection, op_id: int, field: str) -> dict:
    op = common.row(conn, "SELECT * FROM operations WHERE id=? AND deleted_at IS NULL", (op_id,))
    if not op or op["is_fee"] or op["currency"] != "KGS":
        raise common.invalid({field: "эту запись нельзя сделать общей"})
    if common.row(conn, "SELECT 1 AS x FROM shared_expenses WHERE deleted_at IS NULL AND (my_op_id=? OR their_op_id=?)",
                  (op_id, op_id)):
        raise common.invalid({field: "запись уже в общих тратах"})
    return op


def _items(data: dict) -> str | None:
    return json.dumps(data["items"], ensure_ascii=False) if data.get("items") else None


def add_expense(conn: sqlite3.Connection, space_id: int, data: dict, actor: str) -> tuple[dict, bool]:
    existing = common.row(conn, "SELECT id FROM shared_expenses WHERE client_id=?", (data["client_id"],))
    if existing:
        return expense_out(_expense(conn, existing["id"])), True
    s = _space(conn, space_id)
    person_id, key, paid_by = s["person_id"], data["client_id"], str(data["paid_by"])
    personal, other = data.get("personal") or 0, None
    my_op = their_op = None
    if data.get("their_operation_id"):                       # уже разделённая раньше трата: только связать
        theirs = _linkable(conn, data["their_operation_id"], "their_operation_id")
        if theirs["type"] != "loan_out" or theirs["person_id"] != person_id or paid_by != "me":
            raise common.invalid({"their_operation_id": "нужен займ этому человеку"})
        their_op = theirs["id"]
        if data.get("operation_id"):
            mine = _linkable(conn, data["operation_id"], "operation_id")
            if mine["amount"] >= 0 or -mine["amount"] < personal:
                raise common.invalid({"operation_id": "нужна моя трата не меньше личной части"})
            my_op = mine["id"]
    elif data.get("operation_id"):                           # «В общие» из ленты: моя трата целиком → доли
        op = _linkable(conn, data["operation_id"], "operation_id")
        if op["type"] != "expense" or op["amount"] >= 0 or paid_by != "me":
            raise common.invalid({"operation_id": "общей можно сделать только свою трату"})
        mine, theirs = _split(-op["amount"], personal, data.get("their_share"))
        if not theirs or not mine + personal:
            raise common.invalid({"their_share": "у каждого должна быть доля"})
        _set_amount(conn, op["id"], -(mine + personal), actor)
        their_op = _loan(conn, key, op["ts"], op["account_id"], theirs, person_id, op["merchant"], actor)
        my_op = op["id"]
    else:
        if not data.get("total"):
            raise common.invalid({"total": "нужна сумма"})
        if paid_by == "them" and personal:
            raise common.invalid({"personal": "личная часть бывает только в моём чеке"})
        mine, theirs = _split(data["total"], personal, data.get("their_share"))
        ts, merchant = data.get("ts") or timeutil.now_ts(), data.get("title")
        account = data.get("account_id")
        if paid_by == "them":
            if not mine:
                raise common.invalid({"their_share": "моей доли нет — записывать нечего"})
            account, other = _their_account(conn) or account, theirs
        elif not theirs:
            raise common.invalid({"their_share": "у соседа нет доли — это обычная трата"})
        _kgs(conn, account)
        if mine + personal and data.get("category_id") is None:
            raise common.invalid({"category_id": "категория моей доли"})
        base = {"ts": ts, "account_id": account, "merchant": merchant, "fee": 0, "source": "manual"}
        if paid_by == "them":
            out, _ = operations.create(conn, {**base, "client_id": f"{key}:their", "amount": mine, "type": "my_debt",
                                              "person_id": person_id, "comment": "общая трата, платил сосед"}, actor)
            their_op = out["operation"]["id"]
        else:
            their_op = _loan(conn, key, ts, account, theirs, person_id, merchant, actor)
        if mine + personal:
            out, _ = operations.create(conn, {**base, "client_id": f"{key}:me", "amount": -(mine + personal),
                                              "type": "expense", "category_id": data["category_id"],
                                              "comment": data.get("note")}, actor)
            my_op = out["operation"]["id"]
    now = timeutil.now_ts()
    ident = common.insert(conn, "shared_expenses", {
        "client_id": key, "space_id": space_id, "kind": str(data["kind"]), "title": data.get("title"),
        "paid_by": paid_by, "personal": personal, "other_share": other, "items": _items(data),
        "note": data.get("note"), "my_op_id": my_op, "their_op_id": their_op, "created_at": now, "updated_at": now})
    common.audit(conn, actor, "shared_expenses", ident, "create")
    return expense_out(_expense(conn, ident)), False


def _loan(conn: sqlite3.Connection, key: str, ts: str, account: int | None, amount: int, person_id: int,
          merchant: str | None, actor: str) -> int:
    out, _ = operations.create(conn, {"client_id": f"{key}:their", "ts": ts, "account_id": account, "amount": -amount,
                                      "type": "loan_out", "person_id": person_id, "merchant": merchant, "fee": 0,
                                      "fee_to_debt": False, "comment": "доля в общей трате", "source": "manual"}, actor)
    return out["operation"]["id"]


def _set_amount(conn: sqlite3.Connection, op_id: int, amount: int, actor: str) -> None:
    """Делим сумму, а не комиссию: банк взял её со всего перевода, поэтому она остаётся прежней (и моей)."""
    op = operations.get_row(conn, op_id)
    if op["amount"] == amount:
        return
    fees = common.rows(conn, "SELECT id, amount FROM operations WHERE parent_id=? AND is_fee=1 AND deleted_at IS NULL", (op_id,))
    operations.patch(conn, op_id, {"version": op["version"], "amount": amount}, actor)
    for fee in fees:
        now = operations.get_row(conn, fee["id"])
        if now["amount"] != fee["amount"]:
            operations.patch(conn, fee["id"], {"version": now["version"], "amount": fee["amount"]}, actor)


def patch_expense(conn: sqlite3.Connection, ident: int, changes: dict, actor: str) -> dict:
    r = _expense(conn, ident)
    version = changes.pop("version")
    if common.check_version(r, version, lambda: expense_out(r), dict(changes)):
        return expense_out(r)
    now_out = expense_out(r)
    money = {k: changes.pop(k) for k in ("total", "personal", "their_share") if k in changes}
    fields = {k: changes[k] for k in ("title", "note") if k in changes}
    if changes.get("kind"):
        fields["kind"] = str(changes["kind"])
    if "items" in changes:
        fields["items"] = _items(changes)
    if money:
        personal = r["personal"] if money.get("personal") is None else money["personal"]
        if r["paid_by"] == "them" and personal:
            raise common.invalid({"personal": "личная часть бывает только в моём чеке"})
        total = money.get("total") or now_out["total"] + r["personal"]
        mine, theirs = _split(total, personal, money.get("their_share"))
        if r["paid_by"] == "me":
            if not theirs or not r["my_op"] or not mine + personal:
                raise common.invalid({"their_share": "у каждого должна быть доля"})
            _set_amount(conn, r["my_op_id"], -(mine + personal), actor)
            _set_amount(conn, r["their_op_id"], -theirs, actor)
        else:
            if not mine or not r["my_op"]:
                raise common.invalid({"their_share": "моей доли нет"})
            _set_amount(conn, r["their_op_id"], mine, actor)
            _set_amount(conn, r["my_op_id"], -mine, actor)
            fields["other_share"] = theirs
        fields["personal"] = personal
    common.update(conn, "shared_expenses", ident, fields, bump_version=True, touch=True)
    common.audit(conn, actor, "shared_expenses", ident, "update", common.diff_of(r, fields))
    return expense_out(_expense(conn, ident))


def delete_expense(conn: sqlite3.Connection, ident: int, actor: str, keep_mine: bool = False) -> None:
    """keep_mine — «Убрать из общих»: покупка целиком снова моя. Иначе обе операции уходят в корзину."""
    r = _expense(conn, ident)
    if keep_mine and (r["paid_by"] != "me" or not r["my_op"] or r["kind"] == "deposit"):
        raise common.invalid({"keep_mine": "оставить себе можно только покупку, которую оплатил ты"})
    common.update(conn, "shared_expenses", ident, {"deleted_at": timeutil.now_ts()}, bump_version=True, touch=True)
    common.audit(conn, actor, "shared_expenses", ident, "delete", {"keep_mine": [None, keep_mine]})
    operations.delete(conn, r["their_op_id"], actor)
    if keep_mine:
        _set_amount(conn, r["my_op_id"], -(r["my_op"] + r["their_op"]), actor)
    elif r["my_op"]:
        operations.delete(conn, r["my_op_id"], actor)


def settle(conn: sqlite3.Connection, space_id: int, data: dict, actor: str) -> tuple[dict, bool]:
    """«Рассчитались»: перевод между нами. Без суммы — весь долг; направление — от того, кто должен."""
    s = _space(conn, space_id)
    replay = bool(common.row(conn, "SELECT 1 AS x FROM operations WHERE client_id=?", (data["client_id"],)))
    if not replay:
        now = balance(conn, s["person_id"])
        from_me = data["from_me"] if data.get("from_me") is not None else now < 0
        amount = data.get("amount") or abs(now)
        if not amount:
            raise common.invalid({"amount": "вы в расчёте — переводить нечего"})
        _kgs(conn, data.get("account_id"))
        body = {"client_id": data["client_id"], "ts": data.get("ts"), "account_id": data.get("account_id"),
                "person_id": s["person_id"], "comment": f"расчёт: {s['title']}", "source": "manual",
                "amount": -amount if from_me else amount, "type": "my_debt" if from_me else "loan_back"}
        if from_me and data.get("credit_fee") is not None:
            body["credit_fee"] = data["credit_fee"]
        elif not from_me:
            body["fee"] = 0
        operations.create(conn, body, actor)
    return space_out(conn, s), replay


# ------------------------------------------------------------------ страница соседа
def public_page(conn: sqlite3.Connection, link: dict) -> dict:
    """Только общее: без личной части чека, моих заметок, счетов и категорий. Знак — глазами соседа."""
    s = _space(conn, link["space_id"])
    every = [expense_out(r) for r in common.rows(conn, EXPENSES + "AND e.space_id=? ORDER BY t.ts DESC, e.id DESC",
                                                 (s["id"],))]
    moves = _settlements(conn, s)
    months = sorted({e["ts"][:7] for e in every} | {m["date"][:7] for m in moves}, reverse=True)[:PUBLIC_MONTHS]
    name = common.scalar(conn, "SELECT display_name FROM people WHERE id=?", (s["person_id"],))
    return {"view": "shared", "name": name, "title": s["title"], "you_owe": balance(conn, s["person_id"]),
            "as_of": timeutil.now_ts(), "expires_at": link["expires_at"],
            "expenses": [{"date": e["ts"][:10], "kind": e["kind"], "title": e["title"], "total": e["total"],
                          "paid_by_you": e["paid_by"] == "them", "your_share": e["their_share"],
                          "items": [{"name": i["name"], "amount": i["amount"]} for i in e["items"] if i["shared"]]}
                         for e in every if e["ts"][:7] in months],
            "settlements": [{"date": m["date"], "from_you": not m["from_me"], "amount": m["amount"]}
                            for m in moves if m["date"][:7] in months]}
