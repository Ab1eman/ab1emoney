"""Команды, свободный текст и кнопки (contract.md §1.2). Только личный чат с разрешёнными id.

Работа с базой — в отдельном потоке (asyncio.to_thread): сервер в том же цикле не должен ждать.
"""
from __future__ import annotations

import asyncio
import logging
import re
from decimal import Decimal, InvalidOperation

from aiogram import BaseMiddleware, Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import CallbackQuery, ErrorEvent, Message, TelegramObject

from budget import money, timeutil
from budget.auth.telegram import is_allowed
from budget.bot import drafts, keyboards, views
from budget.errors import ApiError
from budget.services import debts, rates, settings

log = logging.getLogger("budget.bot")
PRIVATE_TEXT = "бот личный"
MAX_TEXT = 1000
MAX_MESSAGE = 4000
MAX_DRAFTS = 10


class Context:
    def __init__(self, db, allowed: frozenset[int], webapp_url: str = "") -> None:
        self.db = db
        self.allowed = allowed
        self.webapp_url = webapp_url

    async def read(self, fn):
        def run():
            with self.db.read() as conn:
                return fn(conn)

        return await asyncio.to_thread(run)

    async def write(self, fn):
        def run():
            with self.db.write() as conn:
                return fn(conn)

        return await asyncio.to_thread(run)

    async def ensure_months(self, months: list[str]) -> None:
        await asyncio.to_thread(views.ensure_months, self.db, months)


class Gate(BaseMiddleware):
    """Чужим — одна строка «бот личный» (один раз за запуск), дальше молчание. В группах — всегда молчание."""

    def __init__(self, allowed: frozenset[int]) -> None:
        self.allowed = allowed
        self.told: set[int] = set()

    async def __call__(self, handler, event: TelegramObject, data: dict):
        user = getattr(event, "from_user", None)
        message = event if isinstance(event, Message) else getattr(event, "message", None)
        chat = getattr(message, "chat", None)
        private = chat is not None and chat.type == "private"
        if user is not None and is_allowed(user.id, self.allowed):
            return await handler(event, data) if private else None
        if user is None:
            return None
        if user.id not in self.told and len(self.told) < 1000:
            self.told.add(user.id)
            # id нужен владельцу, чтобы вписать себя в .env; текст сообщения не пишем
            log.warning("чужой Telegram id %s — не пускаю", user.id)
            if isinstance(event, CallbackQuery):
                await event.answer(PRIVATE_TEXT, show_alert=True)
            elif private:
                await event.answer(PRIVATE_TEXT)
        return None


def split_text(text: str, limit: int = MAX_MESSAGE) -> list[str]:
    parts, current = [], ""
    for line in text.split("\n"):
        if current and len(current) + len(line) + 1 > limit:
            parts.append(current)
            current = ""
        current = f"{current}\n{line}" if current else line[:limit]
    return parts + [current] if current else parts


async def reply(message: Message, text: str, markup=None) -> None:
    chunks = split_text(text)
    for i, chunk in enumerate(chunks):
        await message.answer(chunk, reply_markup=markup if i == len(chunks) - 1 else None)


async def redraw(query: CallbackQuery, text: str, markup=None) -> None:
    try:
        await query.message.edit_text(text, reply_markup=markup)
    except TelegramBadRequest as exc:
        if "not modified" not in str(exc):
            raise


def error_text(exc: Exception) -> str:
    if isinstance(exc, ApiError):
        fields = exc.details.get("fields") if exc.details else None
        tail = " " + "; ".join(str(v) for v in fields.values()) if fields else ""
        return (exc.message + tail)[:190]
    return str(exc)[:190]


def parse_rate(text: str) -> int | None:
    try:
        value = Decimal(text.strip().replace(",", "."))
    except InvalidOperation:
        return None
    if not value.is_finite() or not 1 <= value <= 1000:
        return None
    return int(value * money.RATE_SCALE)


async def set_menu_button(bot: Bot, chat_id: int, url: str) -> None:
    """Кнопка меню только в чате владельца (не по умолчанию для всех). Без https-адреса меню не трогаем."""
    button = keyboards.menu_button(url)
    if button is None:
        return
    try:
        await bot.set_chat_menu_button(chat_id=chat_id, menu_button=button)
    except Exception as exc:  # noqa: BLE001 — меню не обязательно, а в тексте ошибки может быть токен
        log.warning("кнопка меню не установлена: %s", type(exc).__name__)


def build_router(ctx: Context) -> Router:
    router = Router(name="budget")
    gate = Gate(ctx.allowed)
    router.message.outer_middleware(gate)
    router.callback_query.outer_middleware(gate)

    # -------------------------------------------------------------- команды
    @router.message(CommandStart())
    async def start(message: Message):
        await reply(message, views.HELP, keyboards.webapp(ctx.webapp_url))
        await set_menu_button(message.bot, message.chat.id, ctx.webapp_url)

    @router.message(Command("help"))
    async def help_(message: Message):
        await reply(message, views.HELP, keyboards.webapp(ctx.webapp_url))

    @router.message(Command("onhand"))
    async def onhand(message: Message):
        month = timeutil.current_month()
        await ctx.ensure_months([month])
        await reply(message, await ctx.read(lambda c: views.onhand(c, month)))

    @router.message(Command("month"))
    async def month_(message: Message, command: CommandObject):
        month = (command.args or "").strip() or timeutil.current_month()
        try:
            if not re.fullmatch(r"\d{4}-\d{2}", month):
                raise ValueError(month)
            timeutil.parse_month(month)
        except ValueError:
            await reply(message, "Месяц пиши так: /month 2026-11")
            return
        await reply(message, await ctx.read(lambda c: views.month_text(c, month)))

    @router.message(Command("today"))
    async def today(message: Message):
        await reply(message, await ctx.read(views.today_text))

    @router.message(Command("debts"))
    async def debts_(message: Message):
        await reply(message, await ctx.read(views.debts_text))

    async def show_person(message: Message, person_id: int):
        text, owes = await ctx.read(lambda c: views.person_text(c, person_id))
        await reply(message, text, keyboards.remind(person_id) if owes else None)

    @router.message(Command("person", "who"))
    async def person(message: Message, command: CommandObject):
        query = (command.args or "").strip()[:100]
        if not query:
            await reply(message, "Напиши имя: /person Ишен")
            return
        found = await ctx.read(lambda c: views.find_people(c, query))
        if not found:
            await reply(message, f"Не нашёл «{query}».")
        elif len(found) == 1:
            await show_person(message, found[0]["id"])
        else:
            await reply(message, "Кого показать?", keyboards.people(found))

    @router.message(Command("undo"))
    async def undo(message: Message):
        def run(conn):
            draft = drafts.last_undoable(conn, message.chat.id)
            if not draft:
                return None
            return drafts.undo(conn, draft)

        try:
            deleted = await ctx.write(run)
        except (drafts.DraftError, ApiError) as exc:
            await reply(message, error_text(exc))
            return
        if not deleted:
            await reply(message, "Отменять нечего: моих записей нет.")
        else:
            await reply(message, f"Отменил: {views.operation_line(deleted)}")

    @router.message(Command("rate"))
    async def rate(message: Message, command: CommandObject):
        arg = (command.args or "").strip().lower()
        today_ = str(timeutil.today())
        try:
            if arg in ("auto", "авто", "off"):
                await ctx.write(lambda c: rates.delete_manual(c, today_, drafts.ACTOR))
            elif arg:
                value = parse_rate(arg)
                if value is None:
                    await reply(message, "Курс пиши числом: /rate 87.5")
                    return
                await ctx.write(lambda c: rates.set_manual(c, today_, value, drafts.ACTOR))
        except ApiError as exc:
            await reply(message, "Ручного курса и так нет." if arg in ("auto", "авто", "off") else error_text(exc))
            return
        await reply(message, await ctx.read(views.rate_text))

    @router.message(Command("digest"))
    async def digest(message: Message, command: CommandObject):
        arg = (command.args or "").strip().lower()
        if arg == "now":
            await ctx.ensure_months(views.months_to_prepare())
            period = (await ctx.read(lambda c: settings.get(c, "digest")))["period"]
            await reply(message, await ctx.read(lambda c: views.digest(c, period)))
            return
        if arg in ("daily", "weekly", "off"):
            def run(conn):
                value = dict(settings.get(conn, "digest"))
                value["enabled"] = arg != "off"
                if arg != "off":
                    value["period"] = arg
                settings.patch(conn, {"digest": value}, drafts.ACTOR)

            await ctx.write(run)
        value = await ctx.read(lambda c: settings.get(c, "digest"))
        if not value["enabled"]:
            state = "выключена"
        elif value["period"] == "daily":
            state = f"каждый день в {value['time']}"
        else:
            days = ["понедельникам", "вторникам", "средам", "четвергам", "пятницам", "субботам", "воскресеньям"]
            state = f"по {days[value['weekday'] - 1]} в {value['time']}"
        await reply(message, f"Сводка: {state}.\n/digest weekly | daily | off | now")

    @router.message(Command("app"))
    async def app(message: Message):
        markup = keyboards.webapp(ctx.webapp_url)
        if markup:
            await reply(message, "Приложение:", markup)
        else:
            await reply(message, "Адрес приложения не задан (WEBAPP_URL, нужен https).")

    # -------------------------------------------------------------- свободный текст
    @router.message(F.text.startswith("/"))
    async def unknown(message: Message):
        await reply(message, "Не знаю такой команды. /help — что я умею.")

    @router.message(F.text)
    async def free_text(message: Message):
        if len(message.text) > MAX_TEXT:
            await reply(message, "Слишком длинно. Пиши короче: по записи на строку.")
            return

        def make(conn):
            ids, unparsed = drafts.create_from_text(conn, message.chat.id, message.text)
            cards = []
            for ident in ids[:MAX_DRAFTS]:
                draft = drafts.get(conn, ident)
                cards.append((ident, views.card(conn, draft), keyboards.main(conn, draft)))
            for ident in ids[MAX_DRAFTS:]:
                drafts.cancel(conn, drafts.get(conn, ident))
            return cards, unparsed, len(ids) > MAX_DRAFTS

        cards, unparsed, cut = await ctx.write(make)
        for ident, text, markup in cards:
            sent = await message.answer(text, reply_markup=markup)
            await ctx.write(lambda c, i=ident, m=sent.message_id: drafts.set_message(c, i, m))
        if cut:
            await reply(message, f"Взял только первые {MAX_DRAFTS} записей.")
        if unparsed:
            await reply(message, f"Не понял: {unparsed}")
        elif not cards:
            await reply(message, "Не понял. Например: «350 кофе» или «дал Ишену 3000». /help")

    @router.message()
    async def other(message: Message):
        await reply(message, "Понимаю только текст. /help")

    # -------------------------------------------------------------- кнопки черновика
    @router.callback_query(F.data.regexp(r"^d:\d+:[a-z]+(:[a-z0-9]+)?$"))
    async def draft_button(query: CallbackQuery):
        if query.message is None:
            await query.answer()
            return
        _, ident, action, *rest = query.data.split(":")
        ident, value = int(ident), rest[0] if rest else ""
        chat_id = query.message.chat.id

        def run(conn):
            if action == "undo":
                draft = drafts.get(conn, ident)
                if not draft or draft["chat_id"] != chat_id:
                    raise drafts.DraftError("Не нашёл эту запись.")
                deleted = drafts.undo(conn, draft)
                return f"Отменил: {views.operation_line(deleted)}", None, "Отменено"
            try:
                draft = drafts.pending(conn, ident, chat_id)
            except drafts.DraftError as exc:
                stale = drafts.get(conn, ident)
                if stale and stale["chat_id"] == chat_id and stale["status"] == "expired":
                    return f"{exc}\nБыло: {stale['text']}", None, str(exc)  # статус expired сохраняется
                raise
            if draft["message_id"] != query.message.message_id:
                drafts.set_message(conn, ident, query.message.message_id)
                draft["message_id"] = query.message.message_id
            if action == "ok":
                result = drafts.confirm(conn, draft)
                return views.recorded(conn, result), keyboards.undo(ident), "Записал"
            if action == "no":
                drafts.cancel(conn, draft)
                return f"Отменено: {draft['text']}", None, "Отменено"
            screens = {"cats": keyboards.categories, "grps": keyboards.groups, "accs": keyboards.accounts,
                       "ppls": keyboards.persons}
            if action in screens:
                return views.card(conn, draft), screens[action](conn, draft), ""
            if action == "grp" and value.isdigit():
                return views.card(conn, draft), keyboards.group(conn, draft, int(value)), ""
            if action != "back":
                if action != "typ" and not value.isdigit():
                    raise drafts.DraftError("Неизвестная кнопка.")
                draft = drafts.edit(conn, draft, action, value)
            return views.card(conn, draft), keyboards.main(conn, draft), ""

        try:
            text, markup, toast = await ctx.write(run)
        except (drafts.DraftError, ApiError) as exc:
            await query.answer(error_text(exc), show_alert=True)
            return
        await redraw(query, text, markup)
        await query.answer(toast or None)

    @router.callback_query(F.data.regexp(r"^p:\d+:(card|rem)$"))
    async def person_button(query: CallbackQuery):
        _, ident, action = query.data.split(":")
        if query.message is None:
            await query.answer()
            return
        try:
            if action == "card":
                await show_person(query.message, int(ident))
            else:
                data = await ctx.read(lambda c: debts.reminder(c, int(ident)))
                await reply(query.message, "Текст напоминания — перешли сам, я никому не пишу:")
                await reply(query.message, data["text"])
        except ApiError as exc:
            await query.answer(error_text(exc), show_alert=True)
            return
        await query.answer()

    @router.callback_query()
    async def other_button(query: CallbackQuery):
        await query.answer("Кнопка устарела.")

    # -------------------------------------------------------------- ошибки
    @router.errors()
    async def on_error(event: ErrorEvent):
        # только тип: в тексте и трассировке бывают суммы, имена и адрес с токеном
        log.error("ошибка обработки: %s", type(event.exception).__name__)
        update = event.update
        try:
            if update.callback_query:
                await update.callback_query.answer("Что-то пошло не так.", show_alert=True)
            elif update.message:
                await update.message.answer("Что-то пошло не так. Проверь в приложении, записалось ли.")
        except Exception:  # noqa: BLE001 — Telegram недоступен
            log.error("не смог сообщить об ошибке")
        return True

    return router
