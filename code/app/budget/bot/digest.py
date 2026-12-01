"""Ежедневная или еженедельная сводка по settings.digest (§1.2). По умолчанию вс 21:00, выключается."""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime

from budget import timeutil
from budget.bot import views
from budget.bot.handlers import split_text
from budget.services import common, settings

log = logging.getLogger("budget.bot")
SENT_KEY = "bot_digest_sent"      # дата последней отправки — чтобы после перезапуска не слать дважды
CHECK_SECONDS = 30


def due(config: dict, now: datetime, last_sent: str | None) -> bool:
    """Пора ли слать. Если в назначенную минуту бот не работал — шлёт позже в тот же день."""
    if not config.get("enabled"):
        return False
    try:
        hour, minute = (int(x) for x in str(config.get("time", "21:00")).split(":"))
    except ValueError:
        return False
    if (now.hour, now.minute) < (hour, minute):
        return False
    if config.get("period") == "weekly" and now.isoweekday() != int(config.get("weekday", 7)):
        return False
    return last_sent != now.date().isoformat()


def _last_sent(conn) -> str | None:
    value = common.scalar(conn, "SELECT value FROM settings WHERE key=?", (SENT_KEY,))
    return value.strip('"') if value else None


def prepare(db) -> tuple[str, str] | None:
    """→ (дата, текст), если сводку пора отправить."""
    now = timeutil.now()
    with db.read() as conn:
        config = settings.get(conn, "digest")
        if not due(config, now, _last_sent(conn)):
            return None
    views.ensure_months(db, views.months_to_prepare())
    with db.read() as conn:
        return now.date().isoformat(), views.digest(conn, config["period"])


def mark_sent(db, day: str) -> None:
    with db.write() as conn:
        settings.put(conn, SENT_KEY, day)


async def tick(bot, db, allowed: frozenset[int]) -> bool:
    """Один проход: отправить всем разрешённым. → отправлено ли хоть кому-то."""
    if not allowed:
        return False
    prepared = await asyncio.to_thread(prepare, db)
    if not prepared:
        return False
    day, text = prepared
    delivered = False
    for user_id in sorted(allowed):
        try:
            for chunk in split_text(text):
                await bot.send_message(user_id, chunk)     # в личном чате chat_id = user_id
            delivered = True
        except Exception as exc:  # noqa: BLE001 — не нажал /start или нет сети
            log.warning("сводка не ушла: %s", type(exc).__name__)
    if delivered:
        await asyncio.to_thread(mark_sent, db, day)
    return delivered


async def loop(bot, db, allowed: frozenset[int], pause: float = CHECK_SECONDS) -> None:
    while True:
        try:
            await tick(bot, db, allowed)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            log.error("сводка: %s", type(exc).__name__)
        await asyncio.sleep(pause)
