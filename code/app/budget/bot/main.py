"""Запуск бота: aiogram 3, long polling.

async def start_polling(app_state) — вызывается из lifespan FastAPI (B1), если TG_BOT_ENABLED=1.
def run() — отдельный процесс для отладки: python -m budget bot.
Кого пускать, решает core.users (приглашения, accounts.md §5); токен — из настроек или .env, в логах '***'.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import sys
import traceback
from contextlib import suppress

from aiogram import Bot, Dispatcher
from aiogram.types import BotCommand

from budget.bot import digest, reminders
from budget.bot.handlers import build_router, set_menu_button
from budget.bot.session import Context
from budget.config import APP_DIR, Config, load_config, read_env_file
from budget.access import telegram_settings

log = logging.getLogger("budget.bot")
NO_TOKEN = "TG_BOT_TOKEN пуст — бот не запущен."
REDACTED_LOGGERS = ("aiogram", "aiogram.dispatcher", "aiogram.event", "aiogram.middlewares", "aiohttp", "asyncio")
COMMANDS = (("onhand", "на руках к концу месяца"), ("month", "расходы месяца"), ("today", "траты за сегодня"),
            ("debts", "кто сколько должен"), ("person", "досье: /person имя"), ("undo", "отменить последнюю запись"),
            ("rate", "курс $"), ("digest", "сводка"), ("budget", "чей бюджет открыт"), ("app", "открыть приложение"),
            ("help", "справка"))


TOKEN_SHAPE = re.compile(r"\d{5,}:[A-Za-z0-9_-]{30,}")


class Redact(logging.Filter):
    """Адрес запроса к Telegram содержит токен: вычищаем его из чужих записей журнала."""

    def __init__(self, token: str) -> None:
        super().__init__()
        self.token = token

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        if record.exc_info:
            message += "\n" + "".join(traceback.format_exception(*record.exc_info))
            record.exc_info = record.exc_text = None
        if self.token:
            message = message.replace(self.token, "***")
        # токен меняют на ходу (настройки): прячем и всё, что на токен похоже
        record.msg, record.args = TOKEN_SHAPE.sub("***", message), ()
        return True


def protect_logs(token: str) -> None:
    for name in REDACTED_LOGGERS:
        logger = logging.getLogger(name)
        logger.filters = [f for f in logger.filters if not isinstance(f, Redact)]
        logger.addFilter(Redact(token))


def webapp_url(env: dict[str, str] | None = None, env_file=None) -> str:
    """WEBAPP_URL из окружения или code/app/.env (в Config ядра такого поля нет)."""
    merged = read_env_file(env_file or APP_DIR / ".env")
    merged.update(os.environ if env is None else env)
    return merged.get("WEBAPP_URL", "").strip()


def build_dispatcher(hub, url: str = "") -> Dispatcher:
    dp = Dispatcher()
    dp.include_router(build_router(Context(hub, url)))
    return dp


async def _set_commands(bot: Bot) -> None:
    try:
        await bot.set_my_commands([BotCommand(command=c, description=d) for c, d in COMMANDS])
    except Exception as exc:  # noqa: BLE001 — меню не обязательно
        log.warning("меню команд не установлено: %s", type(exc).__name__)


async def _set_menu_buttons(bot: Bot, allowed: frozenset[int], url: str) -> None:
    """При запуске — чтобы кнопка появилась без повторного /start и обновилась после смены адреса."""
    for chat_id in sorted(allowed):
        await set_menu_button(bot, chat_id, url)


async def _poll_until_stopped(dp: Dispatcher, bot: Bot, **kwargs) -> None:
    """start_polling, отмена которого действительно останавливает опрос.

    Просто отменить start_polling нельзя: свою задачу _polling aiogram ждёт через asyncio.wait, а оно при
    отмене чужие задачи не трогает. В журнале «Polling stopped», а опрос живёт дальше — после смены
    настроек получались два бота и TelegramConflictError. Поэтому отмену превращаем в dp.stop_polling()
    и не выходим, пока опрос не закончился (даже при повторной отмене): иначе запустится второй.
    """
    polling = asyncio.create_task(dp.start_polling(bot, **kwargs))
    try:
        await asyncio.shield(polling)
    except asyncio.CancelledError:
        stopper = None
        while not polling.done():
            if stopper is None or stopper.done():   # пока опрос не поднялся, stop_polling отказывает — повторим
                if stopper is not None:
                    stopper.exception()
                stopper = asyncio.create_task(dp.stop_polling())
            with suppress(asyncio.CancelledError):
                await asyncio.wait({polling}, timeout=0.05)
        if stopper is not None:
            stopper.cancel()                        # опрос мог упасть, не отчитавшись stop_polling
            await asyncio.wait({stopper})
            if not stopper.cancelled():
                stopper.exception()
        if not polling.cancelled():
            polling.exception()                     # забираем: asyncio не напишет в журнал текст с токеном
        raise


async def poll(config: Config, hub, *, handle_signals: bool = False) -> None:
    protect_logs(config.tg_bot_token)
    known = await asyncio.to_thread(hub.active_tg_ids)
    if not known:
        log.warning("ни у кого не привязан Telegram: бот ответит только на приглашение или код первого запуска")
    bot = Bot(token=config.tg_bot_token)
    url = webapp_url() if config.tg_webapp_url is None else config.tg_webapp_url      # из настроек приложения
    dp = build_dispatcher(hub, url)
    background = [asyncio.create_task(_set_commands(bot)),
                  asyncio.create_task(_set_menu_buttons(bot, known, url)),
                  asyncio.create_task(digest.loop(bot, hub)),
                  asyncio.create_task(reminders.loop(bot, hub))]
    try:
        log.info("бот запущен (long polling)")
        await _poll_until_stopped(dp, bot, handle_signals=handle_signals,
                                  allowed_updates=["message", "edited_message", "callback_query"])
    finally:
        for task in background:
            task.cancel()
        with suppress(Exception):
            await bot.session.close()
        log.info("бот остановлен")


async def start_polling(app_state) -> None:
    config: Config = app_state.config
    if not config.tg_bot_token:
        log.warning(NO_TOKEN)
        return
    await poll(config, app_state.access)


def run(config: Config | None = None) -> int:
    config = config or load_config()
    if not logging.getLogger().handlers:
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if config.tg_bot_forced_off:
        log.warning("бот запрещён настройкой TG_BOT_ENABLED=0")     # он работает в другом месте
        return 1
    hub = None
    if config.core_path.is_file():
        from budget.api.app import build_hub      # здесь: api.app сам импортирует модуль бота

        hub = build_hub(config)
        telegram_settings.apply(config, hub.core)
    if not config.tg_bot_token:
        log.warning(NO_TOKEN)
        return 1
    if hub is None:
        print("Нет базы — сначала запусти сервер: python -m budget serve", file=sys.stderr)
        return 1
    try:
        asyncio.run(poll(config, hub, handle_signals=True))
    except KeyboardInterrupt:
        pass
    except Exception as exc:  # noqa: BLE001 — в тексте ошибки может быть токен
        log.error("бот остановился: %s (проверь токен и сеть)", type(exc).__name__)
        return 1
    return 0
