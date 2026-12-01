"""core.sqlite: открытие, миграции, журнал доступа, настройки сервера (docs/accounts.md §1.4).

Открывается только кодом budget/access/*. Сервисы бюджета его не видят (tests/core/test_accounts_*.py).
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from budget import timeutil
from budget.db import Database, connect, core_migration_files, migrate_schema

CORE_FILE = "core.sqlite"
CHANNELS = ("web", "miniapp", "bot", "migration", "system")


class CoreDB(Database):
    """Тот же Database (один замок записи, WAL), но свои миграции sql_core/C*.sql и без копии «до схемы» бюджета."""

    def init(self) -> list[int]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.write_lock:
            existed = self.path.is_file()
            if existed:
                _copy_before_core_migration(self.path)
            conn = connect(self.path)
            try:
                conn.execute("PRAGMA journal_mode = WAL")
                return migrate_schema(conn, core_migration_files())
            finally:
                conn.close()


def _copy_before_core_migration(path: Path) -> None:
    from budget.db import applied_versions

    source = sqlite3.connect(path)
    try:
        done = applied_versions(source)
        pending = [v for v, _, _ in core_migration_files() if v not in done]
        if not done or not pending:
            return
        folder = path.parent / "backups"
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / f"before-core-v{pending[-1]}-{timeutil.now():%Y-%m-%dT%H%M%S}.sqlite"
        copy = sqlite3.connect(target)
        try:
            source.backup(copy)
        finally:
            copy.close()
    finally:
        source.close()


def core_path(data_dir: Path) -> Path:
    return data_dir / CORE_FILE


def audit(conn: sqlite3.Connection, user_id: int | None, channel: str, action: str, target: str | None = None,
          details: dict | None = None) -> None:
    """Строка журнала доступа. В details — никаких токенов и данных бюджетов."""
    conn.execute("INSERT INTO core_audit (ts, user_id, channel, action, target, details) VALUES (?,?,?,?,?,?)",
                 (timeutil.now_ts(), user_id, channel if channel in CHANNELS else "system", action, target,
                  None if details is None else json.dumps(details, ensure_ascii=False)))


def get_setting(conn: sqlite3.Connection, key: str, default=None):
    r = conn.execute("SELECT value FROM instance_settings WHERE key=?", (key,)).fetchone()
    return default if r is None else json.loads(r[0])


def all_settings(conn: sqlite3.Connection, prefix: str = "") -> dict:
    rows = conn.execute("SELECT key, value FROM instance_settings WHERE substr(key, 1, ?) = ?", (len(prefix), prefix))
    return {r[0]: json.loads(r[1]) for r in rows}


def put_setting(conn: sqlite3.Connection, key: str, value) -> None:
    conn.execute("INSERT INTO instance_settings (key, value, updated_at) VALUES (?,?,?) "
                 "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
                 (key, json.dumps(value, ensure_ascii=False), timeutil.now_ts()))


def delete_setting(conn: sqlite3.Connection, key: str) -> None:
    conn.execute("DELETE FROM instance_settings WHERE key=?", (key,))
