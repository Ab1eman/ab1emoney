"""Общие помощники сервисов: поиск, 404, проверка version, обновление, audit_log."""
from __future__ import annotations

import json
import sqlite3
from typing import Any, Callable, Iterable

from budget import scope, timeutil
from budget.errors import ApiError, ErrorCode

ENTITY_RU = {
    "operation": "операции", "person": "человека", "account": "счёта", "category": "категории",
    "template": "шаблона", "debt_event": "записи долга", "promise": "обещания",
    "obligation": "обязательного платежа", "expected_income": "ожидаемого дохода", "purchase": "покупки",
    "limit": "лимита", "rule": "правила", "import": "импорта", "alias": "алиаса", "backup": "копии",
    "photo": "фото", "category_group": "группы", "rate": "ручного курса", "income_plan": "повторяющегося дохода",
    "merchant": "места", "merchant_alias": "написания места", "share_link": "ссылки", "goal": "цели",
    "shared_space": "общего раздела", "shared_expense": "общей траты",
}


def rows(conn: sqlite3.Connection, sql: str, params: Iterable | dict = ()) -> list[dict]:
    return [dict(r) for r in conn.execute(sql, params)]


def row(conn: sqlite3.Connection, sql: str, params: Iterable | dict = ()) -> dict | None:
    r = conn.execute(sql, params).fetchone()
    return dict(r) if r else None


def scalar(conn: sqlite3.Connection, sql: str, params: Iterable | dict = ()) -> Any:
    r = conn.execute(sql, params).fetchone()
    return r[0] if r else None


def not_found(entity: str, ident: Any) -> ApiError:
    return ApiError(ErrorCode.NOT_FOUND, f"Нет такой записи: не нашёл {ENTITY_RU.get(entity, entity)}.",
                    {"entity": entity, "id": ident})


def invalid(fields: dict[str, str], message: str = "Проверь поля.") -> ApiError:
    return ApiError(ErrorCode.VALIDATION_ERROR, message, {"fields": fields})


def get_or_404(conn: sqlite3.Connection, table: str, ident: int, entity: str) -> dict:
    r = row(conn, f"SELECT * FROM {table} WHERE id = ?", (ident,))  # noqa: S608 — table только из кода
    if not r:
        raise not_found(entity, ident)
    return r


def require_ref(conn: sqlite3.Connection, table: str, ident: int | None, field: str) -> dict | None:
    """Ссылка в теле запроса: объект должен существовать, иначе 422 по полю."""
    if ident is None:
        return None
    r = row(conn, f"SELECT * FROM {table} WHERE id = ?", (ident,))  # noqa: S608
    if not r:
        raise invalid({field: "нет такого объекта"})
    return r


def _same(current: Any, wanted: Any) -> bool:
    return current == (int(wanted) if isinstance(wanted, bool) else wanted)


def check_version(current: dict, version: int, as_out: Callable[[], dict], changes: dict | None = None,
                  flags: Iterable[str] = ()) -> bool:
    """Защита от затирания чужой правки. → True: менять нечего, отдай объект как есть.

    Со старой version конфликта нет в двух безопасных случаях:
    * всё, что просят, уже так (повторная отправка того же из офлайн-очереди);
    * меняются только переключатели flags («учитывать в прогнозе»): это «поставь вот так»,
      выигрывает последнее нажатие. Без этого второе быстрое нажатие давало 409 и застревало в очереди.
    """
    if current["version"] == version:
        return False
    if changes is not None:
        if all(k in current and _same(current[k], v) for k, v in changes.items()):
            return True
        if changes and set(changes) <= set(flags) and all(v is not None for v in changes.values()):
            return False
    raise ApiError(ErrorCode.VERSION_CONFLICT, "Это уже изменили на другом устройстве.", {"current": as_out()})


def insert(conn: sqlite3.Connection, table: str, data: dict) -> int:
    cols = ", ".join(data)
    marks = ", ".join("?" * len(data))
    cur = conn.execute(f"INSERT INTO {table} ({cols}) VALUES ({marks})", list(data.values()))  # noqa: S608
    return cur.lastrowid


def update(conn: sqlite3.Connection, table: str, ident: int, data: dict, *, bump_version: bool = False,
           touch: bool = False, key: str = "id") -> None:
    data = dict(data)
    if touch:
        data["updated_at"] = timeutil.now_ts()
    sets = [f"{k} = ?" for k in data]
    if bump_version:
        sets.append("version = version + 1")
    if not sets:
        return
    conn.execute(f"UPDATE {table} SET {', '.join(sets)} WHERE {key} = ?",  # noqa: S608
                 [*data.values(), ident])


def diff_of(before: dict, changes: dict) -> dict:
    return {k: [before.get(k), v] for k, v in changes.items() if before.get(k) != v}


def audit(conn: sqlite3.Connection, actor: str, entity: str, ident: int, action: str, diff: dict | None = None) -> None:
    """actor — канал (web/miniapp/bot/…), user_id — человек из контекста бюджета (accounts.md §3.4).

    Вне контекста — исключение: запись без бюджета значит, что код пишет не туда (scope.NoBudgetContext).
    """
    user_id = scope.require("audit_log").user_id
    conn.execute("INSERT INTO audit_log (ts, actor, entity, entity_id, action, diff, user_id) VALUES (?,?,?,?,?,?,?)",
                 (timeutil.now_ts(), actor, entity, ident, action,
                  None if diff is None else json.dumps(diff, ensure_ascii=False), user_id))
