"""Инлайн-кнопки. callback_data ≤ 64 байт и всегда с бюджетом (id объектов в разных бюджетах совпадают):
'd:<public_id>:<draft_id>:<действие>[:<id>]', 'p:<public_id>:<person_id>:card|rem', 'b:<public_id>'.
"""
from __future__ import annotations

import sqlite3

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, MenuButtonWebApp, WebAppInfo

from budget import scope
from budget.bot import drafts


def _b(text: str, data: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, callback_data=data)


def _grid(buttons: list[InlineKeyboardButton], columns: int = 2) -> list[list[InlineKeyboardButton]]:
    return [buttons[i:i + columns] for i in range(0, len(buttons), columns)]


def _markup(rows: list[list[InlineKeyboardButton]]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _prefix(draft_id: int, public_id: str | None = None) -> str:
    """Кнопки черновика строятся внутри контекста бюджета (Hub.run_in) — бюджет берём из него."""
    return f"d:{public_id or scope.require('кнопки черновика').public_id}:{draft_id}"


def main(conn: sqlite3.Connection, draft: dict) -> InlineKeyboardMarkup:
    """Карточка черновика. Если чего-то не хватает — сразу кнопки с ответами вместо «Сохранить»."""
    ident, parsed = draft["id"], draft["parsed"]
    pre = _prefix(ident)
    need = drafts.missing(parsed)
    first = need[0] if need else None
    cancel = _b("✗ Отмена", f"{pre}:no")
    if first in ("amount", "bad_date"):
        return _markup([[cancel]])
    rows: list[list[InlineKeyboardButton]] = []
    if first == "type":
        rows.append([_b("Мне вернули", f"{pre}:typ:lb"), _b("Я вернул долг", f"{pre}:typ:md")])
    elif first == "person_id" and parsed.get("new_person"):
        # T5-4: такого человека нет — по умолчанию предлагаем завести, а не подсовываем посторонних
        rows.append([_b(f"Новый: {parsed['new_person']}"[:60], f"{pre}:newp")])
        rows.append([_b("Другой человек…", f"{pre}:ppls")])
    elif first == "person_id":
        rows += _grid([_b(p["display_name"], f"{pre}:ppl:{p['id']}") for p in drafts.person_choices(conn, parsed)])
    elif first == "account_id":
        rows += _grid([_b(a["name"], f"{pre}:acc:{a['id']}") for a in drafts.account_choices(conn, parsed)])
    elif first == "category_id" or (not first and parsed["confidence"] < 0.7
                                    and parsed["type"] in ("expense", "income")):
        rows += _grid([_b(("✓ " if c["id"] == parsed["category_id"] else "") + c["name"], f"{pre}:cat:{c['id']}")
                       for c in drafts.category_suggestions(conn, parsed)])
        if first:
            rows.append([_b("Другая…", f"{pre}:grps")])
    if not need:
        rows.append([_b("✓ Сохранить", f"{pre}:ok")])
    edits = []
    if parsed["type"] in ("expense", "income"):
        edits.append(_b("Категория…", f"{pre}:cats"))
    edits.append(_b("Счёт…", f"{pre}:accs"))
    if parsed["person_candidates"] or (parsed["type"] in drafts.CAN_HAVE_PERSON and parsed["person_id"]):
        edits.append(_b("Человек…", f"{pre}:ppls"))
    rows.append(edits)
    if parsed.get("fee_possible") and parsed["amount"] is not None:
        # переключатель «кредитные средства +3%» (п. 18): нажатие меняет выбор и запоминается
        on = bool(parsed["fee"])
        rows.append([_b("Кредитные средства: выключить" if on else "Кредитные средства: включить",
                        f"{pre}:fee:{0 if on else 1}")])
    rows.append([cancel])
    return _markup(rows)


def categories(conn: sqlite3.Connection, draft: dict) -> InlineKeyboardMarkup:
    pre = _prefix(draft["id"])
    rows = _grid([_b(c["name"], f"{pre}:cat:{c['id']}")
                  for c in drafts.category_suggestions(conn, draft["parsed"])])
    rows.append([_b("Другая…", f"{pre}:grps"), _b("← Назад", f"{pre}:back")])
    return _markup(rows)


def groups(conn: sqlite3.Connection, draft: dict) -> InlineKeyboardMarkup:
    pre = _prefix(draft["id"])
    rows = _grid([_b(g["name"], f"{pre}:grp:{g['id']}") for g in drafts.category_groups(conn, draft["parsed"])])
    rows.append([_b("← Назад", f"{pre}:back")])
    return _markup(rows)


def group(conn: sqlite3.Connection, draft: dict, group_id: int) -> InlineKeyboardMarkup:
    pre = _prefix(draft["id"])
    rows = _grid([_b(c["name"], f"{pre}:cat:{c['id']}") for c in drafts.group_categories(conn, group_id)])
    rows.append([_b("← Группы", f"{pre}:grps")])
    return _markup(rows)


def accounts(conn: sqlite3.Connection, draft: dict) -> InlineKeyboardMarkup:
    pre = _prefix(draft["id"])
    rows = _grid([_b(a["name"], f"{pre}:acc:{a['id']}") for a in drafts.account_choices(conn, draft["parsed"])])
    rows.append([_b("← Назад", f"{pre}:back")])
    return _markup(rows)


def persons(conn: sqlite3.Connection, draft: dict) -> InlineKeyboardMarkup:
    pre = _prefix(draft["id"])
    rows = _grid([_b(p["display_name"], f"{pre}:ppl:{p['id']}")
                  for p in drafts.person_choices(conn, draft["parsed"])])
    rows.append([_b("← Назад", f"{pre}:back")])
    return _markup(rows)


def undo(public_id: str, draft_id: int) -> InlineKeyboardMarkup:
    return _markup([[_b("↩ Отменить", f"{_prefix(draft_id, public_id)}:undo")]])


def remind(public_id: str, person_id: int) -> InlineKeyboardMarkup:
    return _markup([[_b("Напомнить (текст)", f"p:{public_id}:{person_id}:rem")]])


def people(public_id: str, found: list[dict]) -> InlineKeyboardMarkup:
    return _markup(_grid([_b(p["display_name"], f"p:{public_id}:{p['id']}:card") for p in found[:10]]))


MAX_OPTIONS = 8


def question(public_id: str, import_id: int, asked: dict) -> InlineKeyboardMarkup:
    """Вопрос по строке выписки: вариант ядра на кнопку, в данных — только номер варианта."""
    base = f"{public_id}:{import_id}"
    rows = [[_b(option["label"][:60], f"q:{base}:{asked['line_id']}:{i}")]
            for i, option in enumerate(asked["options"][:MAX_OPTIONS])]
    rows.append([_b("✗ Отменить импорт", f"i:{base}:no")])
    return _markup(rows)


REMINDER_OK = {"pr": "Вернул", "in": "Пришло"}


def reminder(public_id: str, code: str, ident: int) -> InlineKeyboardMarkup:
    """Напоминание: code pr — обещание должника, in — ожидаемый доход."""
    base = f"n:{public_id}:{code}:{ident}"
    return _markup([[_b(REMINDER_OK[code], f"{base}:ok"), _b("Отложить на завтра", f"{base}:zz")]])


def pay_claim(public_id: str, ident: int) -> InlineKeyboardMarkup:
    """«Я перевёл» со страницы должника: деньги пришли?"""
    return _markup([[_b("Да, пришли", f"c:{public_id}:{ident}:ok"), _b("Нет", f"c:{public_id}:{ident}:no")]])


def repeat(public_id: str, items: list[tuple[int, str]]) -> InlineKeyboardMarkup:
    """«Как вчера»: по кнопке на привычную трату; в данных — номер из запомненного предложения."""
    return _markup([[_b(label[:60], f"y:{public_id}:{n}")] for n, label in items[:10]])


def import_confirm(public_id: str, import_id: int) -> InlineKeyboardMarkup:
    base = f"i:{public_id}:{import_id}"
    return _markup([[_b("✓ Записать", f"{base}:ok")], [_b("✗ Отменить", f"{base}:no")]])


def import_undo(public_id: str, import_id: int) -> InlineKeyboardMarkup:
    return _markup([[_b("↩ Откатить импорт", f"i:{public_id}:{import_id}:rb")]])


def budgets(items: list[dict], active: str | None) -> InlineKeyboardMarkup:
    """/budget: по кнопке на бюджет, активный отмечен."""
    return _markup([[_b(("✓ " if b["id"] == active else "") + b["label"], f"b:{b['id']}")] for b in items[:40]])


MENU_TEXT = "Абли Мани"


def _https(url: str) -> bool:
    return url.lower().startswith("https://")


def menu_button(url: str) -> MenuButtonWebApp | None:
    """Кнопка меню слева от поля ввода: открывает Mini App с initData."""
    return MenuButtonWebApp(text=MENU_TEXT, web_app=WebAppInfo(url=url)) if _https(url) else None


def webapp(url: str) -> InlineKeyboardMarkup | None:
    """Кнопка Mini App. Telegram принимает только https; без адреса кнопки нет.

    Только inline web_app: url-кнопка открывает обычный браузер, а кнопка нижней клавиатуры не передаёт initData.
    """
    if not _https(url):
        return None
    return _markup([[InlineKeyboardButton(text="Открыть Ab1emoney", web_app=WebAppInfo(url=url))]])
