"""Общее для парсеров и разметки: деньги, время, line_key, имена, обезличенные отправители."""
from __future__ import annotations

import hashlib
import re
from collections import Counter
from dataclasses import replace
from decimal import ROUND_HALF_EVEN, Decimal, InvalidOperation

from budget import personal

from .base import StatementRow, UnsupportedFile

TZ = "+06:00"
_SPACES = re.compile(r"[\s  ]")


class ParseError(UnsupportedFile):
    """Банк узнан, но строки не разобрались или суммы не сошлись с итогами выписки.
    Наследник UnsupportedFile: ядро не должно молча принять неполную выписку."""


def to_tyiyn(value: str | float | int) -> int:
    """'-126 080,62' / 354.4 → тыйыны (int) без float-арифметики."""
    s = _SPACES.sub("", str(value)).replace(",", ".")
    try:
        return int((Decimal(s) * 100).quantize(Decimal(1), rounding=ROUND_HALF_EVEN))
    except InvalidOperation as e:
        raise ParseError(f"не число в выписке: {value!r}") from e


def make_ts(day_iso: str, hms: str) -> str:
    return f"{day_iso}T{hms}{TZ}"


def principal(row: StatementRow) -> int:
    """Сумма без комиссии банка (−350,20 с комиссией 10,20 → −340,00)."""
    return row.amount + row.fee if row.amount < 0 else row.amount


def key_prefix(account_code: str, ts: str, amount: int, description: str) -> str:
    digest = hashlib.sha1(description.encode("utf-8")).hexdigest()[:8]
    return f"{account_code}|{ts}|{amount}|{digest}"


def with_line_keys(account_code: str, rows: list[StatementRow]) -> list[StatementRow]:
    """§8.3. В ключ идёт сумма без комиссии — так посчитан перенос (docs/fixtures/seed).
    n — порядковый номер среди одинаковых первых четырёх частей, в порядке выписки."""
    seen: Counter[str] = Counter()
    out = []
    for r in rows:
        prefix = key_prefix(account_code, r.ts, principal(r), r.description)
        seen[prefix] += 1
        out.append(replace(r, line_key=f"{prefix}|{seen[prefix]}"))
    return out


# ------------------------------------------------------------------ особые строки выписки
ENVELOPE = re.compile(r"Перевод с денежным конвертом\.\s*[+\d]*\s*/\s*(?P<name>[^/]+?)\s*/")
# решение владельца 2026-12-06: билеты MTravel то «Путешествия», то «Партнёр прочее» — категорию всегда спрашиваем,
# ни правилом, ни выученным правилом она не подставляется
ALWAYS_ASK_CATEGORY = re.compile(r"MTravel|авиабилет", re.IGNORECASE)


def envelope_name(description: str | None) -> str | None:
    """«Перевод с денежным конвертом. 996… / Арман Т. / С днём рождения!» → «Арман Т.» (кому — в середине строки)."""
    m = ENVELOPE.search(description or "")
    return m["name"] if m else None


# ------------------------------------------------------------------ имена
def norm_alias(s: str) -> str:
    """§4.4: нижний регистр, ё→е, без ударений и всего, кроме букв и цифр."""
    s = (s or "").lower().replace("ё", "е").replace("́", "")
    return " ".join(re.findall(r"[^\W_]+", s))


def _words(s: str) -> list[str]:
    s = (s or "").lower().replace("ё", "е").replace("э", "е").replace("́", "")
    return [w for w in re.split(r"[^a-zа-яәөүңі]+", s) if len(w) >= 3 and w not in ("уулу", "кызы", "пи")]


def similar(a: str, b: str) -> bool:
    """Нечёткое совпадение имён — как classify.similar: первые 4 буквы любого слова."""
    return any(x[:4] == y[:4] for x in _words(a) for y in _words(b))


# обезличенные отправители (§4.4): по имени человека не определить
_ANON_NAME = re.compile(
    r"^ElQR$|CASH IN|КЭШИН|^Перевод по номеру карты|^QR-перевод: Simbank|^Demir Bank|^\d{6}\*{4}\d{4}$",
    re.I,
)


def hidden_sender(counterparty: str) -> bool:
    """Как банк подписывает свои же переводы пользователя (скрытый отправитель) — из personal.json."""
    pattern = personal.get("hidden_sender_pattern")
    return bool(pattern) and bool(re.search(pattern, (counterparty or "").strip(), re.I))


def is_anonymous(counterparty: str, anonymous: list[str] | None = None) -> bool:
    cp = (counterparty or "").strip()
    if _ANON_NAME.search(cp) or hidden_sender(cp):
        return True
    n = norm_alias(cp)
    return any(n == norm_alias(a) for a in (anonymous or []))


def is_hidden_sender(counterparty: str, description: str) -> bool:
    """Банк скрыл отправителя (ElQR, свой же перевод, CASH IN): только такие строки сверяются с
    журналом долгов автоматически по «сумма + дата». Уже́ списка is_anonymous: номер карты или
    «Demir Bank» тоже не алиасы, но по ним спрашиваем."""
    return (bool(re.match(r"\s*ElQR\b", counterparty or "")) or hidden_sender(counterparty)
            or "CASH IN" in description)


_PERSON_SHORT = re.compile(r"^[^\W\d_][\w'’*́-]*(?:\s+[^\W\d_][\w'’́-]*){0,3}\s+[^\W\d_]\.(?:\s*[^\W\d_]\.)?$")
_PERSON_FULL = re.compile(
    r"^[А-ЯЁӘӨҮҢ][а-яёәөүң́'’-]+(?:\s+[А-ЯЁӘӨҮҢ]?[а-яёәөүң́'’-]+){1,3}(?:\s+[А-ЯЁ]{2,}-.*)?$"
)
_CARD_MASK = re.compile(r"^\d{6}\*{4}\d{4}$")
_MBANK_PERSON_DESC = re.compile(
    r"^Перевод по номеру (телефона|карты)|Получатель: Перевод по QR\.|^Перевод на карту"
)


def is_person_like(counterparty: str, description: str, statement_format: str | None) -> bool:
    """Перевод человеку (а не оплата в магазине)."""
    cp = (counterparty or "").strip()
    if statement_format == "mbank_xls":
        if _MBANK_PERSON_DESC.search(description):
            return True
    elif description.startswith("Покупка"):
        return False
    return bool(_CARD_MASK.match(cp) or _PERSON_SHORT.match(cp) or _PERSON_FULL.match(cp))
