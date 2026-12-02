"""Выписка документом в бот: импорт ядра (services.imports) и вопросы по строкам кнопками (волна 6).

Файл разбирает ядро и пишет в бюджет, в котором работает владелец; бот только показывает следующий вопрос,
передаёт ответ и просит подтвердить запись. Всё синхронное: вызывается внутри db.read() / db.write().
"""
from __future__ import annotations

import sqlite3

from budget.bot import drafts, fmt, keyboards
from budget.services import imports

SUFFIXES = (".pdf", ".xls", ".xlsx")
MAX_TEXT = 3900


def counts_text(imp: dict) -> str:
    c = imp["counts"]
    head = f"Выписка: {imp['parser_label']}"
    if imp["period_from"] and imp["period_to"]:
        head += f", {fmt.day(imp['period_from'])}–{fmt.day(imp['period_to'])}"
    parts = [f"новых {c['new']}", f"склеено с твоими записями {c['merged']}", f"уже были {c['duplicate']}"]
    if c["skipped"]:
        parts.append(f"пропущено {c['skipped']}")
    return f"{head}\nСтрок: {c['total']}; " + ", ".join(parts) + "."


def view(conn: sqlite3.Connection, public_id: str, import_id: int) -> tuple[str, object]:
    """→ (текст, кнопки): следующий вопрос, а когда вопросов нет — подтверждение записи."""
    imp = imports.import_out(conn, import_id, only_questions=True)
    if imp["status"] != "parsed":
        names = {"committed": "Эта выписка уже записана.", "discarded": "Импорт отменён.",
                 "rolled_back": "Импорт откатан."}
        return f"{counts_text(imp)}\n\n{names[imp['status']]}", None
    asked = [line["question"] for line in imp["lines"] if line["question"]]
    if not asked:
        return f"{counts_text(imp)}\n\nВопросов больше нет. Записать?", keyboards.import_confirm(public_id, import_id)
    question = asked[0]
    text = f"{counts_text(imp)}\n\nОсталось вопросов: {len(asked)}\n\n{question['text']}"
    return text[:MAX_TEXT], keyboards.question(public_id, import_id, question)


def answer(conn: sqlite3.Connection, public_id: str, import_id: int, line_id: int, index: int):
    """Нажатая кнопка вопроса → ответ ядру → следующий экран."""
    imp = imports.import_out(conn, import_id, only_questions=True)
    line = next((x for x in imp["lines"] if x["line_id"] == line_id and x["question"]), None)
    if line is None:
        raise drafts.DraftError("На этот вопрос уже отвечено.")
    options = line["question"]["options"][:keyboards.MAX_OPTIONS]
    if not 0 <= index < len(options):
        raise drafts.DraftError("Такого варианта нет.")
    imports.answer(conn, import_id, [{"line_id": line_id, "choice": options[index]["code"]}], drafts.ACTOR)
    return view(conn, public_id, import_id)


def finish(conn: sqlite3.Connection, public_id: str, import_id: int, action: str) -> tuple[str, object, str]:
    """ok — записать, no — отменить, rb — откатить записанное. → (текст, кнопки, всплывающая подсказка)."""
    if action == "ok":
        result = imports.commit(conn, import_id, drafts.ACTOR)
        text = f"{counts_text(result['import'])}\n\nЗаписано: новых {result['created']}, склеено {result['merged']}."
        if result["rules_created"] or result["aliases_created"]:
            text += f"\nЗапомнил на будущее: правил {result['rules_created']}, имён {result['aliases_created']}."
        return text, keyboards.import_undo(public_id, import_id), "Записал"
    if action == "no":
        imp = imports.discard(conn, import_id, drafts.ACTOR)
        return f"{counts_text(imp)}\n\nИмпорт отменён, ничего не записано.", None, "Отменено"
    if action == "rb":
        imp = imports.rollback(conn, import_id, drafts.ACTOR)
        return f"{counts_text(imp)}\n\nИмпорт откатан: записи из этой выписки удалены.", None, "Откатил"
    raise drafts.DraftError("Неизвестная кнопка.")
