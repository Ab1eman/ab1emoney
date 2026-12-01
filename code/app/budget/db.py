"""SQLite: соединения, миграции, транзакции.

Один процесс (API + бот): запись сериализуется одним замком, чтение — без него (WAL).
Миграции — budget/sql/NNN_*.sql по порядку; 001_init.sql = docs/schema.sql дословно.
"""
from __future__ import annotations

import re
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from budget import timeutil

SQL_DIR = Path(__file__).resolve().parent / "sql"
CORE_SQL_DIR = Path(__file__).resolve().parent / "sql_core"     # core.sqlite: пользователи и доступ (accounts.md §1.4)
FOREIGN_KEYS_OFF = "-- budget:foreign_keys=off"
_MIGRATION_RE = re.compile(r"^(\d{3})_(\w+)\.sql$")
_CORE_MIGRATION_RE = re.compile(r"^C(\d{3})_(\w+)\.sql$")


class ReadOnlyDatabase(PermissionError):
    """Запись в бюджет, открытый только на чтение (viewer, просмотр админом)."""


def _lower_u(value):
    """lower() для кириллицы (встроенный в SQLite понижает только латиницу)."""
    return value.lower().replace("ё", "е") if isinstance(value, str) else value


def connect(path: Path | str, *, readonly: bool = False) -> sqlite3.Connection:
    """readonly — URI mode=ro + query_only: писать не даст сам SQLite, что бы ни выполнил код."""
    if readonly:
        uri = Path(path).resolve().as_uri() + "?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=10, check_same_thread=False, isolation_level=None)
        conn.execute("PRAGMA query_only = 1")
    else:
        conn = sqlite3.connect(str(path), timeout=10, check_same_thread=False, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    conn.create_function("lower_u", 1, _lower_u, deterministic=True)
    return conn


def migration_files() -> list[tuple[int, str, Path]]:
    return _files(SQL_DIR, _MIGRATION_RE)


def core_migration_files() -> list[tuple[int, str, Path]]:
    return _files(CORE_SQL_DIR, _CORE_MIGRATION_RE)


def _files(folder: Path, pattern: re.Pattern) -> list[tuple[int, str, Path]]:
    out = []
    for p in sorted(folder.glob("*.sql")):
        m = pattern.match(p.name)
        if m:
            out.append((int(m.group(1)), m.group(2), p))
    return out


def applied_versions(conn: sqlite3.Connection) -> set[int]:
    row = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migrations'").fetchone()
    if not row:
        return set()
    return {r[0] for r in conn.execute("SELECT version FROM schema_migrations")}


def migrate_schema(conn: sqlite3.Connection, files=None) -> list[int]:
    """Применить недостающие миграции. Каждая — одной транзакцией. → список применённых версий.

    Миграция, пересобирающая таблицу, помечается строкой FOREIGN_KEYS_OFF: на это время внешние
    ключи выключаются (внутри транзакции это не делается), а перед COMMIT проверяются все разом.
    """
    done = applied_versions(conn)
    applied = []
    for version, name, path in (migration_files() if files is None else files):
        if version in done:
            continue
        script = path.read_text(encoding="utf-8")
        rebuild = FOREIGN_KEYS_OFF in script
        if rebuild:
            conn.execute("PRAGMA foreign_keys = OFF")
        try:
            conn.executescript("BEGIN IMMEDIATE;\n" + script + "\n;")
            if rebuild:
                broken = conn.execute("PRAGMA foreign_key_check").fetchall()
                if broken:
                    raise sqlite3.IntegrityError(f"миграция {version}: нарушены внешние ключи ({len(broken)})")
            conn.execute("INSERT INTO schema_migrations (version, name, applied_at) VALUES (?,?,?)",
                         (version, name, timeutil.now_ts()))
            conn.execute("COMMIT")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            if rebuild:
                conn.execute("PRAGMA foreign_keys = ON")
        applied.append(version)
    return applied


def copy_before_migration(path: Path) -> Path | None:
    """Копия базы с данными перед сменой схемы — кто бы ни перезапустил приложение с новым кодом.

    Имя не попадает под ротацию обычных копий. Пустую или актуальную базу не копируем. → путь или None.
    """
    if not path.is_file():
        return None
    source = sqlite3.connect(path)
    try:
        done = applied_versions(source)
        pending = [v for v, _, _ in migration_files() if v not in done]
        if not done or not pending or not source.execute("SELECT 1 FROM operations LIMIT 1").fetchone():
            return None
        folder = path.parent / "backups"
        folder.mkdir(parents=True, exist_ok=True)
        stamp = timeutil.now().strftime("%Y-%m-%dT%H%M%S")
        target = folder / f"before-schema-v{pending[-1]}-{stamp}.sqlite"
        copy = sqlite3.connect(target)
        try:
            source.backup(copy)
        finally:
            copy.close()
        return target
    finally:
        source.close()


class Database:
    """Файл SQLite бюджета. readonly=True — для viewer и просмотра админом: файл открывается mode=ro,
    write() отказывает сразу (accounts.md §3.1)."""

    def __init__(self, path: Path | str, *, readonly: bool = False) -> None:
        self.path = Path(path)
        self.readonly = readonly
        self.write_lock = threading.RLock()

    def init(self) -> list[int]:
        if self.readonly:
            raise ReadOnlyDatabase("миграции не выполняются через соединение только на чтение")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.write_lock:
            copy_before_migration(self.path)
            conn = connect(self.path)
            try:
                conn.execute("PRAGMA journal_mode = WAL")
                return migrate_schema(conn)
            finally:
                conn.close()

    @contextmanager
    def read(self) -> Iterator[sqlite3.Connection]:
        """Согласованный снимок только для чтения."""
        conn = connect(self.path, readonly=self.readonly)
        try:
            conn.execute("BEGIN")
            yield conn
        finally:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            conn.close()

    @contextmanager
    def write(self) -> Iterator[sqlite3.Connection]:
        """Одна транзакция записи: всё или ничего."""
        if self.readonly:
            raise ReadOnlyDatabase("бюджет открыт только на чтение")
        with self.write_lock:
            conn = connect(self.path)
            try:
                conn.execute("BEGIN IMMEDIATE")
                try:
                    yield conn
                except BaseException:
                    if conn.in_transaction:
                        conn.execute("ROLLBACK")
                    raise
                conn.execute("COMMIT")
            finally:
                conn.close()
