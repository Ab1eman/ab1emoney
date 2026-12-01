"""Mini App открывается только кнопками web_app: иначе Телеграм не передаёт приложению initData."""
from __future__ import annotations

import asyncio

from aiogram.methods import SendMessage, SetChatMenuButton

from bot_support import OWNER, STRANGER, Tg
from budget.bot import keyboards
from budget.bot.main import _set_menu_buttons

URL = "https://example.test/budget/tg/"


def _inline_buttons(calls):
    return [b for c in calls if isinstance(c, SendMessage) and c.reply_markup
            for row in c.reply_markup.inline_keyboard for b in row]


def _menus(calls):
    return [c for c in calls if isinstance(c, SetChatMenuButton)]


def test_app_buttons_are_web_app_not_url(db):
    tg = Tg(db, webapp=URL)
    for command in ("/app", "/start", "/help"):
        (button,) = _inline_buttons(tg.send(command))               # владелец: в ответе одна кнопка
        assert button.web_app.url == URL
        assert button.url is None


def test_start_sets_menu_button_for_owner_chat_only(db):
    tg = Tg(db, webapp=URL)
    (menu,) = _menus(tg.send("/start"))
    assert menu.chat_id == OWNER
    assert menu.menu_button.type == "web_app"
    assert menu.menu_button.text == "Абли Мани"
    assert menu.menu_button.web_app.url == URL
    assert not _menus(tg.send("/help"))
    assert not _menus(tg.send("/start", user=STRANGER))
    assert not _menus(tg.send("/start", chat_type="group"))


def test_no_https_url_keeps_menu_untouched(db):
    for url in ("", "http://127.0.0.1:8077/tg/"):
        assert keyboards.menu_button(url) is None
        assert not _menus(Tg(db, webapp=url).send("/start"))


def test_startup_sets_menu_button_and_survives_errors(db, caplog):
    tg = Tg(db)
    asyncio.run(_set_menu_buttons(tg.bot, frozenset({OWNER, 3003}), URL))
    assert [c.chat_id for c in _menus(tg.session.calls)] == [OWNER, 3003]

    async def broken(bot, method, timeout=None):
        raise RuntimeError("секрет в тексте ошибки")

    tg.session.make_request = broken
    asyncio.run(_set_menu_buttons(tg.bot, frozenset({OWNER}), URL))
    assert "кнопка меню не установлена: RuntimeError" in caplog.text
    assert "секрет" not in caplog.text
