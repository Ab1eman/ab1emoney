"""Команды, свободный текст и кнопки (contract.md §1.2, accounts.md §5). Только личный чат с пользователями ядра.

Каждый апдейт сначала получает контекст бюджета (session.Context). Записывает только владелец бюджета: у viewer и
админа в чужом бюджете соединение открыто на чтение, а команды записи отвечают отказом.
Работа с базой — в отдельном потоке (asyncio.to_thread): сервер в том же цикле не должен ждать.
"""
from __future__ import annotations

import asyncio
import io
import logging
import re
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import CallbackQuery, ErrorEvent, Message

from budget import money, timeutil
from budget.bot import drafts, keyboards, reminders, statements, views
from budget.bot.fmt import MAX_MESSAGE, split_text    # noqa: F401 — split_text раньше брали отсюда
from budget.bot.session import BAD_LINK, PAYLOAD, Context, Gate
from budget.errors import ApiError, ErrorCode
from budget.scope import BudgetCtx
from budget.services import debts, imports, pay, rates, settings

log = logging.getLogger("budget.bot")
MAX_TEXT = 1000
MAX_DRAFTS = 10
WRITE_BUTTON = "Это чужой бюджет — тут только просмотр."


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
        text = exc.message + tail
        if exc.details and exc.details.get("entity") == "budget":
            text += " /budget — выбрать другой."
        return text[:190]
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
    """Кнопка меню только в чате пользователя (не по умолчанию для всех). Без https-адреса меню не трогаем."""
    button = keyboards.menu_button(url)
    if button is None:
        return
    try:
        await bot.set_chat_menu_button(chat_id=chat_id, menu_button=button)
    except Exception as exc:  # noqa: BLE001 — меню не обязательно, а в тексте ошибки может быть токен
        log.warning("кнопка меню не установлена: %s", type(exc).__name__)


def build_router(ctx: Context) -> Router:
    router = Router(name="budget")
    gate = Gate(ctx)
    router.message.outer_middleware(gate)
    router.callback_query.outer_middleware(gate)
    router.edited_message.outer_middleware(gate)

    async def current(message: Message, *, write: bool = False) -> BudgetCtx | None:
        """Активный бюджет автора сообщения. None — уже ответили, почему нельзя."""
        try:
            budget = await ctx.open(message.from_user.id)
        except ApiError as exc:
            await reply(message, error_text(exc))
            return None
        if write and budget.role != "owner":
            await reply(message, await ctx.read_only_text(budget))
            return None
        return budget

    async def show(message: Message, budget: BudgetCtx, text: str, markup=None) -> None:
        """Ответ с цифрами: в чужом бюджете сверху видно, чей он, — свои с чужими не перепутать."""
        if budget.role != "owner":
            text = f"Только просмотр: {await ctx.title(budget)}\n\n{text}"
        await reply(message, text, markup)

    # -------------------------------------------------------------- приглашения (первыми: сюда пускают незнакомых)
    @router.message(F.text.regexp(PAYLOAD))
    async def invite(message: Message):
        try:
            accepted = await ctx.accept(message)
        except ApiError as exc:
            # неверная, просроченная, чужая ссылка — одна фраза; понятные отказы ядра (уже есть вход, лимит
            # попыток) показываем как есть (T5-12, T5-21). Токен никуда не пишем
            known = exc.code in (ErrorCode.IN_USE, ErrorCode.RATE_LIMITED)
            await reply(message, exc.message if known else BAD_LINK)
            return
        if accepted is None:
            return
        user, created = accepted
        found = await asyncio.to_thread(ctx.hub.budgets_of, user)
        if created is None:
            text = "Готово, доступ открыт. /budget — выбрать, чей бюджет смотреть."
        else:
            lead = "Нажми «Открыть» — это твой бюджет." if ctx.webapp_url else "Это твой бюджет. /help — что я умею."
            text = f"Готово. {lead}"
            if len(found) > 1:
                text += "\nЕщё открыт чужой бюджет на просмотр — /budget."
        await reply(message, text, keyboards.webapp(ctx.webapp_url))
        await set_menu_button(message.bot, message.chat.id, ctx.webapp_url)

    # -------------------------------------------------------------- команды
    async def send_help(message: Message) -> None:
        budget = await current(message)
        if budget is None:
            return
        text = views.HELP if budget.role == "owner" else views.VIEW_HELP
        await show(message, budget, text, keyboards.webapp(ctx.webapp_url))

    @router.message(CommandStart())
    async def start(message: Message):
        await send_help(message)
        await set_menu_button(message.bot, message.chat.id, ctx.webapp_url)

    @router.message(Command("help"))
    async def help_(message: Message):
        await send_help(message)

    async def budget_choice(tg_user_id: int) -> tuple[str, list[dict], str | None]:
        """→ (текст, список бюджетов с подписями, public_id активного)."""
        user = await ctx.user(tg_user_id)
        found = await asyncio.to_thread(ctx.hub.budgets_of, user)
        names = await asyncio.to_thread(ctx.owner_names, [b["id"] for b in found])
        for item in found:
            label = item["name"] if item["role"] == "owner" else f"{item['name']} · {names[item['id']]} · просмотр"
            item["label"] = label + (" (закрыт)" if item["status"] != "ok" else "")
        try:
            active = await ctx.open(tg_user_id)
        except ApiError:
            return "Какой бюджет открыть?" if found else "Тебе сейчас не открыт ни один бюджет.", found, None
        chosen = next((b["label"] for b in found if b["id"] == active.public_id), active.name)
        return f"Сейчас: {chosen}\nКакой открыть?", found, active.public_id

    @router.message(Command("budget"))
    async def budget_(message: Message):
        text, found, active = await budget_choice(message.from_user.id)
        await reply(message, text, keyboards.budgets(found, active) if found else None)

    @router.message(Command("onhand"))
    async def onhand(message: Message):
        budget = await current(message)
        if budget is None:
            return
        month = timeutil.current_month()
        await ctx.ensure_months(budget, [month])
        await show(message, budget, await ctx.read(budget, lambda c: views.onhand(c, month)))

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
        budget = await current(message)
        if budget is None:
            return
        await show(message, budget, await ctx.read(budget, lambda c: views.month_text(c, month)))

    @router.message(Command("today"))
    async def today(message: Message):
        budget = await current(message)
        if budget is None:
            return
        await show(message, budget, await ctx.read(budget, lambda c: views.today_text(c, budget.role == "viewer")))

    @router.message(Command("debts"))
    async def debts_(message: Message):
        budget = await current(message)
        if budget is None:
            return
        await show(message, budget, await ctx.read(budget, lambda c: views.debts_text(c, budget.role == "viewer")))

    async def show_person(message: Message, budget: BudgetCtx, person_id: int):
        text, owes = await ctx.read(budget, lambda c: views.person_text(c, person_id, budget.role == "viewer"))
        button = owes and budget.role == "owner"                   # тексты напоминаний — только владельцу (§4)
        await show(message, budget, text, keyboards.remind(budget.public_id, person_id) if button else None)

    @router.message(Command("person", "who"))
    async def person(message: Message, command: CommandObject):
        query = (command.args or "").strip()[:100]
        if not query:
            await reply(message, "Напиши имя: /person Саша")
            return
        budget = await current(message)
        if budget is None:
            return
        found = await ctx.read(budget, lambda c: views.find_people(c, query))
        if not found:
            await show(message, budget, f"Не нашёл «{query}».")
        elif len(found) == 1:
            await show_person(message, budget, found[0]["id"])
        else:
            await show(message, budget, "Кого показать?", keyboards.people(budget.public_id, found))

    @router.message(Command("undo"))
    async def undo(message: Message):
        budget = await current(message, write=True)
        if budget is None:
            return

        def run(conn):
            draft = drafts.last_undoable(conn, message.chat.id)
            if not draft:
                return None
            return drafts.undo(conn, draft)

        try:
            deleted = await ctx.write(budget, run)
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
        budget = await current(message, write=bool(arg))
        if budget is None:
            return
        today_ = str(timeutil.today())
        try:
            if arg in ("auto", "авто", "off"):
                await ctx.write(budget, lambda c: rates.delete_manual(c, today_, drafts.ACTOR))
            elif arg:
                value = parse_rate(arg)
                if value is None:
                    await reply(message, "Курс пиши числом: /rate 87.5")
                    return
                await ctx.write(budget, lambda c: rates.set_manual(c, today_, value, drafts.ACTOR))
        except ApiError as exc:
            await reply(message, "Ручного курса и так нет." if arg in ("auto", "авто", "off") else error_text(exc))
            return
        await show(message, budget, await ctx.read(budget, views.rate_text))

    @router.message(Command("digest"))
    async def digest(message: Message, command: CommandObject):
        arg = (command.args or "").strip().lower()
        budget = await current(message, write=arg != "now")        # настройка сводки — только владельцу
        if budget is None:
            return
        if arg == "now":
            await ctx.ensure_months(budget, views.months_to_prepare())
            period = (await ctx.read(budget, lambda c: settings.get(c, "digest")))["period"]
            own = budget.role == "owner"
            await show(message, budget, await ctx.read(budget, lambda c: views.digest(c, period, with_hints=own, hide=budget.role == "viewer")))
            return
        if arg in ("daily", "weekly", "off"):
            def run(conn):
                value = dict(settings.get(conn, "digest"))
                value["enabled"] = arg != "off"
                if arg != "off":
                    value["period"] = arg
                settings.patch(conn, {"digest": value}, drafts.ACTOR)

            await ctx.write(budget, run)
        value = await ctx.read(budget, lambda c: settings.get(c, "digest"))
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
            await reply(message, "Приложение пока недоступно — напиши администратору, чтобы открыл доступ.")

    # -------------------------------------------------------------- свободный текст
    @router.message(F.text.startswith("/"))
    async def unknown(message: Message):
        await reply(message, "Не знаю такой команды. /help — что я умею.")

    @router.message(F.text)
    async def free_text(message: Message):
        if len(message.text) > MAX_TEXT:
            await reply(message, "Слишком длинно. Пиши короче: по записи на строку.")
            return
        budget = await current(message, write=True)
        if budget is None:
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

        cards, unparsed, cut = await ctx.write(budget, make)
        for ident, text, markup in cards:
            sent = await message.answer(text, reply_markup=markup)
            await ctx.write(budget, lambda c, i=ident, m=sent.message_id: drafts.set_message(c, i, m))
        if cut:
            await reply(message, f"Взял только первые {MAX_DRAFTS} записей.")
        if unparsed:
            await reply(message, f"Не понял: {unparsed}")
        elif not cards:
            await reply(message, "Не понял. Например: «350 кофе» или «дал Саше 3000». /help")

    # -------------------------------------------------------------- выписка файлом
    @router.message(F.document)
    async def statement(message: Message):
        budget = await current(message, write=True)
        if budget is None:
            return
        doc = message.document
        name = doc.file_name or "statement"
        if not name.lower().endswith(statements.SUFFIXES):
            await reply(message, "Из файлов понимаю выписки: PDF Симбанка и XLS Мбанка.")
            return
        if doc.file_size and doc.file_size > imports.MAX_FILE_BYTES:
            await reply(message, f"Файл больше {imports.MAX_FILE_BYTES // 1024 // 1024} МБ — такую выписку не возьму.")
            return
        await reply(message, "Разбираю выписку…")
        buffer = io.BytesIO()
        await message.bot.download(doc, destination=buffer)
        try:
            imp = await ctx.run(budget, imports.create, budget.db, budget.folder, name, buffer.getvalue(), None,
                                drafts.ACTOR)
        except ApiError as exc:
            await reply(message, error_text(exc))
            return
        text, markup = await ctx.read(budget, lambda c: statements.view(c, budget.public_id, imp["id"]))
        await reply(message, text, markup)

    @router.message()
    async def other(message: Message):
        await reply(message, "Понимаю только текст и выписки файлом. /help")

    @router.edited_message()
    async def edited(message: Message):
        # T5-20: правку уже отправленного текста не применяем (карточка могла быть сохранена) — говорим об этом
        await reply(message, "Исправление сообщения не вижу — пришли запись заново новым сообщением.")

    # -------------------------------------------------------------- выбор бюджета
    @router.callback_query(F.data.regexp(r"^b:b[a-z2-7]{12}$"))
    async def budget_button(query: CallbackQuery):
        if query.message is None:
            await query.answer()
            return
        user = await ctx.user(query.from_user.id)
        try:
            await asyncio.to_thread(ctx.hub.set_bot_budget, user, query.data.split(":")[1])
            await ctx.open(query.from_user.id)                     # админ в чужом бюджете — запись в журнал сразу
        except ApiError as exc:
            await query.answer(error_text(exc), show_alert=True)
            return
        text, found, active = await budget_choice(query.from_user.id)
        await redraw(query, text, keyboards.budgets(found, active))
        await query.answer("Выбрано")

    # -------------------------------------------------------------- кнопки черновика
    @router.callback_query(F.data.regexp(r"^d:b[a-z2-7]{12}:\d+:[a-z]+(:[a-z0-9]+)?$"))
    async def draft_button(query: CallbackQuery):
        if query.message is None:
            await query.answer()
            return
        _, public_id, ident, action, *rest = query.data.split(":")
        ident, value = int(ident), rest[0] if rest else ""
        chat_id = query.message.chat.id
        try:
            budget = await ctx.open(query.from_user.id, public_id)   # бюджет кнопки, а не активный
        except ApiError as exc:
            await query.answer(error_text(exc), show_alert=True)
            return
        if budget.role != "owner":
            await query.answer(WRITE_BUTTON, show_alert=True)
            return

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
                return views.recorded(conn, result), keyboards.undo(public_id, ident), "Записал"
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
                if action not in ("typ", "newp") and not value.isdigit():
                    raise drafts.DraftError("Неизвестная кнопка.")
                draft = drafts.edit(conn, draft, action, value)
            return views.card(conn, draft), keyboards.main(conn, draft), ""

        try:
            text, markup, toast = await ctx.write(budget, run)
        except (drafts.DraftError, ApiError) as exc:
            await query.answer(error_text(exc), show_alert=True)
            return
        await redraw(query, text, markup)
        await query.answer(toast or None)

    # -------------------------------------------------------------- кнопки выписки
    async def owner_budget(query: CallbackQuery, public_id: str) -> BudgetCtx | None:
        """Бюджет из кнопки (не активный) и только его владелец; иначе ответ-отказ и None."""
        if query.message is None:
            await query.answer()
            return None
        try:
            budget = await ctx.open(query.from_user.id, public_id)
        except ApiError as exc:
            await query.answer(error_text(exc), show_alert=True)
            return None
        if budget.role != "owner":
            await query.answer(WRITE_BUTTON, show_alert=True)
            return None
        return budget

    async def owner_action(query: CallbackQuery, public_id: str, work):
        """work(conn) → (текст, кнопки, подсказка): перерисовать сообщение с кнопкой."""
        budget = await owner_budget(query, public_id)
        if budget is None:
            return
        try:
            text, markup, toast = await ctx.write(budget, work)
        except (drafts.DraftError, ApiError) as exc:
            await query.answer(error_text(exc), show_alert=True)
            return
        await redraw(query, text, markup)
        await query.answer(toast or None)

    @router.callback_query(F.data.regexp(r"^q:b[a-z2-7]{12}:\d+:\d+:\d+$"))
    async def question_button(query: CallbackQuery):
        _, public_id, import_id, line_id, index = query.data.split(":")
        await owner_action(query, public_id, lambda c: (*statements.answer(
            c, public_id, int(import_id), int(line_id), int(index)), ""))

    @router.callback_query(F.data.regexp(r"^i:b[a-z2-7]{12}:\d+:(ok|no|rb)$"))
    async def import_button(query: CallbackQuery):
        _, public_id, import_id, action = query.data.split(":")
        await owner_action(query, public_id, lambda c: statements.finish(c, public_id, int(import_id), action))

    # -------------------------------------------------------------- напоминания и «как вчера»
    @router.callback_query(F.data.regexp(r"^n:b[a-z2-7]{12}:(pr|in):\d+:(ok|zz)$"))
    async def reminder_button(query: CallbackQuery):
        _, public_id, code, ident, action = query.data.split(":")
        ident = int(ident)
        budget = await owner_budget(query, public_id)
        if budget is None:
            return
        text = query.message.text or ""
        try:
            if action == "zz":
                until = (timeutil.today() + timedelta(days=1)).isoformat()
                await ctx.write(budget, lambda c: reminders.snooze(c, code, ident, text, until))
                await redraw(query, f"{text}\n— напомню завтра")
                await query.answer("Отложено")
            elif code == "in":
                done = await ctx.write(budget, lambda c: reminders.receive_income(c, ident))
                await redraw(query, f"{text}\n— {done}")
                await query.answer("Записал")
            else:
                def make(conn):
                    cards = []
                    for draft_id in reminders.promise_draft(conn, query.message.chat.id, ident):
                        draft = drafts.get(conn, draft_id)
                        cards.append((draft_id, views.card(conn, draft), keyboards.main(conn, draft)))
                    return cards

                cards = await ctx.write(budget, make)
                for draft_id, card_text, markup in cards:
                    sent = await query.message.answer(card_text, reply_markup=markup)
                    await ctx.write(budget, lambda c, i=draft_id, m=sent.message_id: drafts.set_message(c, i, m))
                await redraw(query, f"{text}\n— оформляю возврат ниже")
                await query.answer()
        except (drafts.DraftError, ApiError) as exc:
            await query.answer(error_text(exc), show_alert=True)

    @router.callback_query(F.data.regexp(r"^c:b[a-z2-7]{12}:\d+:(ok|no)$"))
    async def pay_claim_button(query: CallbackQuery):
        _, public_id, ident, action = query.data.split(":")
        budget = await owner_budget(query, public_id)
        if budget is None:
            return
        text = query.message.text or ""
        try:
            if action == "no":
                await ctx.write(budget, lambda c: pay.reject(c, int(ident)))
                await redraw(query, f"{text}\n— не пришли, долг прежний")
                await query.answer("Понял")
                return
            made, account = await ctx.write(budget, lambda c: pay.confirm(c, int(ident), drafts.ACTOR))
            await redraw(query, f"{text}\n— " + (f"возврат записан на «{account}»" if made else
                                                 "этот возврат уже был записан, второй раз не пишу"))
            await query.answer("Записал" if made else "Уже записано")
        except ApiError as exc:
            await query.answer(error_text(exc), show_alert=True)

    @router.callback_query(F.data.regexp(r"^y:b[a-z2-7]{12}:\d+$"))
    async def repeat_button(query: CallbackQuery):
        _, public_id, index = query.data.split(":")
        await owner_action(query, public_id, lambda c: reminders.repeat_apply(c, public_id, int(index)))

    @router.callback_query(F.data.regexp(r"^p:b[a-z2-7]{12}:\d+:(card|rem)$"))
    async def person_button(query: CallbackQuery):
        _, public_id, ident, action = query.data.split(":")
        if query.message is None:
            await query.answer()
            return
        try:
            budget = await ctx.open(query.from_user.id, public_id)   # id людей в бюджетах совпадают
            if action == "card":
                await show_person(query.message, budget, int(ident))
            elif budget.role != "owner":
                await query.answer(WRITE_BUTTON, show_alert=True)
                return
            else:
                data = await ctx.read(budget, lambda c: debts.reminder(c, int(ident)))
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
