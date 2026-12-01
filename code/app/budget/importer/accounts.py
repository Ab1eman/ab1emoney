"""Счета пользователя и выписки: чей это файл.

В коде нет ни одного готового счёта: пользователь заводит свои. Выписку узнаём по самому счёту —
в коде, названии или «как счёт назван в выписке» стоит банк поддерживаемого формата и/или хвост карты
(«*1234»). Не получилось однозначно — спрашиваем счёт (в загрузке есть поле account_code).
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import replace

from .base import ParserInfo, UnsupportedFile

# банки поддерживаемых форматов. Порядок важен: «симбанк» содержит «мбанк», «simbank» — «mbank»
FORMAT_WORDS: tuple[tuple[str, str], ...] = (
    ("simbank_pdf", r"simbank|симбанк"),
    ("mbank_xls", r"mbank|мбанк"),
)
_TAIL = re.compile(r"[*•…]\s?(\d{4})(?!\d)")


class AccountNotFound(UnsupportedFile):
    """Файл разобрать можно, но непонятно, какого он счёта."""


def _text(account: Mapping) -> str:
    return " ".join(str(account.get(k) or "") for k in ("code", "name", "statement_label")).lower()


def statement_format(account: Mapping) -> str | None:
    """Формат выписок этого счёта, если его банк — из поддерживаемых."""
    text = _text(account)
    return next((fmt for fmt, words in FORMAT_WORDS if re.search(words, text)), None)


def card_tails(account: Mapping) -> list[str]:
    """Хвосты карт из названия и подписи в выписке: «Карта *1234» → ['1234']."""
    shown = " ".join(str(account.get(k) or "") for k in ("name", "statement_label"))
    return list(dict.fromkeys(_TAIL.findall(shown)))


def in_order(accounts: Iterable[Mapping]) -> list[Mapping]:
    """Действующие раньше архивных, дальше — как расставил пользователь."""
    return sorted(accounts, key=lambda a: (bool(a.get("is_archived")), a.get("sort") or 0, a.get("id") or 0))


def find(info: ParserInfo, accounts: Iterable[Mapping]) -> Mapping | None:
    """Единственный подходящий счёт или None."""
    rows = [a for a in in_order(accounts) if not a.get("is_archived")]
    own = [a for a in rows if statement_format(a) == info.parser]
    if info.card_tail:
        for pool in (own, rows):
            hits = [a for a in pool if info.card_tail in card_tails(a)]
            if len(hits) == 1:
                return hits[0]
        return None
    return own[0] if len(own) == 1 else None


def resolve(info: ParserInfo, accounts: Iterable[Mapping], wanted: str | None = None) -> ParserInfo:
    """ParserInfo с заполненным account_code. wanted — счёт, который выбрал пользователь."""
    rows = list(accounts)
    found = find(info, rows)
    if wanted:
        chosen = next((a for a in rows if a["code"] == wanted), None)
        if chosen is None:
            raise AccountNotFound(f"в приложении нет счёта {wanted}")
        tails = card_tails(chosen)
        if (found is not None and found["code"] != wanted) or (info.card_tail and tails and
                                                              info.card_tail not in tails):
            raise AccountNotFound("это выписка другого счёта" + (f" ({found['code']})" if found else ""))
        return replace(info, account_code=wanted)
    if found is None:
        card = f" по карте *{info.card_tail}" if info.card_tail else ""
        hint = f" или добавь «*{info.card_tail}» в его название" if info.card_tail else ""
        raise AccountNotFound(f"не понял, какого счёта эта выписка{card}: выбери счёт{hint}")
    return replace(info, account_code=found["code"])
