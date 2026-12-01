"""Бот внутри процесса сервера: запуск, остановка и перезапуск после смены настроек.

Двух опрашивающих одновременно не бывает (иначе Telegram отвечает Conflict): новый запускается только
после того, как старый действительно остановился.
"""
from __future__ import annotations

import asyncio
import logging

log = logging.getLogger("budget.api")
STOP_TIMEOUT = 15
NO_TOKEN_LINE = "бот выключен: нет токена"


class BotSupervisor:
    def __init__(self, state) -> None:
        self.state = state
        self.task: asyncio.Task | None = None
        self.error: str | None = None
        self.lock = asyncio.Lock()

    def start(self) -> None:
        if self.task and not self.task.done():
            return                      # не больше одного опроса: сменить настройки — только через restart()
        config = self.state.config
        self.error = None
        if not config.tg_bot_enabled:
            return
        if not config.tg_bot_token:
            log.warning(NO_TOKEN_LINE)
            return
        self.task = asyncio.create_task(self._run())

    async def _run(self) -> None:
        from budget.bot import main as bot

        try:
            await bot.start_polling(self.state)
        except NotImplementedError:
            self.error = "not_ready"
            log.warning("бот ещё не готов — сервер работает без него")
        except Exception as exc:  # noqa: BLE001 — в тексте ошибки может быть токен: только вид ошибки
            self.error = type(exc).__name__
            log.error("бот остановился: %s", self.error)

    async def stop(self) -> bool:
        """True — старый бот точно остановлен."""
        task = self.task
        if task and not task.done():
            task.cancel()
            await asyncio.wait({task}, timeout=STOP_TIMEOUT)
            if not task.done():
                return False
        self.task = None
        return True

    async def restart(self) -> None:
        async with self.lock:
            if not await self.stop():
                self.error = "old_bot_still_running"
                log.error("старый бот не остановился — новый не запускаю")
                return
            self.start()
        await asyncio.sleep(0)      # дать новой задаче начать: сразу видно, если токен не принят

    def status(self) -> tuple[str, str | None]:
        """→ (running | no_token | disabled | error, пояснение)."""
        config = self.state.config
        if config.tg_bot_forced_off:
            return "disabled", "запрещён настройкой сервера TG_BOT_ENABLED=0"
        if not config.tg_bot_enabled:
            return "disabled", None
        if not config.tg_bot_token:
            return "no_token", None
        if self.error:
            return "error", self.error
        if self.task and not self.task.done():
            return "running", None
        return "error", "бот остановлен"
