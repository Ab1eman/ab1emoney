"""Фикстуры тестов ядра. data/budget.sqlite не трогаются — всё в tmp_path."""
from __future__ import annotations

import json
import re
import shutil
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from budget import timeutil
from budget.api.app import create_app
from budget.config import DEFAULT_BOOK, PROJECT_ROOT, Config
from budget.db import Database
from budget.services import accounts as account_service, categories as category_service, places

DOCS = PROJECT_ROOT / "docs"
SEED = DOCS / "fixtures" / "seed"
GOLDEN = DOCS / "fixtures" / "api"
EXAMPLES = DOCS / "examples"
NOW = "2026-12-01T09:00:00+06:00"
try:                                        # разовый перенос и правки есть только на компьютере владельца
    from budget.migrate import initial, wave4
except ImportError:
    initial = wave4 = None
HAVE_REAL_DATA = initial is not None and DEFAULT_BOOK.is_file() and initial.FIXTURE.is_file()
needs_real_data = pytest.mark.skipif(not HAVE_REAL_DATA, reason="нет книги или фикстуры операций (личные данные)")
# seed, моки и примеры собраны из настоящих данных и в git не входят: в чистом клоне такие тесты пропускаются
NO_SEED = "нет docs/fixtures/seed (личные данные владельца, не в git)"
NO_EXAMPLES = "нет docs/examples (из настоящих данных, не в git)"


def load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.fixture(autouse=True)
def frozen_clock():
    """Эталоны посчитаны на «сегодня» = 01.12.2026 09:00."""
    timeutil.set_clock(lambda: datetime.fromisoformat(NOW))
    yield
    timeutil.set_clock(None)


@pytest.fixture(autouse=True)
def wipe_personal_copies(tmp_path):
    """Тестовые базы сделаны из настоящих данных: личное не должно оставаться во временной папке системы."""
    yield
    shutil.rmtree(tmp_path, ignore_errors=True)


@pytest.fixture
def set_now():
    return lambda value: timeutil.set_clock(lambda: datetime.fromisoformat(value))


def owner_scope():
    """«Бюджет владельца» вне API: audit() и personal.json требуют контекст (то же, что tests/conftest.py)."""
    from budget import personal, scope

    return scope.use(scope.BudgetCtx(budget_id=0, public_id="btestownerbudg", name="тест", role="system", db=None,
                                     folder=SEED, personal_file=personal.legacy_path()))


def make_config(data_dir: Path, **extra) -> Config:
    return Config(data_dir=data_dir, extra_hosts=("testserver",), nbkr_auto=False, autobackup=False, **extra)


def budget_db(client, public_id: str | None = None) -> Database:
    """Файл бюджета приложения (на запись) — для проверок мимо API. Глобальной базы у приложения нет:
    по умолчанию — бюджет первого админа (create_app(db=…) или созданный сам в режиме local)."""
    from budget.access import budgets, users

    hub = client.app.state.access
    with hub.core.read() as conn:
        if public_id is None:
            public_id = budgets.default_for(conn, users.first_admin(conn)).public_id
    return hub.registry.open(public_id, readonly=False)


def load_seed(db: Database) -> None:
    """docs/fixtures/seed → база с теми же id, что в эталонных моках."""
    with db.write() as conn:
        def ins(table: str, row: dict):
            return conn.execute(f"INSERT INTO {table} ({','.join(row)}) VALUES ({','.join('?' * len(row))})",
                                list(row.values()))

        stamp = dict(created_at=NOW, updated_at=NOW)
        cat_id = {}
        for g in load_json(SEED / "categories.json"):
            ins("category_groups", {k: int(g[k]) if k == "in_avg" else g[k] for k in
                                    ("id", "code", "name", "kind", "in_avg", "color", "icon", "sort")})
            for c in g["categories"]:
                ins("categories", dict(id=c["id"], group_id=g["id"], code=c["code"], name=c["name"], hint=c["hint"],
                                       in_avg=int(c["in_avg"]), sort=c["sort"]))
                cat_id[c["code"]] = c["id"]
        for i, a in enumerate(load_json(SEED / "accounts.json"), 1):
            snap = a.pop("snapshot")
            ins("accounts", dict(id=i, **{k: int(v) if isinstance(v, bool) else v for k, v in a.items()}, **stamp))
            ins("account_snapshots", dict(account_id=i, ts=snap["ts"], balance=snap["balance"], source=snap["source"],
                                          note=snap["note"], created_at=NOW))
        for p in load_json(SEED / "people.json"):
            ins("people", dict(id=p["id"], display_name=p["display_name"], full_name=p["full_name"],
                               relation=p["relation"], notes=p["notes"], **stamp))
            for alias in p["aliases"]:
                norm = " ".join(re.findall(r"[a-zа-яәөүңі0-9]+", alias.lower().replace("ё", "е").replace("́", "")))
                conn.execute("INSERT OR IGNORE INTO person_aliases (person_id, alias, alias_norm, source, created_at) "
                             "VALUES (?,?,?,?,?)", (p["id"], alias, norm, p["alias_sources"][alias], NOW))
        for e in load_json(SEED / "debt_events.json"):
            ins("debt_events", dict(e, includes_fee=int(e["includes_fee"]), **stamp))
        for im in load_json(SEED / "imports.json"):
            ins("imports", im)
        ops = load_json(SEED / "operations.json")
        line_id = {}
        for o in ops:
            if o["line_key"]:
                cur = ins("statement_lines", dict(import_id=o["account_id"], account_id=o["account_id"],
                                                  line_key=o["line_key"], ts=o["ts"], amount=o["amount"],
                                                  counterparty=o["merchant"], description=o["description"],
                                                  decision="new"))
                line_id[o["id"]] = cur.lastrowid
        for o in ops:
            ins("operations", dict(
                id=o["id"], client_id=o["client_id"], ts=o["ts"], account_id=o["account_id"], amount=o["amount"],
                currency=o["currency"], rate_e4=o["rate_e4"], amount_kgs=o["amount_kgs"], type=o["type"],
                category_id=cat_id.get(o["category_code"]), person_id=o["person_id"], merchant=o["merchant"],
                comment=o["comment"], parent_id=o["parent_id"], is_fee=int(o["is_fee"]), one_off=int(o["one_off"]),
                source=o["source"], import_id=o["account_id"] if o["line_key"] else None,
                statement_line_id=line_id.get(o["id"]), debt_event_id=o["debt_event_id"], status=o["status"],
                question=o["question"], **stamp))
        conn.execute("UPDATE statement_lines SET operation_id=(SELECT id FROM operations o "
                     "WHERE o.statement_line_id=statement_lines.id)")
        for p in load_json(SEED / "income_plans.json"):
            ins("income_plans", dict({k: v for k, v in p.items() if k != "category_code"},
                                     category_id=cat_id[p["category_code"]], active=int(p["active"])))
        for e in load_json(SEED / "expected_incomes.json"):
            client = f"plan:{e['plan_id']}:{e['window_from'][:7]}" if e["plan_id"] else f"seed:inc:{e['id']}"
            ins("expected_incomes", dict(e, include_in_forecast=int(e["include_in_forecast"]), client_id=client,
                                         **stamp))
        for p in load_json(SEED / "promises.json"):
            ins("promises", dict(p, include_in_forecast=int(p["include_in_forecast"]),
                                 client_id=f"seed:prom:{p['id']}"))
        for ob in load_json(SEED / "obligations.json"):
            ins("obligations", dict({k: v for k, v in ob.items() if k != "category_code"},
                                    category_id=cat_id[ob["category_code"]], mandatory=int(ob["mandatory"]), **stamp))
        for pp in load_json(SEED / "planned_purchases.json"):
            ins("planned_purchases", dict({k: v for k, v in pp.items() if k != "category_code"},
                                          category_id=cat_id[pp["category_code"]],
                                          include_in_forecast=int(pp["include_in_forecast"]),
                                          client_id=f"seed:pur:{pp['id']}", **stamp))
        for t in load_json(SEED / "templates.json"):
            ins("templates", dict({k: v for k, v in t.items() if k != "category_code"},
                                  category_id=cat_id[t["category_code"]], **stamp))
        for k, v in load_json(SEED / "settings.json").items():
            ins("settings", dict(key=k, value=json.dumps(v, ensure_ascii=False), updated_at=NOW))
        for r in load_json(SEED / "rates.json"):
            ins("rates", dict(r, active=int(r["active"]), fetched_at=NOW))
        if any(c[1] == "text_aliases" for c in conn.execute("PRAGMA table_info(accounts)")):
            account_service.seed_text_aliases(conn)  # как при запуске приложения (тесты старых схем — без поля)
        if any(c[1] == "icon" for c in conn.execute("PRAGMA table_info(categories)")):
            category_service.seed_icons(conn)
        if wave4:
            wave4.setup_partner(conn)  # как после настоящего переноса: пометки алиасов, группа → человек
        places.seed(conn)               # и начальные правила объединения мест


def add_demo_limits(db: Database) -> None:
    """Лимиты есть только в моках (владелец не задавал)."""
    with db.write() as conn:
        food = conn.execute("SELECT id FROM category_groups WHERE code='food'").fetchone()[0]
        games = conn.execute("SELECT id FROM categories WHERE code='fun.games'").fetchone()[0]
        for ident, group, category, amount in ((1, food, None, 3_000_000), (2, None, games, 200_000)):
            conn.execute("INSERT INTO limits (id, group_id, category_id, amount, warn_pct, created_at, updated_at) "
                         "VALUES (?,?,?,?,80,?,?)", (ident, group, category, amount, NOW, NOW))


@pytest.fixture(scope="session")
def seed_template(tmp_path_factory):
    """Заполненная из seed база — делается один раз, тесты получают копию файла."""
    if not SEED.is_dir():
        pytest.skip(NO_SEED)
    timeutil.set_clock(lambda: datetime.fromisoformat(NOW))
    path = tmp_path_factory.mktemp("seed") / "budget.sqlite"
    db = Database(path)
    db.init()
    with owner_scope():                    # фикстура сессии: контекст теста сюда ещё не поставлен
        load_seed(db)
    yield path
    shutil.rmtree(path.parent, ignore_errors=True)


def _copy(source: Path, target: Path) -> None:
    import sqlite3

    target.parent.mkdir(parents=True, exist_ok=True)
    src, dst = sqlite3.connect(source), sqlite3.connect(target)
    try:
        src.backup(dst)
    finally:
        src.close()
        dst.close()


@pytest.fixture
def db(seed_template, tmp_path) -> Database:
    _copy(seed_template, tmp_path / "budget.sqlite")
    database = Database(tmp_path / "budget.sqlite")
    database.init()
    return database


@pytest.fixture
def config(tmp_path) -> Config:
    return make_config(tmp_path)


@pytest.fixture
def client(db, config):
    with TestClient(create_app(config, db=db)) as test_client:
        yield test_client


@pytest.fixture
def ids(client):
    """Коды → id: категории, счета, люди."""
    meta = client.get("/api/v1/meta").json()

    class Ids:
        cat = {c["code"]: c["id"] for g in meta["groups"] for c in g["categories"]}
        group = {g["code"]: g["id"] for g in meta["groups"]}
        acc = {a["code"]: a["id"] for a in meta["accounts"]}
        person = {p["display_name"]: p["id"] for p in meta["people"]}

    return Ids
