"""/settings/telegram — токен бота, адрес Mini App, сводка (п. 25). Только админ (docs/accounts.md §3.2, §5).

Токен только принимается: ни в ответах, ни в журналах, ни в базе его нет. Повторы запросов здесь не
запоминаются (не api.write). Менять токен изнутри Mini App нельзя: её вход сам держится на нём.
Настройки бота — уровень сервера (core.instance_settings); сводка — настройка выбранного бюджета.
"""
from __future__ import annotations

from fastapi import APIRouter, Request
from starlette.concurrency import run_in_threadpool

from budget import schemas as S, scope
from budget.access import telegram_settings
from budget.access.policy import policy
from budget.api import common as api
from budget.errors import ApiError, ErrorCode
from budget.services import settings

router = APIRouter()


async def verify_with_telegram(token: str) -> str | None:
    """getMe → имя бота. Тексты ошибок библиотеки не используются: в них бывает адрес с токеном."""
    from aiogram import Bot
    from aiogram.exceptions import TelegramNotFound, TelegramUnauthorizedError
    from aiogram.utils.token import TokenValidationError

    from budget.bot.main import protect_logs

    protect_logs(token)
    rejected = ApiError(ErrorCode.INVALID_TOKEN, "Телеграм этот токен не принял. Проверь его в @BotFather.")
    try:
        bot = Bot(token=token)
    except TokenValidationError:
        raise rejected from None
    try:
        return (await bot.get_me(request_timeout=15)).username
    except (TelegramUnauthorizedError, TelegramNotFound):
        raise rejected from None
    except Exception:  # noqa: BLE001
        raise ApiError(ErrorCode.TELEGRAM_UNAVAILABLE,
                       "Не получилось связаться с Телеграмом. Токен не сохранён — попробуй ещё раз.") from None
    finally:
        await bot.session.close()


def _not_from_miniapp(request: Request) -> None:
    if api.actor_of(request) == "miniapp":
        raise ApiError(ErrorCode.FORBIDDEN, "Это меняется только в приложении на сайте, не внутри Телеграма.",
                       {"reason": "web_only"})


def _view(request: Request) -> dict:
    state = request.app.state
    hub = state.access
    ctx = getattr(request.state, "ctx", None)
    with hub.core.read() as core_conn:
        if ctx is None:
            return telegram_settings.view(core_conn, None, state.config, state.bot.status())
        with scope.use(ctx), ctx.db.read() as conn:
            return telegram_settings.view(core_conn, conn, state.config, state.bot.status())


async def _applied(request: Request, restart: bool):
    state = request.app.state
    await run_in_threadpool(telegram_settings.apply, state.config, state.access.core)
    if restart:
        await state.bot.restart()
    return api.respond(S.TelegramSettingsOut, await run_in_threadpool(_view, request))


def _save_token(request: Request, token: str, username: str | None) -> None:
    user = request.state.user
    with request.app.state.access.core.write() as conn:
        telegram_settings.save_token(conn, api.config_of(request), token, username, user.id, api.actor_of(request))


@router.get("/settings/telegram", dependencies=[policy("admin")])
def get_telegram(request: Request):
    return api.respond(S.TelegramSettingsOut, _view(request))


@router.put("/settings/telegram/token", dependencies=[policy("admin")])
async def set_token(request: Request, body: S.TelegramTokenIn):
    _not_from_miniapp(request)
    token = telegram_settings.check_token_format(body.token.get_secret_value())
    username = await request.app.state.verify_token(token)
    await run_in_threadpool(_save_token, request, token, username)
    return await _applied(request, restart=True)


@router.delete("/settings/telegram/token", dependencies=[policy("admin")])
async def delete_token(request: Request):
    _not_from_miniapp(request)
    await run_in_threadpool(_save_token, request, "", None)
    return await _applied(request, restart=True)


@router.patch("/settings/telegram", dependencies=[policy("admin")])
async def patch_telegram(request: Request, body: S.TelegramSettingsPatch):
    changes = api.sent(body)
    digest = changes.pop("digest", None)

    def save() -> None:
        user = request.state.user
        with request.app.state.access.core.write() as conn:
            telegram_settings.patch(conn, changes, user.id, api.actor_of(request))
        if digest is not None:              # сводка — своя у бюджета (у админа — выбранного)
            with api.writing(request) as conn:
                settings.patch(conn, {"digest": digest}, api.actor_of(request))

    await run_in_threadpool(save)
    # сводку бот читает из базы сам; остальное он берёт при запуске
    return await _applied(request, restart=bool(changes))
