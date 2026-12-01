"""Перенос базы до аккаунтов в бюджет №1 (docs/accounts.md §6, §8.3 M). Без личных данных.

M1 и M3 на копии настоящей базы и старым кодом — отдельной проверкой вне pytest (findings/B6.md):
здесь та же команда на выдуманной базе схемы 8.
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from accounts_support import headers, init_data  # noqa: F401
from budget.access import budgets, core, migrate_prod, users
from budget.api.app import create_app
from budget.config import ConfigError
from budget.db import Database
from budget.services import bootstrap, debts, operations, people, settings, shares
from corelib import make_config

TOKEN = "123456:TEST-token-for-accounts-tests-only"
OWNER_TG = 555


def legacy_database(path, monkeypatch, tg_ids=(OWNER_TG,)) -> tuple[Database, str]:
    """База как на сервере до аккаунтов: схема 1–8, данные, настройки бота, ссылка должнику. → (база, токен ссылки).

    Данные пишутся нынешними сервисами (им нужен audit_log.user_id), потом 009 снимается: столбец и строка миграции.
    """
    db = Database(path)
    db.init()
    bootstrap.ensure_defaults(db)
    with db.write() as conn:
        cash = conn.execute("SELECT id FROM accounts ORDER BY id LIMIT 1").fetchone()[0]
        category = conn.execute("SELECT id FROM categories WHERE code LIKE 'food.%' ORDER BY id LIMIT 1").fetchone()[0]
        income = conn.execute("SELECT c.id FROM categories c JOIN category_groups g ON g.id=c.group_id "
                              "WHERE g.kind='income' ORDER BY c.id LIMIT 1").fetchone()[0]
        person, _ = people.create(conn, {"client_id": "legacy-person-0001", "display_name": "Должник Тестов",
                                         "relation": "friend", "aliases": []}, "web")
        for i, (amount, ts) in enumerate(((-123400, "2026-11-03T10:00:00+06:00"), (-5000, "2026-10-03T10:00:00+06:00"),
                                          (2500000, "2026-11-05T10:00:00+06:00"))):
            operations.create(conn, {"client_id": f"legacy-op-{i:08d}", "amount": amount, "account_id": cash,
                                     "type": "expense" if amount < 0 else "income",
                                     "category_id": category if amount < 0 else income, "ts": ts}, "web")
        debts.create_event(conn, {"client_id": "legacy-debt-00001", "person_id": person["id"], "kind": "lent",
                                  "amount": 6558000, "date": "2026-10-01"}, "web")
        settings.put(conn, "tg_allowed_user_ids", list(tg_ids))
        settings.put(conn, "tg_bot_username", "test_budget_bot")
        settings.put(conn, "tg_enabled", True)
        token = shares.create(conn, person["id"], 30, None, "web")["token"]
    with closing(sqlite3.connect(path)) as conn:
        conn.execute("ALTER TABLE audit_log DROP COLUMN user_id")
        conn.execute("DELETE FROM schema_migrations WHERE version=9")
        conn.commit()
    photos = path.parent / "photos"
    photos.mkdir()
    (photos / "1-abcdef12.jpg").write_bytes(b"\xff\xd8\xff\xe0photo")
    return db, token


def files(root) -> list:
    """Файлы и их содержимое (база — по строкам: служебные -wal/-shm от открытия не считаются изменением)."""
    out = []
    for p in sorted(root.rglob("*")):
        if not p.is_file() or p.name.endswith(("-wal", "-shm")):
            continue
        if p.suffix == ".sqlite":
            with closing(sqlite3.connect(p.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
                out.append((p.name, list(conn.iterdump())))
        else:
            out.append((p.name, p.read_bytes()))
    return out


@pytest.fixture
def legacy(tmp_path, monkeypatch):
    return legacy_database(tmp_path / "budget.sqlite", monkeypatch)


def test_new_code_refuses_to_start_on_a_database_before_accounts(tmp_path, legacy):
    with pytest.raises(ConfigError, match="accounts migrate"):
        create_app(make_config(tmp_path))
    assert not (tmp_path / "core.sqlite").exists()


def test_m1_migration_moves_everything_and_numbers_match(tmp_path, legacy):
    db, token = legacy
    config = make_config(tmp_path, tg_bot_token=TOKEN)
    result = migrate_prod.migrate(config)
    assert result.same and result.public_id
    assert result.before["control"]["owed_to_me_total"] == 6558000
    folder = tmp_path / "budgets" / result.public_id
    assert (folder / "budget.sqlite").is_file() and (folder / "photos" / "1-abcdef12.jpg").is_file()
    assert not (tmp_path / "budget.sqlite").exists() and not (tmp_path / "photos").exists()
    assert list(tmp_path.glob("budget.sqlite.pre-accounts-*"))
    with closing(sqlite3.connect(tmp_path / "core.sqlite")) as conn:
        conn.row_factory = sqlite3.Row
        admin = users.first_admin(conn)
        assert (admin.tg_user_id, admin.is_admin) == (OWNER_TG, True)
        budget = budgets.default_for(conn, admin)
        assert budget.public_id == result.public_id and budgets.role_of(conn, admin.id, budget.id) == "owner"
        assert core.all_settings(conn, "tg_") == {"tg_allowed_user_ids": [OWNER_TG],
                                                   "tg_bot_username": "test_budget_bot", "tg_enabled": True} \
            or core.all_settings(conn, "tg_")["tg_bot_username"] == "test_budget_bot"
        assert conn.execute("SELECT count(*) FROM share_routes").fetchone()[0] == 1
    with closing(sqlite3.connect(folder / "budget.sqlite")) as conn:
        assert 9 in {r[0] for r in conn.execute("SELECT version FROM schema_migrations")}
        assert "user_id" in [r[1] for r in conn.execute("PRAGMA table_info(audit_log)")]
        assert conn.execute("SELECT count(*) FROM settings WHERE key LIKE 'tg_%'").fetchone()[0] == 3  # для отката


def test_m2_second_run_does_nothing(tmp_path, legacy):
    config = make_config(tmp_path, tg_bot_token=TOKEN)
    first = migrate_prod.migrate(config)
    snapshot = sorted(p.name for p in tmp_path.rglob("*"))
    again = migrate_prod.migrate(config)
    assert not again.public_id and "уже есть" in again.notes[0]
    assert sorted(p.name for p in tmp_path.rglob("*")) == snapshot and first.public_id


def test_m2_two_telegram_ids_without_flag_stop_without_changes(tmp_path, monkeypatch):
    legacy_database(tmp_path / "budget.sqlite", monkeypatch, tg_ids=(1, 2))
    before = files(tmp_path)
    config = make_config(tmp_path, tg_bot_token=TOKEN)
    with pytest.raises(migrate_prod.MigrationStop, match="--admin-tg-id"):
        migrate_prod.migrate(config)
    assert files(tmp_path) == before
    assert not (tmp_path / "core.sqlite").exists() and not (tmp_path / "budgets").exists()
    assert migrate_prod.migrate(config, admin_tg_id=2).same


def test_m2_numbers_mismatch_rolls_everything_back(tmp_path, legacy):
    config = make_config(tmp_path, tg_bot_token=TOKEN)
    calls = []

    def verify(path):
        calls.append(path)
        return {"n": len(calls)}                     # «до» и «после» всегда разные

    before = files(tmp_path)
    with pytest.raises(migrate_prod.MigrationStop, match="не совпали"):
        migrate_prod.migrate(config, verify=verify)
    assert files(tmp_path) == before
    assert (tmp_path / "budget.sqlite").is_file() and (tmp_path / "photos" / "1-abcdef12.jpg").is_file()


def test_m4_links_and_login_work_after_migration(tmp_path, legacy):
    _, token = legacy
    config = make_config(tmp_path, tg_bot_token=TOKEN)
    result = migrate_prod.migrate(config)
    app = create_app(make_config(tmp_path, tg_bot_token=TOKEN))
    with TestClient(app) as client:
        app.state.share_delay = 0
        page = client.get(f"/s/{token}/data")
        assert page.status_code == 200 and page.json()["name"] == "Должник Тестов"
        me = client.get("/api/v1/me", headers={"X-Telegram-Init-Data": init_data(OWNER_TG, TOKEN)}).json()
        assert [(b["id"], b["role"]) for b in me["budgets"]] == [(result.public_id, "owner")]
        debts_out = client.get("/api/v1/debts", headers={"X-Telegram-Init-Data": init_data(OWNER_TG, TOKEN)}).json()
        assert debts_out["owed_to_me_total"] == 6558000
        stranger = client.get("/api/v1/debts", headers={"X-Telegram-Init-Data": init_data(777, TOKEN)})
        assert stranger.status_code == 403 and stranger.json()["error"]["details"]["reason"] == "not_invited"
        assert client.app.state.config.tg_allowed_user_ids == frozenset({OWNER_TG})


def test_m3_rollback_returns_one_file_with_records_made_after_migration(tmp_path, legacy):
    config = make_config(tmp_path, tg_bot_token=TOKEN)
    result = migrate_prod.migrate(config)
    app = create_app(make_config(tmp_path, tg_bot_token=TOKEN))
    with TestClient(app) as client:
        owner = {"X-Telegram-Init-Data": init_data(OWNER_TG, TOKEN)}
        meta = client.get("/api/v1/meta", headers=owner).json()
        body = {"client_id": "after-migration-01", "amount": -777, "type": "expense", "comment": "после переноса",
                "category_id": meta["groups"][0]["categories"][0]["id"]}
        made = client.post("/api/v1/operations", json=body, headers=owner)
        assert made.status_code == 201, made.text
    notes = migrate_prod.rollback(config)
    assert notes and (tmp_path / "budget.sqlite").is_file() and not (tmp_path / "core.sqlite").exists()
    assert (tmp_path / "photos" / "1-abcdef12.jpg").is_file()
    with closing(sqlite3.connect(tmp_path / "budget.sqlite")) as conn:
        assert conn.execute("SELECT count(*) FROM operations WHERE comment='после переноса'").fetchone()[0] == 1
        assert json.loads(conn.execute("SELECT value FROM settings WHERE key='tg_allowed_user_ids'").fetchone()[0]) \
            == [OWNER_TG]
    # «старый код» здесь — та же схема без знания о 009: миграции 1–8 считают базу актуальной
    with closing(sqlite3.connect(tmp_path / "budget.sqlite")) as conn:
        assert {r[0] for r in conn.execute("SELECT version FROM schema_migrations")} >= set(range(1, 9))
    assert result.public_id
