"""Коды категорий, на которые опирается импорт (дерево v1 + добавки мозга 2026-12-01).

Коды добавок совпадают с теми, что ядро внесло в seed. Если кода нет в
ImportContext.category_ids, категория остаётся пустой.
"""
TRAVEL = "travel.trips"            # Путешествия → Билеты и поездки
DOCTORS = "health.doctors"         # Здоровье и уход → Врачи и медцентры
UNSORTED = "other.unsorted"        # Прочее → Не разобрано

TREATS = "food.treats"
CAFE = "food.cafe"
COFFEE = "food.coffee"
GROCERIES = "food.groceries"
BUS = "transport.bus"
TAXI = "transport.taxi"
PARTNER_RENT = "partner.rent"
PARTNER_OTHER = "partner.other"
PARENTS = "family.parents"
SHOP_OTHER = "shop.other"
OTHER = "other.other"
CASH = "other.cash"
INCOME_OTHER = "income.other"
GOOGLE_ONE = "subs.google"         # ответ владельца A-10

# названия A (лист «Справочник» книги, operations_v1.json) → код приложения
BY_NAME: dict[tuple[str, str], str] = {
    ("Еда", "Кафе и рестораны"): CAFE,
    ("Еда", "Кофе и перекусы"): COFFEE,
    ("Еда", "Продукты"): GROCERIES,
    ("Еда", "Угощения и переводы друзьям"): TREATS,
    ("Транспорт", "Автобус"): BUS,
    ("Транспорт", "Такси"): TAXI,
    ("Семья", "Родители и дом"): PARENTS,
    ("Подписки и сервисы", "Claude"): "subs.claude",
    ("Подписки и сервисы", "Dota+"): "subs.dota",
    ("Подписки и сервисы", "Google One"): GOOGLE_ONE,
    ("Подписки и сервисы", "Прочие сервисы"): "subs.other",
    ("Развлечения", "Игры"): "fun.games",
    ("Развлечения", "Компьютерный клуб"): "fun.club",
    ("Развлечения", "Прочие развлечения"): "fun.other",
    ("Путешествия", "Билеты и поездки"): TRAVEL,
    ("Покупки", "Техника"): "shop.tech",
    ("Покупки", "Одежда и парфюм"): "shop.clothes",
    ("Покупки", "Прочие покупки"): SHOP_OTHER,
    ("Здоровье и уход", "Аптека"): "health.pharmacy",
    ("Здоровье и уход", "Уход за собой"): "health.care",
    ("Здоровье и уход", "Врачи и медцентры"): DOCTORS,
    ("Связь", "Мобильная связь"): "comm.mobile",
    ("ИП и госплатежи", "Налоги и полис ИП"): "gov.ip_tax",
    ("ИП и госплатежи", "Госуслуги и прочее"): "gov.other",
    ("Банк", "Комиссия 3% за переводы"): "bank.fee3",
    ("Банк", "Обслуживание"): "bank.service",
    ("Обучение", "Обучение"): "edu.courses",
    ("Прочее", "Наличные"): CASH,
    ("Прочее", "Прочее"): OTHER,
    ("Прочее", "Не разобрано"): UNSORTED,
}


def _partner_names() -> dict[tuple[str, str], str]:
    """Группа «близкого человека» в книге A названа по имени — названия в personal.json (вне git)."""
    from budget import personal
    p = personal.section("partner")
    group = p.get("excel_group")
    if not group:
        return {}
    return {(group, p[k]): code for k, code in (("excel_rent", PARTNER_RENT), ("excel_other", PARTNER_OTHER)) if p.get(k)}


def by_name() -> dict[tuple[str, str], str]:
    """BY_NAME + названия группы «близкого человека» из personal.json текущего бюджета (§1.6: не при импорте модуля)."""
    return {**BY_NAME, **_partner_names()}

# названия типов A → коды OpType
TYPE_BY_NAME: dict[str, str] = {
    "Расход": "expense",
    "Доход": "income",
    "Перевод между своими": "transfer",
    "Займ выдан": "loan_out",
    "Возврат займа": "loan_back",
    "Мой долг": "my_debt",
    "За другого": "for_other",
    "Поступление от людей": "inflow",
    "Отложил": "saving",
}
