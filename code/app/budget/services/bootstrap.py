"""Первый запуск на пустой базе (п. 26): категории по умолчанию, счёт «Наличные», правила мест.

Здесь только общее: ни имён людей, ни работодателей, ни подписок конкретного человека. Коды категорий — те,
на которые ссылается код (быстрый ввод, комиссия 3%, импорт); чего в этом дереве нет, код пропускает.
Срабатывает только на совсем пустой базе: в базу с данными ничего не добавляет.
"""
from __future__ import annotations

import json
import logging
import sqlite3

from budget import timeutil
from budget.services import common, places

log = logging.getLogger("budget.api")

# (код, название, вид, цвет, значок, [(код, название, подсказка)])
TREE = (
    ("food", "Еда", "expense", "#E07A5F", "🍽", [
        ("food.cafe", "Кафе и рестораны", "столовые, доставка"),
        ("food.coffee", "Кофе и перекусы", "кофейни, вендинг"),
        ("food.groceries", "Продукты", "магазины и супермаркеты"),
        ("food.treats", "Угощения и переводы друзьям", "мелкие переводы людям без возврата")]),
    ("transport", "Транспорт", "expense", "#3D85C6", "🚌", [
        ("transport.bus", "Автобус", None), ("transport.taxi", "Такси", None)]),
    ("family", "Семья", "expense", "#6AA84F", "👪", [("family.parents", "Родители и дом", None)]),
    ("subs", "Подписки и сервисы", "expense", "#8E7CC3", "🔁", [("subs.other", "Подписки и сервисы", None)]),
    ("fun", "Развлечения", "expense", "#F1C232", "🎮", [
        ("fun.games", "Игры", None), ("fun.club", "Компьютерный клуб", None),
        ("fun.other", "Прочие развлечения", None)]),
    ("shop", "Покупки", "expense", "#E69138", "🛍", [
        ("shop.tech", "Техника", None), ("shop.clothes", "Одежда и парфюм", None),
        ("shop.other", "Прочие покупки", None)]),
    ("health", "Здоровье и уход", "expense", "#45818E", "💊", [
        ("health.pharmacy", "Аптека", None), ("health.doctors", "Врачи и медцентры", None),
        ("health.care", "Уход за собой", None)]),
    ("comm", "Связь", "expense", "#999999", "📱", [("comm.mobile", "Мобильная связь", None)]),
    ("gov", "Налоги и госплатежи", "expense", "#A61C00", "🏛", [
        ("gov.ip_tax", "Налоги", None), ("gov.other", "Госуслуги и прочее", None)]),
    ("bank", "Банк", "expense", "#666666", "🏦", [
        ("bank.fee3", "Комиссия 3% за переводы", "перевод кредитных средств"),
        ("bank.service", "Обслуживание", None)]),
    ("edu", "Обучение", "expense", "#0B5394", "🎓", [("edu.courses", "Обучение", None)]),
    ("travel", "Путешествия", "expense", "#16A085", "✈", [("travel.trips", "Билеты и поездки", None)]),
    ("other", "Прочее", "expense", "#B7B7B7", "•", [
        ("other.cash", "Наличные", "снятие в банкомате"), ("other.other", "Прочее", None),
        ("other.unsorted", "Не разобрано", "потом разобрать")]),
    ("income", "Доходы", "income", "#38761D", "💰", [
        ("income.salary", "Зарплата", None), ("income.micro", "Подработки", None),
        ("income.family", "От семьи", None), ("income.interest", "Проценты банка", None),
        ("income.other", "Прочие доходы", None)]),
)
NOT_IN_AVERAGE = {"gov.ip_tax"}


def is_blank(conn: sqlite3.Connection) -> bool:
    return not any(common.scalar(conn, f"SELECT 1 FROM {table} LIMIT 1")    # noqa: S608 — имена из кода
                   for table in ("category_groups", "categories", "accounts", "operations", "people"))


def create_defaults(conn: sqlite3.Connection) -> None:
    order = 0
    for sort, (code, name, kind, color, icon, children) in enumerate(TREE, 1):
        group_id = common.insert(conn, "category_groups", {
            "code": code, "name": name, "kind": kind, "in_avg": 1, "color": color, "icon": icon, "sort": sort})
        for child, child_name, hint in children:
            order += 1
            common.insert(conn, "categories", {"group_id": group_id, "code": child, "name": child_name,
                                               "hint": hint, "in_avg": int(child not in NOT_IN_AVERAGE),
                                               "sort": order})
    now = timeutil.now_ts()
    common.insert(conn, "accounts", {"code": "cash", "name": "Наличные", "kind": "cash", "currency": "KGS",
                                     "sort": 1, "created_at": now, "updated_at": now,
                                     # начальные «как называю в тексте»; пользователь меняет в настройках счёта
                                     "text_aliases": json.dumps(["нал", "наличка", "наличные", "кэш"],
                                                                ensure_ascii=False)})
    places.seed(conn)


def ensure_defaults(db) -> bool:
    """→ True, если база была пустой и теперь в ней есть с чего начать."""
    with db.write() as conn:
        if not is_blank(conn):
            return False
        create_defaults(conn)
    log.info("пустая база: созданы категории по умолчанию и счёт «Наличные»")
    return True


def setup_state(conn: sqlite3.Connection, has_token: bool) -> dict:
    """MetaOut.setup. Мастер нужен, пока человек не задал остатки и ничего не записал."""
    accounts = bool(common.scalar(conn, "SELECT 1 FROM account_snapshots LIMIT 1")
                    or common.scalar(conn, "SELECT 1 FROM operations LIMIT 1"))
    rate = bool(common.scalar(conn, "SELECT 1 FROM rates WHERE active=1 LIMIT 1"))
    return {"needed": not accounts, "accounts": accounts, "bot": has_token, "rate": rate}
