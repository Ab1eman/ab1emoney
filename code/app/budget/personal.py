"""Личные данные пользователя, которые нужны правилам: имена, телефоны, свои карты, источники дохода, шаблоны выписок.

Счета, люди и категории — данные в базе; здесь только то, чего в базе нет. В git этого файла нет. Файл `personal.json` лежит рядом с базой владельца: `BUDGET_PERSONAL_FILE`, иначе
`<проект>/data/personal.json` (не зависит от `BUDGET_DATA_DIR`, чтобы тесты на временной базе видели те же правила).
Структура — `personal.example.json` рядом с этим модулем.

Без файла приложение работает: перенос с нуля и правила по умолчанию просто не узнают конкретных людей,
а категории «близкого человека» в вопросах импорта подписаны нейтрально.
"""
from __future__ import annotations

import json
import os
from functools import lru_cache
from pathlib import Path


def path() -> Path:
    explicit = os.environ.get("BUDGET_PERSONAL_FILE")
    if explicit:
        return Path(explicit)
    from .config import PROJECT_ROOT
    return PROJECT_ROOT / "data" / "personal.json"


@lru_cache(maxsize=1)
def load() -> dict:
    p = path()
    if not p.is_file():
        return {}
    return json.loads(p.read_text(encoding="utf-8"))


def get(key: str, default=None):
    return load().get(key, default)


def section(key: str) -> dict:
    return load().get(key) or {}
