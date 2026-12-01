"""Импорт выписок (contract.md §8) — B2. Чистый модуль: не пишет в базу. Интерфейс — base.py.

Ядро вызывает функции из budget.importer.base: detect, parse, plan_import, learn_from_correction,
seed_rules. Здесь их не переэкспортируем: имя detect занято одноимённым подмодулем.
"""
from .base import UnsupportedFile
from .common import ParseError
from .matcher import rule_matches

__all__ = ["ParseError", "UnsupportedFile", "rule_matches"]
