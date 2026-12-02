"""Помощники тестов бота: настоящий Dispatcher aiogram, вместо сети — поддельная сессия Bot.

Базы — копии эталонной seed-базы во временной папке; рабочая data/budget.sqlite не открывается.
"""
from __future__ import annotations

import asyncio
import importlib.util
from datetime import datetime, timezone
from itertools import count
from pathlib import Path

from aiogram import Bot
from aiogram.client.session.base import BaseSession
from aiogram.methods import AnswerCallbackQuery, EditMessageText, SendMessage, TelegramMethod
from aiogram.types import CallbackQuery, Chat, Document, Message, Update, User

from budget.access import users
from budget.api.app import build_hub
from budget.bot.main import build_dispatcher

CORE = Path(__file__).resolve().parents[1] / "core" / "conftest.py"
_spec = importlib.util.spec_from_file_location("core_fixtures_for_bot", CORE)
core = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(core)

NOW = core.NOW
OWNER = 1001
STRANGER = 2002
FAKE_TOKEN = "123456:TEST-TOKEN-NOT-REAL-0000000000000000"


class FakeSession(BaseSession):
    """Ничего никуда не шлёт: запоминает вызовы и отвечает правдоподобными объектами."""

    def __init__(self) -> None:
        super().__init__()
        self.calls: list[TelegramMethod] = []
        self.ids = count(500)

    async def make_request(self, bot, method, timeout=None):
        self.calls.append(method)
        if isinstance(method, (SendMessage, EditMessageText)):
            message_id = getattr(method, "message_id", None) or next(self.ids)
            return Message(message_id=message_id, date=datetime.now(timezone.utc),
                           chat=Chat(id=int(method.chat_id), type="private"), text=method.text)
        return True

    async def close(self) -> None:
        pass

    async def stream_content(self, *args, **kwargs):  # pragma: no cover — не используется
        raise AssertionError("в тестах ничего не скачиваем")
        yield b""


def hub_for(db):
    """Ядро аккаунтов над одной тестовой базой: она — бюджет №1, его владелец и админ — OWNER."""
    hub = build_hub(core.make_config(db.path.parent, admin_tg_id=OWNER), db)
    with hub.core.write() as conn:
        admin = users.first_admin(conn)
        if admin.tg_user_id is None:
            users.link(conn, admin.id, tg_user_id=OWNER)
    return hub


class Tg:
    """Телеграм «с той стороны»: прислать текст или нажать кнопку и посмотреть, что ответил бот."""

    def __init__(self, db, webapp: str = "", hub=None) -> None:
        self.hub = hub or hub_for(db)
        self.session = FakeSession()
        self.bot = Bot(token=FAKE_TOKEN, session=self.session)
        self.dp = build_dispatcher(self.hub, webapp)
        self.ids = count(1)

    @property
    def pid(self) -> str:
        """public_id бюджета владельца — для кнопок, собранных вручную."""
        return self.hub.bot_ctx(OWNER).public_id

    def _feed(self, update: Update) -> list[TelegramMethod]:
        start = len(self.session.calls)
        asyncio.run(self.dp.feed_update(self.bot, update))
        return self.session.calls[start:]

    def send(self, text: str, user: int = OWNER, chat_type: str = "private",
             name: str = "T") -> list[TelegramMethod]:
        n = next(self.ids)
        chat_id = user if chat_type == "private" else -100500
        message = Message(message_id=n, date=datetime.now(timezone.utc), chat=Chat(id=chat_id, type=chat_type),
                          from_user=User(id=user, is_bot=False, first_name=name), text=text)
        return self._feed(Update(update_id=n, message=message))

    def send_file(self, file_name: str, size: int = 1000, user: int = OWNER) -> list[TelegramMethod]:
        n = next(self.ids)
        document = Document(file_id=f"f{n}", file_unique_id=f"u{n}", file_name=file_name, file_size=size)
        message = Message(message_id=n, date=datetime.now(timezone.utc), chat=Chat(id=user, type="private"),
                          from_user=User(id=user, is_bot=False, first_name="T"), document=document)
        return self._feed(Update(update_id=n, message=message))

    def press(self, data: str, message_id: int, user: int = OWNER, text: str = "карточка") -> list[TelegramMethod]:
        n = next(self.ids)
        message = Message(message_id=message_id, date=datetime.now(timezone.utc), chat=Chat(id=user, type="private"),
                          text=text)
        query = CallbackQuery(id=str(n), from_user=User(id=user, is_bot=False, first_name="T"), chat_instance="x",
                              message=message, data=data)
        return self._feed(Update(update_id=n, callback_query=query))

    # ------------------------------------------------------------ разбор ответов
    @staticmethod
    def texts(calls) -> str:
        return "\n".join(c.text for c in calls if isinstance(c, (SendMessage, EditMessageText)))

    @staticmethod
    def buttons(calls) -> dict[str, str]:
        """Подпись → callback_data последней клавиатуры."""
        for call in reversed(calls):
            markup = getattr(call, "reply_markup", None)
            if markup:
                return {b.text: b.callback_data for row in markup.inline_keyboard for b in row}
        return {}

    @staticmethod
    def alerts(calls) -> str:
        return "\n".join(c.text or "" for c in calls if isinstance(c, AnswerCallbackQuery))
