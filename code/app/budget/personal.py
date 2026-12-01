"""Личные данные пользователя, которые нужны правилам: имена, телефоны, свои карты, источники дохода, шаблоны выписок.

Счета, люди и категории — данные в базе; здесь только то, чего в базе нет. В git этого файла нет.
**Файл принадлежит бюджету, а не серверу** (docs/accounts.md §1.6): `budgets/<id>/personal.json` текущего бюджета
(contextvar `budget.scope.current_budget`). Без контекста — исключение, а не «общий файл по умолчанию»: иначе
правила с именами владельца применились бы к выписке другого человека.
Структура — `personal.example.json` рядом с этим модулем.

Без файла бюджет работает: правила по умолчанию просто не узнают конкретных людей, а категории «близкого
человека» в вопросах импорта подписаны нейтрально.
"""
from __future__ import annotations

import json
import os
from functools import lru_cache
from pathlib import Path

from budget import scope


def legacy_path() -> Path:
    """Где файл лежал до аккаунтов (один на сервер): `BUDGET_PERSONAL_FILE` или `<проект>/data/personal.json`.

    Нужен только переносу (`accounts migrate` копирует его в папку бюджета владельца) и тестам с одной базой.
    """
    explicit = os.environ.get("BUDGET_PERSONAL_FILE")
    if explicit:
        return Path(explicit)
    from .config import PROJECT_ROOT
    return PROJECT_ROOT / "data" / "personal.json"


def path() -> Path:
    return scope.require("personal.json").personal_path


@lru_cache(maxsize=64)
def _read(p: str, mtime: float) -> dict:
    return json.loads(Path(p).read_text(encoding="utf-8"))


def load() -> dict:
    p = path()
    try:
        mtime = p.stat().st_mtime
    except OSError:
        return {}
    return _read(str(p), mtime)


load.cache_clear = _read.cache_clear          # прежний интерфейс (тесты сбрасывали кэш)


def get(key: str, default=None):
    return load().get(key, default)


def section(key: str) -> dict:
    return load().get(key) or {}
