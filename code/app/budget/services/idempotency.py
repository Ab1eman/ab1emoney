"""Ключи идемпотентности офлайн-очереди и бота (contract.md §5.5)."""
from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import timedelta

from budget import timeutil
from budget.errors import ApiError, ErrorCode
from budget.services import common

KEEP_DAYS = 30
MAX_KEY = 120


def request_hash(method: str, path: str, body) -> str:
    """sha256 канонического JSON тела. Путь входит в хэш: один ключ — одно действие."""
    canonical = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(f"{method} {path}\n{canonical}".encode()).hexdigest()


def lookup(conn: sqlite3.Connection, key: str, digest: str) -> tuple[int, object] | None:
    """Сохранённый ответ (статус, тело) или None. Тот же ключ с другим телом — 409."""
    row = common.row(conn, "SELECT request_hash, status_code, response FROM idempotency_keys WHERE key=?", (key,))
    if not row:
        return None
    if row["request_hash"] != digest:
        raise ApiError(ErrorCode.IDEMPOTENCY_CONFLICT, "Этот ключ уже использован для другой записи.",
                       {"client_id": key})
    return row["status_code"], json.loads(row["response"])


def save(conn: sqlite3.Connection, key: str, method: str, path: str, digest: str, status: int, response) -> None:
    conn.execute("INSERT OR REPLACE INTO idempotency_keys (key, method, path, request_hash, status_code, response, "
                 "created_at) VALUES (?,?,?,?,?,?,?)",
                 (key, method, path, digest, status, json.dumps(response, ensure_ascii=False), timeutil.now_ts()))


def purge(conn: sqlite3.Connection) -> int:
    border = timeutil.to_ts(timeutil.now() - timedelta(days=KEEP_DAYS))
    return conn.execute("DELETE FROM idempotency_keys WHERE created_at<?", (border,)).rowcount
