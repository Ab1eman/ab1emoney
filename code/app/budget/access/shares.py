"""Страница должника: токен → файл бюджета через core.share_routes (docs/accounts.md §3.5).

Источник правды о сроке и отзыве — share_links в самом бюджете. Строка share_routes без строки в бюджете
ничего не открывает; хэш, а не токен, — как и в бюджете.
"""
from __future__ import annotations

import hashlib

from budget.access import budgets
from budget.access.budgets import Budget


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def add_route(hub, ctx, token: str) -> None:
    with hub.core.write() as conn:
        conn.execute("INSERT OR IGNORE INTO share_routes (token_hash, budget_id) VALUES (?,?)",
                     (token_hash(token), ctx.budget_id))


def budget_for(hub, token: str) -> Budget | None:
    with hub.core.read() as conn:
        r = conn.execute("SELECT budget_id FROM share_routes WHERE token_hash=?", (token_hash(token),)).fetchone()
        if r is None:
            return None
        budget = budgets.by_id(conn, r[0])
    return budget if budget is not None and budget.status == "ok" else None


def copy_routes(core_conn, budget_conn, budget_id: int) -> int:
    """Перенос: все ссылки бюджета (и отозванные — чтобы отвечали 404 тем же путём) → share_routes."""
    rows = budget_conn.execute("SELECT token_hash FROM share_links").fetchall()
    for (h,) in rows:
        core_conn.execute("INSERT OR IGNORE INTO share_routes (token_hash, budget_id) VALUES (?,?)", (h, budget_id))
    return len(rows)
