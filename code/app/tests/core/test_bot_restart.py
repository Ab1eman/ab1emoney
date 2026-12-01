"""Перезапуск бота на настоящем aiogram: подменена только сеть.

В бою после смены токена старый опрос оставался жить, и Telegram отвечал Conflict: отмена
`Dispatcher.start_polling` не отменяет его внутреннюю задачу `_polling`. Тесты, подменяющие весь
start_polling, этого не видят — поэтому здесь настоящие Dispatcher, poll() и BotSupervisor.

Ни фикстур, ни данных владельца не нужно: идёт и в чистом клоне репозитория.
"""
from __future__ import annotations

import asyncio
import types

import pytest
from aiogram import Bot
from aiogram.client.session.base import BaseSession
from aiogram.exceptions import TelegramUnauthorizedError
from aiogram.methods import GetMe, GetUpdates, SetMyCommands
from aiogram.types import User

from budget import bot_supervisor
from budget.bot import main as bot_main
from corelib import make_config

TOKENS = tuple(f"{number}:{'x' * 35}" for number in (111111, 222222, 333333))


class Network:
    """Что «видит Telegram»: кто сейчас ждёт getUpdates."""

    def __init__(self) -> None:
        self.waiting: list[str] = []
        self.most_at_once = 0
        self.asked: list[str] = []
        self.bad_tokens: set[str] = set()
        self.stubborn = 0.0     # на сколько секунд запрос переживает отмену (медленная остановка)


class FakeSession(BaseSession):
    def __init__(self, network: Network) -> None:
        super().__init__()
        self.network = network

    async def make_request(self, bot, method, timeout=None):
        net = self.network
        if isinstance(method, GetMe):
            await asyncio.sleep(0.01)
            if bot.token in net.bad_tokens:
                raise TelegramUnauthorizedError(method=method, message="Unauthorized")
            return User(id=bot.id, is_bot=True, first_name="Проба", username="probe_bot")
        if isinstance(method, SetMyCommands):
            return True
        assert isinstance(method, GetUpdates), method
        net.waiting.append(bot.token)
        net.asked.append(bot.token)
        net.most_at_once = max(net.most_at_once, len(net.waiting))
        try:
            await asyncio.sleep(0.02)
            return []
        except asyncio.CancelledError:
            if net.stubborn:
                await asyncio.sleep(net.stubborn)
            raise
        finally:
            net.waiting.remove(bot.token)

    async def stream_content(self, *args, **kwargs):  # pragma: no cover - не используется
        yield b""

    async def close(self) -> None:
        return None


@pytest.fixture
def network(monkeypatch):
    net = Network()
    monkeypatch.setattr(bot_main, "Bot", lambda token: Bot(token=token, session=FakeSession(net)))
    return net


@pytest.fixture
def state(tmp_path):
    config = make_config(tmp_path)
    config.tg_bot_enabled, config.tg_bot_forced_off = True, False
    config.tg_bot_token, config.tg_allowed_user_ids, config.tg_webapp_url = TOKENS[0], frozenset({1}), ""
    from budget.api.app import build_hub

    hub = build_hub(config)                # глобальной базы нет: бот берёт всё из app_state.access (B6)
    return types.SimpleNamespace(config=config, access=hub)


async def until(condition, seconds: float = 3.0) -> None:
    for _ in range(int(seconds / 0.01)):
        if condition():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("не дождался")


async def assert_silent(network: Network) -> None:
    """Опрос закончился совсем: новых getUpdates нет и ни одной брошенной задачи."""
    before = len(network.asked)
    await asyncio.sleep(0.2)
    assert len(network.asked) == before and network.waiting == []
    left = [t.get_coro().__qualname__ for t in asyncio.all_tasks() if t is not asyncio.current_task()]
    assert left == []


def test_after_a_token_change_only_the_new_bot_polls(network, state):
    async def scenario():
        supervisor = bot_supervisor.BotSupervisor(state)
        supervisor.start()
        await until(lambda: len(network.asked) >= 3)
        for token in TOKENS[1:]:
            state.config.tg_bot_token = token
            await supervisor.restart()
            mark = len(network.asked)
            await until(lambda: len(network.asked) >= mark + 5)
            assert set(network.asked[mark:]) == {token}
            assert supervisor.status() == ("running", None)
        assert network.most_at_once == 1
        assert await supervisor.stop()
        await assert_silent(network)

    asyncio.run(scenario())


def polling_tasks() -> list[asyncio.Task]:
    """Живые внутренние задачи опроса aiogram — именно они разговаривают с Telegram."""
    return [t for t in asyncio.all_tasks() if t.get_coro().__qualname__ == "Dispatcher._polling" and not t.done()]


def test_three_rounds_of_new_token_off_and_on_leave_one_poller(network, state, caplog):
    caplog.set_level("INFO", logger="budget.bot")

    async def scenario():
        supervisor = bot_supervisor.BotSupervisor(state)
        supervisor.start()
        await until(lambda: network.waiting)
        old: list[asyncio.Task] = []
        for token in (TOKENS[1], TOKENS[2], TOKENS[0]):
            for change in ({"tg_bot_token": token}, {"tg_bot_enabled": False}, {"tg_bot_enabled": True}):
                before = [supervisor.task, *polling_tasks()] if supervisor.task else []
                for name, value in change.items():
                    setattr(state.config, name, value)
                await supervisor.restart()
                old += before
                assert all(task.done() for task in old), change          # прежние отменены и закончились
                if not state.config.tg_bot_enabled:
                    assert supervisor.task is None and polling_tasks() == []
                    continue
                mark = len(network.asked)
                await until(lambda: len(network.asked) >= mark + 3)
                assert len(polling_tasks()) == 1 and set(network.asked[mark:]) == {token}, change
        first = supervisor.task
        supervisor.start()                                              # лишний start() второго не заводит
        await asyncio.sleep(0.1)
        assert supervisor.task is first and len(polling_tasks()) == 1 and network.most_at_once == 1
        assert await supervisor.stop()
        await assert_silent(network)

    asyncio.run(scenario())
    lines = [r.getMessage() for r in caplog.records if r.name == "budget.bot"]
    assert lines.count("бот запущен (long polling)") == lines.count("бот остановлен") == 7


@pytest.mark.parametrize("steps", range(8))
def test_stopping_a_bot_that_is_only_starting(network, state, steps):
    """Настройки сохраняют дважды подряд: отмена приходит, пока опрос ещё поднимается."""

    async def scenario():
        supervisor = bot_supervisor.BotSupervisor(state)
        supervisor.start()
        for _ in range(steps):
            await asyncio.sleep(0)
        assert await asyncio.wait_for(supervisor.stop(), 5)
        await assert_silent(network)

    asyncio.run(scenario())


def test_slow_stop_never_gives_two_pollers(network, state, monkeypatch):
    monkeypatch.setattr(bot_supervisor, "STOP_TIMEOUT", 0.1)

    async def scenario():
        supervisor = bot_supervisor.BotSupervisor(state)
        supervisor.start()
        await until(lambda: network.waiting)
        network.stubborn = 0.6
        state.config.tg_bot_token = TOKENS[1]
        for _ in range(2):                      # второй раз — повторная отмена того же старого бота
            await supervisor.restart()
            assert supervisor.status() == ("error", "old_bot_still_running")
        await until(lambda: supervisor.task.done())
        network.stubborn = 0.0
        await assert_silent(network)
        assert TOKENS[1] not in network.asked   # пока старый был жив, новый не запускался
        await supervisor.restart()
        await until(lambda: TOKENS[1] in network.asked)
        assert network.most_at_once == 1 and supervisor.status() == ("running", None)
        assert await supervisor.stop()
        await assert_silent(network)

    asyncio.run(scenario())


def test_rejected_token_is_an_error_without_leftovers(network, state):
    network.bad_tokens.add(TOKENS[0])

    async def scenario():
        supervisor = bot_supervisor.BotSupervisor(state)
        supervisor.start()
        await until(lambda: supervisor.task.done())
        assert supervisor.status() == ("error", "TelegramUnauthorizedError")
        await assert_silent(network)
        state.config.tg_bot_token = TOKENS[1]
        await supervisor.restart()
        await until(lambda: len(network.asked) >= 3)
        assert set(network.asked) == {TOKENS[1]} and supervisor.status() == ("running", None)
        assert await supervisor.stop()

    asyncio.run(scenario())
