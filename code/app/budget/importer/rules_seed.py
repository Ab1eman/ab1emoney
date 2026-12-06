"""seed_rules(): правила из classify.py (CATS, FAMILY, NURS, свои переводы) и overrides.json → RuleDraft (§7.1 п.8).

Шаблоны скопированы из code/excel-pipeline/classify.py (модуль приложения не зависит от конвейера A).
Ручные правки читаются из overrides.json, если он лежит рядом в проекте; на сервере его может не быть.

Порядок важен: правила классификатора получают приоритеты 100, 101, 102… (первое совпадение побеждает).
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta
from pathlib import Path

from budget import personal

from . import codes as C
from .accounts import in_order, statement_format
from .base import RuleDraft
from .timewindow import WORK_HOURS

ASIA = r"^Азия|Aziya|ASIA 20|VTS ASIA"
CLASSIFY_PRIORITY = 100
OVERRIDE_PRIORITY = 20
OVERRIDES_PATH = Path(__file__).resolve().parents[3] / "excel-pipeline" / "overrides.json"

def _codes(accounts: list[dict], statement: str) -> list[str]:
    """Коды счетов пользователя, чьи выписки — этого формата (в его порядке)."""
    return [a["code"] for a in in_order(accounts) if statement_format(a) == statement]

# Имена, телефоны и написания владельца в выписках — в personal.json (вне git), см. budget/personal.py.
# полные имена людей, как их пишет overrides.json → full_name/display_name в приложении
def _not_people() -> set[str]:
    """personal.json свой у бюджета — читается при вызове, а не при импорте модуля (accounts.md §1.6)."""
    return {"Мбанк", ""} | set(personal.get("override_not_people", []))


def _people() -> dict[str, str]:
    return personal.get("override_people", {})


def _own_card_marks() -> str:
    """Начала номеров и хвосты своих карт, как их видно в выписке другого банка, — из personal.json."""
    marks = [re.escape(str(b)) for b in personal.get("own_card_bins") or []]
    marks += [re.escape(f"*{t}") for t in personal.get("own_card_tails") or []]
    return "|".join(marks)


def _own_transfer_rules(accounts: list[dict]) -> list[dict]:
    t = {"set_type": "transfer", "set_comment": None}
    own = personal.get("own_transfer_pattern")
    any_own = (r"На мою (основную|виртуальную) карту|С моей (основной|виртуальной) карты"
               + (f"|{own}" if own else ""))
    rules = [dict(t, field="any", pattern=any_own)]
    marks, phone = _own_card_marks(), personal.get("own_phone")
    for code in _codes(accounts, "mbank_xls"):
        to_own = dict(t, field="description", account_code=code)
        if marks:
            rules.append(dict(to_own, pattern=rf"Перевод на карту Visa\. ({marks})"))
        rules.append(dict(to_own, pattern=r"CASH IN ДОСКРЕДО"))
        if phone:
            rules.append(dict(to_own, pattern=rf"Перевод по QR\. {phone}/{phone}/Simbank"))
    hidden = personal.get("hidden_sender_pattern")
    if hidden:
        rules += [dict(t, field="counterparty", account_code=a, pattern=hidden)
                  for a in _codes(accounts, "simbank_pdf")]
    return rules


def _special_rules(accounts: list[dict]) -> list[dict]:
    """То же, что `_special_rules_core`, и в конце — подарки конвертом (после семьи и близкого человека)."""
    gift = dict(field="any", pattern=r"Перевод с денежным конвертом", direction="out", set_type="expense",
                set_category_code=C.TREATS, set_comment="подарок на день рождения (перевод с денежным конвертом)")
    incoming = dict(gift, direction="in", set_type="inflow", set_category_code=None,
                    set_comment="подарок (перевод с денежным конвертом)")
    return [*_special_rules_core(accounts), gift, incoming]


def _special_rules_core(accounts: list[dict]) -> list[dict]:
    """Порядок как в classify.py: свои переводы → обезличенные → наличные → доходы → долги → семья → близкий человек."""
    inflow = {"set_type": "inflow", "set_comment": "отправитель в выписке не виден", "direction": "in"}
    hidden = personal.get("hidden_sender_pattern")
    simbank = _codes(accounts, "simbank_pdf")
    rules = [dict(inflow, field="counterparty", account_code=a, pattern=hidden)
             for a in _codes(accounts, "mbank_xls")] if hidden else []
    rules += [dict(inflow, field="counterparty", account_code=a, pattern=r"^\s*ElQR\s*$") for a in simbank]
    rules += [
        # свой накопительный счёт (перевод туда = «Отложил») — из personal.json
        *(dict(rule) for rule in personal.get("saving_rules") or []),
        dict(field="description", pattern=r"CASH IN", set_type="transfer", set_comment="пополнение наличными"),
        dict(field="any", pattern=r"KRGZATM|ATM", set_type="expense", set_category_code=C.CASH,
             set_comment="снятие наличных"),
        # свои источники дохода (какие поступления — зарплата и т.п.) — из personal.json
        *(dict(rule) for rule in personal.get("income_rules") or []),
        dict(field="description", pattern=r"КЭШИН", set_type="transfer", set_comment="входящий QR из другого банка"),
        dict(field="description", pattern=r"Автосписание плановой суммы по кредиту|Погашение по кредиту",
             set_type="my_debt", set_comment="кредит Мбанк: платёж"),
        dict(field="any", pattern=r"OJSC Dos-Credobank|Dos-Credobank", set_type="transfer",
             set_comment="вероятно погашение кредитки Симбанк"),
    ]
    parents = personal.get("parents_pattern")
    if parents:
        rules += [
            dict(field="any", pattern=parents, direction="out", set_type="expense", set_category_code=C.PARENTS),
            dict(field="any", pattern=parents, direction="in", set_type="income", set_category_code="income.family"),
        ]
    partner = personal.section("partner")
    name = partner.get("full_name")
    if not name:
        return rules
    if partner.get("rent_pattern"):
        rules.append(dict(field="any", pattern=partner["rent_pattern"], set_type="expense",
                          set_category_code=C.PARTNER_RENT, set_person_full_name=name))
    if partner.get("other_pattern"):
        rules.append(dict(field="any", pattern=partner["other_pattern"], set_type="expense",
                          set_category_code=C.PARTNER_OTHER, set_person_full_name=name))
    # правило владельца: любой перевод на российскую карту 2200… — близкому человеку (группа partner).
    # Мбанк пишет номер целиком в описании, Симбанк показывает маску вместо имени.
    to_russian_card = dict(direction="out", set_type="expense", set_category_code=C.PARTNER_OTHER,
                           set_person_full_name=name, set_comment=partner.get("russian_card_comment"))
    rules.append(dict(to_russian_card, field="description", pattern=r"Перевод по номеру карты\. 2200"))
    rules += [dict(to_russian_card, field="counterparty", account_code=a, pattern=r"^2200\d{2}\*{4}\d{4}$")
              for a in simbank]
    return rules


# (категория, шаблон, комментарий) — тот же порядок, что RULES в classify.py
MERCHANTS: list[tuple[str, str, str | None]] = [
    ("transport.bus", r"Возврат после корректировки платежа", "возврат после корректировки платежа (Тулпар)"),
    ("transport.bus", r"TULPAR|Тулпар|^QR \d+$|^\d{2,4}\s*\|\|", None),
    ("transport.taxi", r"ПАРКОВКА", "парковка"),
    ("transport.taxi", r"WB Taxi|YANDEX\.GO|Yandex Go", None),
    ("gov.ip_tax", r"Госуслуги|Оплата налогов|Электронный полис", None),
    (C.CAFE, r"Mubarak|Мубарак", None),
    (C.GROCERIES, r"Гипермаркет|GIPERMARKET|SPAR|GLOBUS|Globus|^Азия|Aziya|ASIA 20|VTS ASIA|Достор|НЕМАН|magazin"
                  r"|Алма Весна|Kontinental|Сетниязов|СЕТНИЯЗОВ|Setniyazov|Муллахунова|Народный|Фрунзе|BAYTIK", None),
    (C.COFFEE, r"Куликов|KULIKOV|Capito|Чайный|MСafe|MCafe|Vending|Kofe|Coffee|Konditoriya", None),
    (C.CAFE, r"STOLOVAIA|Столовая|OASIS|Оазис|Вок Лагман|Ozbechka|BEGEMOT|Бегемот|Landzhou|Elime|gorkogo|Finik"
             r"|Яндекс Доставка|YANDEX EDA|DARABOS|Насиза|Лагман|Жети Даам|Бургер|Pizza|ТРЦ|KFC", None),
    ("subs.claude", r"ANTHROPIC", None),
    (C.GOOGLE_ONE, r"Google One|Google G1", None),
    ("subs.other", r"Google|Hetzner|hetzner|CLOUDFLARE|OpenAI|GitHub|Apple", None),
    ("fun.club", r"ESC ARENA|CyberSpace", None),
    ("fun.games", r"STEAM|Steam|Dota", None),
    ("fun.other", r"3DI2|ESIMO", None),
    ("comm.mobile", r"Beeline|^O!|MegaCom|Megacom", None),
    (C.DOCTORS, r"Medcenter|Нова-Мед|Медцентр|клиник|Клиник", "медцентр"),
    ("health.pharmacy", r"Аптека|Pharm|ФМ Ак-Эмир|FM POLITEKH|Аптек", None),
    ("gov.other", r"Госуслуги|налог|полис|IMEI|Кредитное бюро|Ишеним", None),
    ("shop.tech", r"DNS", None),
    ("shop.clothes", r"ZIELINSKI", None),
    (C.SHOP_OTHER, r"TAOBAO|Wildberries|Ozon", None),
    ("edu.courses", r"SHkolaBilimkana|Bilimkana", None),
    ("bank.service", r"годовое обс|РЕГУЛЯРНЫЙ ПЛАТЕЖ", None),
    (C.OTHER, r"Твой Заряд|Tvoyzaryad|Optima Bank|Silkway|Tikhiy Zamok|Начисление для оплаты|СИСТЕМ О\. Т", None),
]


def classify_rules(accounts: list[dict] = ()) -> list[RuleDraft]:
    """accounts — счета пользователя ({code, name, …}): по ним расставляются правила про выписки."""
    specs = _own_transfer_rules(list(accounts)) + _special_rules(list(accounts))
    # Dota+ $5 через Steam распознаётся по сумме — раньше общего правила «Игры»
    specs.append(dict(field="any", pattern=r"STEAM|Steam", direction="out", amount_min=42_500, amount_max=44_500,
                      set_type="expense", set_category_code="subs.dota",
                      set_comment="Dota+ $5 через Steam (по сумме)"))
    # правило владельца: «Азия» в рабочее время — перекус на работе; в остальное время ниже сработает «Продукты»
    specs.append(dict(field="any", pattern=WORK_HOURS.marker() + ASIA, set_type="expense",
                      set_category_code=C.COFFEE,
                      set_comment="«Азия» в рабочее время (пн–пт 9–19) — перекус на работе"))
    specs += [dict(field="any", pattern=p, set_type="expense", set_category_code=code, set_comment=note)
              for code, p, note in MERCHANTS]
    return [RuleDraft(priority=CLASSIFY_PRIORITY + i, origin="classify", **s) for i, s in enumerate(specs)]


def _ts(value: str, extra_seconds: int = 0) -> str:
    dt = datetime.strptime(value, "%Y-%m-%d %H:%M") + timedelta(seconds=extra_seconds)
    return dt.strftime("%Y-%m-%dT%H:%M:%S+06:00")


def override_rules(path: Path = OVERRIDES_PATH) -> list[RuleDraft]:
    """Ручные правки A с окном времени. Совпадение — по контрагенту, как в classify.py."""
    if not path.is_file():
        return []
    out = []
    names, not_people = C.by_name(), _not_people()
    for o in json.loads(path.read_text(encoding="utf-8")):
        set_type = C.TYPE_BY_NAME.get(o["type"])
        person = o.get("person", "")
        out.append(RuleDraft(
            priority=OVERRIDE_PRIORITY,
            origin="override",
            field="counterparty",
            pattern=o["name"],
            ts_from=_ts(o["from"]),
            ts_to=_ts(o["to"], 59),
            set_type=set_type,
            set_category_code=names.get((o.get("grp", ""), o.get("cat", ""))),
            set_person_full_name=None if person in not_people else _people().get(person, person),
            set_comment=o.get("note") or None,
        ))
    return out


def seed_rules(accounts: list[dict] = ()) -> list[RuleDraft]:
    return override_rules() + classify_rules(accounts)
