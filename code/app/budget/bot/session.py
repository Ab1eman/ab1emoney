"""Кто пишет боту и в каком бюджете (docs/accounts.md §5): Gate по core.users, контекст апдейта, приглашения.

Прав в памяти бота нет: пользователь и участие читаются из core.sqlite на каждый апдейт — отзыв действует сразу.
Глобальной базы нет: до данных — только через BudgetCtx из hub.bot_ctx().
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from collections import OrderedDict

from aiogram import BaseMiddleware
from aiogram.types import Message, TelegramObject

from budget.access import budgets, invites, setup, users
from budget.access.hub import Hub
from budget.bot import views
from budget.scope import BudgetCtx

log = logging.getLogger("budget.bot")
PAYLOAD = re.compile(r"^/start(?:@\w+)?\s+(inv|setup)_(\S{1,100})\s*$")
BAD_LINK = "Ссылка недействительна, попроси новую."
INVITE_LIMIT, INVITE_WINDOW = 10, 3600


class Attempts:
    """Не больше limit попыток за window секунд с одного Telegram id; дальше — молчание."""

    def __init__(self, limit: int = INVITE_LIMIT, window: int = INVITE_WINDOW, size: int = 1000,
                 clock=time.monotonic) -> None:
        self.limit, self.window, self.size, self.clock = limit, window, size, clock
        self.seen: OrderedDict[int, list[float]] = OrderedDict()

    def allow(self, key: int) -> bool:
        now = self.clock()
        recent = [t for t in self.seen.pop(key, []) if now - t < self.window]
        allowed = len(recent) < self.limit
        if allowed:
            recent.append(now)
        self.seen[key] = recent
        while len(self.seen) > self.size:
            self.seen.popitem(last=False)
        return allowed


class Context:
    def __init__(self, hub: Hub, webapp_url: str = "") -> None:
        self.hub = hub
        self.webapp_url = webapp_url
        self.attempts = Attempts()

    async def user(self, tg_user_id: int):
        return await asyncio.to_thread(self.hub.bot_user, tg_user_id)

    async def open(self, tg_user_id: int, public_id: str | None = None) -> BudgetCtx:
        """Контекст апдейта. Без public_id — активный бюджет; из callback_data — строго названный."""
        return await asyncio.to_thread(self.hub.bot_ctx, tg_user_id, public_id)

    async def run(self, budget: BudgetCtx, fn, *args):
        return await asyncio.to_thread(self.hub.run_in, budget, fn, *args)

    async def read(self, budget: BudgetCtx, fn):
        def inner():
            with budget.db.read() as conn:
                return fn(conn)

        return await self.run(budget, inner)

    async def write(self, budget: BudgetCtx, fn):
        def inner():
            with budget.db.write() as conn:
                return fn(conn)

        return await self.run(budget, inner)

    async def ensure_months(self, budget: BudgetCtx, months: list[str]) -> None:
        """Ожидания из планов создаёт только владелец: остальным бюджет открыт на чтение."""
        if budget.role == "owner":
            await self.run(budget, views.ensure_months, budget.db, months)

    # ------------------------------------------------------------ чей это бюджет
    def owner_names(self, public_ids: list[str]) -> dict[str, str]:
        out = {}
        with self.hub.core.read() as conn:
            for public_id in public_ids:
                budget = budgets.by_public_id(conn, public_id)
                owner_id = budgets.owner_of(conn, budget.id) if budget else None
                owner = users.by_id(conn, owner_id) if owner_id else None
                out[public_id] = owner.name if owner else "без владельца"
        return out

    async def title(self, budget: BudgetCtx) -> str:
        """«Мой бюджет» (Алиса) — названия у всех могут совпадать, поэтому всегда с именем владельца."""
        names = await asyncio.to_thread(self.owner_names, [budget.public_id])
        return f"«{budget.name}» ({names[budget.public_id]})"

    async def read_only_text(self, budget: BudgetCtx) -> str:
        return f"Это чужой бюджет {await self.title(budget)} — тут только просмотр. /budget — выбрать другой."

    async def accept(self, message: Message):
        """/start inv_… и /start setup_… → (пользователь, созданный бюджет | None); None — лимит попыток."""
        sender = message.from_user
        # лимит неверных попыток считает само ядро (10 в час на личность): при превышении оно отвечает 429
        # «Подожди час» — бот передаёт этот текст, а не молчит (T5-21)
        match = PAYLOAD.match(message.text)
        kind, token = match.group(1), match.group(2)
        fn = invites.accept if kind == "inv" else setup.claim
        return await asyncio.to_thread(lambda: fn(self.hub, token, tg_user_id=sender.id, name=sender.full_name,
                                                  channel="bot"))


class Gate(BaseMiddleware):
    """Только личный чат. Неизвестным и отключённым — молчание; исключение — /start inv_… и setup_… (§5)."""

    def __init__(self, ctx: Context) -> None:
        self.ctx = ctx
        self.logged: set[int] = set()

    async def __call__(self, handler, event: TelegramObject, data: dict):
        user = getattr(event, "from_user", None)
        message = event if isinstance(event, Message) else getattr(event, "message", None)
        chat = getattr(message, "chat", None)
        if user is None or chat is None or chat.type != "private":
            return None
        if await self.ctx.user(user.id) is not None:
            return await handler(event, data)
        if isinstance(event, Message) and event.text and PAYLOAD.match(event.text):
            return await handler(event, data)                  # дальше его возьмёт только обработчик приглашения
        if user.id not in self.logged and len(self.logged) < 1000:
            self.logged.add(user.id)
            log.warning("чужой Telegram id %s — не пускаю", user.id)   # текст сообщения не пишем
        return None
