"""Фикстуры тестов бота. Базы — копии эталонной seed-базы во временной папке;
рабочая data/budget.sqlite не открывается.

Все тесты бота идут без подставного контекста бюджета (марка no_budget_scope): бот обязан сам получить его
из Hub.bot_ctx на каждый апдейт, иначе тест упадёт с NoBudgetContext — как упал бы сервер.
"""
from __future__ import annotations

import shutil
import sqlite3
from datetime import datetime
from pathlib import Path

import pytest

from bot_support import NOW, Tg, core
from budget import personal, scope, timeutil
from budget.db import Database

HERE = Path(__file__).resolve().parent


def pytest_collection_modifyitems(items):
    for item in items:
        if Path(item.fspath).resolve().parent == HERE:
            item.add_marker("no_budget_scope")


@pytest.fixture(autouse=True)
def frozen_clock():
    timeutil.set_clock(lambda: datetime.fromisoformat(NOW))
    yield
    timeutil.set_clock(None)


@pytest.fixture
def set_now():
    return lambda value: timeutil.set_clock(lambda: datetime.fromisoformat(value))


@pytest.fixture(autouse=True)
def wipe_personal_copies(tmp_path):
    yield
    shutil.rmtree(tmp_path, ignore_errors=True)


@pytest.fixture(scope="session")
def seed_path(tmp_path_factory):
    if not core.SEED.is_dir():
        pytest.skip(core.NO_SEED)
    timeutil.set_clock(lambda: datetime.fromisoformat(NOW))
    path = tmp_path_factory.mktemp("botseed") / "budget.sqlite"
    database = Database(path)
    database.init()
    # эталонная база — «бюджет владельца»: загрузка читает его personal.json («как называю в тексте»)
    loading = scope.BudgetCtx(budget_id=0, public_id="btestownerbudg", name="тест", role="system", db=database,
                              folder=path.parent, personal_file=personal.legacy_path())
    with scope.use(loading):
        core.load_seed(database)
    yield path
    shutil.rmtree(path.parent, ignore_errors=True)


@pytest.fixture
def db(seed_path, tmp_path) -> Database:
    target = tmp_path / "budget.sqlite"
    src, dst = sqlite3.connect(seed_path), sqlite3.connect(target)
    try:
        src.backup(dst)
    finally:
        src.close()
        dst.close()
    database = Database(target)
    database.init()
    return database


@pytest.fixture
def tg(db) -> Tg:
    return Tg(db)
