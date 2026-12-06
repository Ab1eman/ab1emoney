"""Черновики бота (таблица bot_drafts): разбор текста, правка кнопками, запись, отмена.

Без aiogram: всё синхронное, на вход — соединение SQLite внутри db.read() / db.write().
Деньги записывает только ядро (services.operations.create с actor="bot").
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta

from budget import money, timeutil
from budget.errors import ApiError
from budget.services import (accounts, categories, common, debts, operations, people, quickparse, rates, settings)

ACTOR = "bot"
TTL = timedelta(hours=24)
NEEDS_PERSON = ("loan_out", "loan_back")
CAN_HAVE_PERSON = ("loan_out", "loan_back", "for_other", "my_debt")


class DraftError(Exception):
    """Действие с черновиком невозможно; текст показывается владельцу."""


# ------------------------------------------------------------------ хранение
def _load(row: dict) -> dict:
    row["parsed"] = json.loads(row["parsed"])
    return row


def get(conn: sqlite3.Connection, draft_id: int) -> dict | None:
    row = common.row(conn, "SELECT * FROM bot_drafts WHERE id=?", (draft_id,))
    return _load(row) if row else None


def when(draft: dict) -> str:
    """Время записи: сказанное в тексте («вчера», «05.12») или момент, когда написали (T5-2)."""
    return draft["parsed"].get("ts") or draft["created_at"]


def is_stale(draft: dict) -> bool:
    return timeutil.now() - datetime.fromisoformat(draft["created_at"]) > TTL


def expire_old(conn: sqlite3.Connection) -> int:
    """pending старше 24 ч → expired (§4.11)."""
    border = timeutil.to_ts(timeutil.now() - TTL)
    return conn.execute("UPDATE bot_drafts SET status='expired', updated_at=? WHERE status='pending' AND created_at<?",
                        (timeutil.now_ts(), border)).rowcount


def _set(conn: sqlite3.Connection, draft_id: int, **fields) -> None:
    if "parsed" in fields:
        fields["parsed"] = json.dumps(fields["parsed"], ensure_ascii=False)
    common.update(conn, "bot_drafts", draft_id, fields, touch=True)


def set_message(conn: sqlite3.Connection, draft_id: int, message_id: int) -> None:
    _set(conn, draft_id, message_id=message_id)


def create_from_text(conn: sqlite3.Connection, chat_id: int, text: str) -> tuple[list[int], str | None]:
    """→ (id черновиков, непонятые куски). Каждый кусок (по «;» и строкам) — свой черновик."""
    expire_old(conn)
    result = quickparse.parse(conn, text)
    ids = []
    now = timeutil.now_ts()
    remembered = _remembered_credit_fee(conn)
    for parsed in result["drafts"]:
        parsed["credit_fee"] = remembered.get(fee_class(parsed))    # последний выбор; None — как решит ядро
        _refresh_fee(conn, parsed)
        if not parsed["fee_possible"]:
            parsed["credit_fee"] = None            # у этой записи комиссии не бывает — выбор не при чём
        ids.append(common.insert(conn, "bot_drafts", {
            "chat_id": chat_id, "message_id": None, "text": parsed["text"],
            "parsed": json.dumps(parsed, ensure_ascii=False), "status": "pending", "operation_id": None,
            "created_at": now, "updated_at": now}))
    return ids, result["unparsed"]


def pending(conn: sqlite3.Connection, draft_id: int, chat_id: int) -> dict:
    """Черновик этого чата, который ещё можно править. Просроченный помечается expired."""
    draft = get(conn, draft_id)
    if not draft or draft["chat_id"] != chat_id:
        raise DraftError("Не нашёл этот черновик.")
    if draft["status"] == "pending" and is_stale(draft):
        _set(conn, draft_id, status="expired")
        draft["status"] = "expired"
    if draft["status"] != "pending":
        raise DraftError({"confirmed": "Уже записано.", "cancelled": "Черновик отменён.",
                          "expired": "Черновику больше суток — напиши ещё раз."}[draft["status"]])
    return draft


# ------------------------------------------------------------------ чего не хватает
def missing(parsed: dict) -> list[str]:
    """Что мешает записать. Порядок — в каком порядке спрашивать."""
    kind, out = parsed["type"], []
    if "bad_date" in parsed["missing"]:        # «31.02» — не записываем молча с датой «сейчас»
        out.append("bad_date")
    if parsed["amount"] is None:
        out.append("amount")
    if "type" in parsed["missing"]:
        out.append("type")
    if (kind in NEEDS_PERSON and not parsed["person_id"]) or \
            ((parsed["person_candidates"] or parsed.get("new_person")) and not parsed["person_id"]):
        out.append("person_id")
    if not parsed["account_id"]:
        out.append("account_id")
    if kind in ("expense", "income") and not parsed["category_id"]:
        out.append("category_id")
    return out


# ------------------------------------------------------------------ правка
def _account(conn: sqlite3.Connection, account_id: int | None) -> dict | None:
    return common.row(conn, "SELECT * FROM accounts WHERE id=?", (account_id,)) if account_id else None


CREDIT_FEE_KEY = "bot_credit_fee"      # последний выбор «кредитные средства» (True/False), п. 18 CLAUDE.md


def _refresh_fee(conn: sqlite3.Connection, parsed: dict) -> None:
    """fee — комиссия, которая будет списана; fee_possible — бывает ли тут комиссия вообще (кнопка-переключатель);
    credit_fee — выбор владельца: None — как решит ядро, True/False — явно (T5-5)."""
    account = _account(conn, parsed["account_id"])
    auto = 0
    if account and parsed["amount"] is not None:
        cat = categories.cat_by_id(conn, parsed["category_id"]) if parsed["category_id"] else None
        person = parsed["person_id"] or (parsed["person_candidates"] or [None])[0]
        auto = operations.auto_fee(account, parsed["type"], parsed["amount"], person, cat["code"] if cat else None)
    parsed["fee_possible"] = bool(auto)
    parsed["fee"] = None if parsed.get("credit_fee") is False else (auto or None)


def fee_class(parsed: dict) -> str:
    """Выбор запоминается отдельно для своих денег (перевод, «Отложил») и для людей (займ, за другого)."""
    return "own" if parsed["type"] in operations.LEG_TYPES else "people"


def remember_credit_fee(conn: sqlite3.Connection, parsed: dict, value: bool) -> None:
    saved = _remembered_credit_fee(conn)
    saved[fee_class(parsed)] = value
    settings.put(conn, CREDIT_FEE_KEY, saved)


def _remembered_credit_fee(conn: sqlite3.Connection) -> dict:
    raw = common.scalar(conn, "SELECT value FROM settings WHERE key=?", (CREDIT_FEE_KEY,))
    value = json.loads(raw) if raw else {}
    return value if isinstance(value, dict) else {}


def account_choices(conn: sqlite3.Connection, parsed: dict) -> list[dict]:
    """Счета для кнопок; для «Отложил» — не накопительные.

    Сумма в сомах — счета в сомах. Сумма в $ — любой счёт, долларовые первыми: ядро пересчитает по курсу.
    """
    only = " AND currency='KGS'" if parsed["currency"] == "KGS" else ""
    found = common.rows(conn, f"SELECT * FROM accounts WHERE is_archived=0{only} "  # noqa: S608
                              "ORDER BY currency <> ?, sort, id", (parsed["currency"],))
    if parsed["type"] == "saving":
        found = [a for a in found if a["kind"] not in operations.SAVINGS_KINDS]
    return found


def category_kind(parsed: dict) -> str:
    return "income" if parsed["type"] == "income" else "expense"


def category_groups(conn: sqlite3.Connection, parsed: dict) -> list[dict]:
    return common.rows(conn, "SELECT g.id, g.name FROM category_groups g WHERE g.kind=? AND g.is_archived=0 AND EXISTS "
                             "(SELECT 1 FROM categories c WHERE c.group_id=g.id AND c.is_archived=0 "
                             "AND c.code<>'bank.fee3') ORDER BY g.sort, g.id", (category_kind(parsed),))


def group_categories(conn: sqlite3.Connection, group_id: int) -> list[dict]:
    return common.rows(conn, "SELECT id, name FROM categories WHERE group_id=? AND is_archived=0 "
                             "AND code<>'bank.fee3' ORDER BY sort, id", (group_id,))


def category_suggestions(conn: sqlite3.Connection, parsed: dict, limit: int = 5) -> list[dict]:
    ids = [i for i in [parsed["category_id"], *parsed["category_alternatives"]] if i]
    out = []
    for ident in dict.fromkeys(ids):
        cat = categories.cat_by_id(conn, ident)
        if cat:
            out.append({"id": cat["id"], "name": cat["name"]})
    return out[:limit]


def person_choices(conn: sqlite3.Connection, parsed: dict, limit: int = 12) -> list[dict]:
    """Неоднозначное имя — только кандидаты; иначе сначала те, с кем есть долг, потом недавние."""
    if parsed["person_candidates"]:
        ids = parsed["person_candidates"]
    else:
        balance = people.balances(conn)
        with_debt = sorted((p for p, (to_me, mine) in balance.items()
                            if abs(to_me) >= debts.DUST or abs(mine) >= debts.DUST),
                           key=lambda p: -abs(balance[p][0]))
        recent = [r[0] for r in conn.execute(
            "SELECT person_id FROM debt_events WHERE deleted_at IS NULL GROUP BY person_id ORDER BY MAX(date) DESC")]
        ids = list(dict.fromkeys(with_debt + recent))
    out = []
    for ident in ids:
        p = common.row(conn, "SELECT id, display_name FROM people WHERE id=? AND is_archived=0", (ident,))
        if p:
            out.append(p)
    return out[:limit]


def edit(conn: sqlite3.Connection, draft: dict, action: str, value: str) -> dict:
    """Изменение с кнопки: cat | acc | ppl | typ. → обновлённый черновик."""
    parsed = draft["parsed"]
    if action == "cat":
        cat = categories.cat_by_id(conn, int(value))
        if not cat or cat["group_kind"] != category_kind(parsed):
            raise DraftError("Эта категория не подходит.")
        parsed["category_id"], parsed["confidence"] = cat["id"], 1.0
    elif action == "acc":
        chosen = next((a for a in account_choices(conn, parsed) if a["id"] == int(value)), None)
        if not chosen:
            raise DraftError("Этот счёт не подходит.")
        parsed["account_id"] = chosen["id"]
    elif action == "ppl":
        person = common.row(conn, "SELECT id FROM people WHERE id=? AND is_archived=0", (int(value),))
        if not person:
            raise DraftError("Нет такого человека.")
        parsed["person_id"] = person["id"]
    elif action == "newp":
        name = (parsed.get("new_person") or "").strip()
        if not name:
            if parsed.get("person_id"):
                return draft                       # повторное нажатие: человек уже заведён
            raise DraftError("Не вижу имени нового человека.")
        created, _ = people.create(conn, {"client_id": f"bot:newperson:{draft['id']}", "display_name": name,
                                          "relation": "friend", "aliases": []}, ACTOR)
        parsed["person_id"], parsed["new_person"] = created["id"], None
        parsed["person_candidates"] = []
    elif action == "fee":
        _refresh_fee(conn, parsed)
        if not parsed["fee_possible"]:
            raise DraftError("На этом счёте комиссии нет.")
        parsed["credit_fee"] = value == "1"
        remember_credit_fee(conn, parsed, parsed["credit_fee"])
    elif action == "typ":
        if value not in ("lb", "md") or parsed["amount"] is None:
            raise DraftError("Так нельзя.")
        size = abs(parsed["amount"])
        if value == "lb":
            parsed["type"], parsed["amount"] = "loan_back", size
        else:
            parsed["type"], parsed["amount"] = "my_debt", -size
        parsed["missing"] = [m for m in parsed["missing"] if m != "type"]
    else:
        raise DraftError("Неизвестная кнопка.")
    _refresh_fee(conn, parsed)
    _set(conn, draft["id"], parsed=parsed)
    return draft


def cancel(conn: sqlite3.Connection, draft: dict) -> None:
    _set(conn, draft["id"], status="cancelled")


# ------------------------------------------------------------------ запись
def savings_account(conn: sqlite3.Connection, parsed: dict | None = None) -> dict | None:
    """Куда откладываем: счёт, который назвал разбор текста (`counter_account_id`), иначе первый накопительный."""
    named = (parsed or {}).get("counter_account_id")
    if named:
        found = common.row(conn, "SELECT * FROM accounts WHERE id=? AND is_archived=0", (named,))
        if found:
            return found
    marks = ",".join("?" * len(operations.SAVINGS_KINDS))
    return common.row(conn, f"SELECT * FROM accounts WHERE is_archived=0 AND kind IN ({marks}) "  # noqa: S608
                            f"ORDER BY sort, id LIMIT 1", operations.SAVINGS_KINDS)


def savings_amount(conn: sqlite3.Connection, parsed: dict, source: dict, target: dict, day: str) -> int | None:
    """Сколько придёт на накопления, если валюты разные (по курсу дня, как в интерфейсе)."""
    if source["currency"] == target["currency"]:
        return None
    size = abs(parsed["amount"])                       # в валюте, в которой написали
    if parsed["currency"] == target["currency"]:
        return size                                    # «отложил $20» — на накопления пришло ровно $20
    if target["currency"] == "USD":
        return money.div_round(size * money.RATE_SCALE, rates.rate_e4(conn, "USD", day))
    return money.to_kgs(size, rates.rate_e4(conn, source["currency"], day))


def client_id(draft: dict) -> str:
    """§1.2: bot:<chat_id>:<message_id> — id сообщения с кнопками, у каждого черновика оно своё."""
    return f"bot:{draft['chat_id']}:{draft['message_id'] or f'd{draft['id']}'}"


def confirm(conn: sqlite3.Connection, draft: dict) -> dict:
    """pending → операция. Вызывать внутри одной db.write(): статус и деньги меняются вместе. → OperationCreated."""
    parsed = draft["parsed"]
    if missing(parsed):
        raise DraftError("Сначала заполни недостающее.")
    data = {"client_id": client_id(draft), "ts": when(draft), "account_id": parsed["account_id"],
            "amount": parsed["amount"], "currency": parsed["currency"], "type": parsed["type"],
            "category_id": parsed["category_id"],
            "person_id": parsed["person_id"], "merchant": parsed["merchant"], "comment": parsed["comment"],
            "one_off": False, "fee": None, "fee_to_debt": None, "counter_account_id": None,
            "counter_amount": None, "source": "bot"}
    if parsed.get("fee_possible") and parsed.get("credit_fee") is not None:
        data["credit_fee"] = parsed["credit_fee"]      # явный выбор «кредитные средства +3%»
    if parsed["type"] == "saving":
        source, target = _account(conn, parsed["account_id"]), savings_account(conn, parsed)
        if not target:
            raise DraftError("Нет накопительного счёта — заведи его в приложении.")
        data["counter_account_id"] = target["id"]
        data["counter_amount"] = savings_amount(conn, parsed, source, target, when(draft)[:10])
    result, _ = operations.create(conn, data, ACTOR)
    _set(conn, draft["id"], status="confirmed", operation_id=result["operation"]["id"])
    return result


# ------------------------------------------------------------------ отмена записанного
def last_undoable(conn: sqlite3.Connection, chat_id: int) -> dict | None:
    row = common.row(conn, "SELECT d.* FROM bot_drafts d JOIN operations o ON o.id=d.operation_id "
                           "WHERE d.chat_id=? AND d.status='confirmed' AND o.deleted_at IS NULL "
                           "ORDER BY o.id DESC LIMIT 1", (chat_id,))
    return _load(row) if row else None


def undo(conn: sqlite3.Connection, draft: dict) -> dict:
    """Удалить операцию черновика и запись долга, которую создала именно она. → удалённая операция."""
    if draft["status"] != "confirmed" or not draft["operation_id"]:
        raise DraftError("Отменять нечего.")
    before = operations.get_row(conn, draft["operation_id"])
    if before["deleted_at"]:
        raise DraftError("Эта запись уже удалена.")
    event = None
    if before["debt_event_id"]:
        event = common.row(conn, "SELECT * FROM debt_events WHERE id=? AND deleted_at IS NULL",
                           (before["debt_event_id"],))
    deleted = operations.delete(conn, before["id"], ACTOR)
    if event and event["client_id"].startswith(f"op:{before['client_id']}"):
        # ядро оставляет запись долга (§5.2); «Отменить» должно вернуть и долг (findings/B1.md, B3 а)
        try:
            debts.delete_event(conn, event["id"], ACTOR)
        except ApiError:
            pass  # уже удалена
    _set(conn, draft["id"], status="cancelled")
    return deleted
