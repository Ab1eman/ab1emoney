"""detect(file_name, data) → ParserInfo и parse(data, info) (§8.2).

Новый формат (CSV, другой банк, скриншот) = ещё один Format в FORMATS: узнать файл по
содержимому (расширению не верим) и разобрать в StatementRow. Ещё понадобятся новые коды
parser в base.Parser, schemas.py и CHECK таблицы imports — это общие файлы, правит ядро.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from . import mbank_xls, simbank_pdf
from .accounts import resolve  # noqa: F401 — после detect: чей это счёт
from .base import ParserInfo, StatementRow, UnsupportedFile

_OLE_MAGIC = b"\xd0\xcf\x11\xe0"


@dataclass(frozen=True)
class Format:
    parser: str
    sniff: Callable[[bytes], bool]                    # быстрая проверка по первым байтам
    detect: Callable[[bytes], ParserInfo | None]
    parse: Callable[[bytes, ParserInfo], list[StatementRow]]
    label: str                                        # как показать пользователю


FORMATS: tuple[Format, ...] = (
    Format(
        parser="simbank_pdf",
        sniff=lambda data: data[:5] == b"%PDF-",
        detect=lambda data: simbank_pdf.detect_info(simbank_pdf.extract_pages(data)),
        parse=simbank_pdf.parse,
        label="Симбанк · PDF",
    ),
    Format(
        parser="mbank_xls",
        sniff=lambda data: data[:4] == _OLE_MAGIC,
        detect=lambda data: mbank_xls.detect_info(mbank_xls.read_cells(data)),
        parse=mbank_xls.parse,
        label="Мбанк · XLS",
    ),
    # CSV, другие банки, скриншот выписки — пока не реализованы
)


def detect(file_name: str, data: bytes) -> ParserInfo:
    for fmt in FORMATS:
        if fmt.sniff(data):
            info = fmt.detect(data)
            if info:
                return info
    raise UnsupportedFile("поддерживаются выписки Симбанка (PDF по карте) и Мбанка (XLS)")


def label(parser: str) -> str:
    return next((f.label for f in FORMATS if f.parser == parser), parser)


def parse(data: bytes, info: ParserInfo) -> list[StatementRow]:
    for fmt in FORMATS:
        if fmt.parser == info.parser:
            return fmt.parse(data, info)
    raise UnsupportedFile(f"нет разборщика для формата {info.parser}")
