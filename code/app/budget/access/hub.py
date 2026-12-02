"""Hub — всё про доступ в одном объекте процесса (app.state.access): core.sqlite, файлы бюджетов, контексты.

Глобальной базы нет: до данных бюджета добираются только через BudgetCtx, который строится здесь после проверки
участия (docs/accounts.md §3.1). API — `budget.access.policy`, бот — `bot_ctx()`, фоновые задачи — `each_budget()`.
"""
from __future__ import annotations

import logging
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from budget.access import budgets, core, users
from budget.access.budgets import Budget
from budget.access.core import CoreDB
from budget.access.registry import Registry
from budget.access.users import User
from budget.config import Config
from budget.errors import ApiError, ErrorCode
from budget.scope import BudgetCtx, use

log = logging.getLogger("budget.access")


class Hub:
    def __init__(self, config: Config) -> None:
        self.config = config
        self.core = CoreDB(core.core_path(config.data_dir))
        self.registry = Registry(config.data_dir)

    # ------------------------------------------------------------ контексты
    def ctx(self, user: User | None, budget: Budget, role: str, channel: str) -> BudgetCtx:
        """viewer и admin_view получают соединение mode=ro: даже ошибочная запись в GET не пройдёт (§3.1)."""
        readonly = role in ("viewer", "admin_view")
        place = self.registry.place(budget.public_id)
        try:
            db = self.registry.open(budget.public_id, readonly=readonly)
        except FileNotFoundError:            # строка в core есть, файла нет: понятный отказ, а не пустая база
            log.error("нет файла бюджета %s", budget.public_id)
            raise budgets.unavailable(budget.public_id) from None
        return BudgetCtx(budget_id=budget.id, public_id=budget.public_id, name=budget.name, role=role, db=db,
                         folder=place.folder, user=user, channel=channel, personal_file=place.personal_file)

    def system_ctx(self, budget: Budget, channel: str = "system") -> BudgetCtx:
        return self.ctx(None, budget, "system", channel)

    def owner_ctx(self, budget: Budget, channel: str = "system") -> BudgetCtx:
        """Контекст от имени владельца бюджета (сводки бота, CLI)."""
        with self.core.read() as conn:
            owner_id = budgets.owner_of(conn, budget.id)
            owner = users.by_id(conn, owner_id) if owner_id else None
        return self.ctx(owner, budget, "owner", channel)

    def each_budget(self, channel: str = "system") -> Iterator[BudgetCtx]:
        """Все рабочие бюджеты по очереди (фоновые задачи §3.7). Ошибка открытия одного не мешает остальным."""
        with self.core.read() as conn:
            items = budgets.all_budgets(conn, "ok")
        for budget in items:
            try:
                yield self.system_ctx(budget, channel)
            except Exception as exc:  # noqa: BLE001
                log.warning("бюджет %s пропущен: %s", budget.public_id, type(exc).__name__)

    @contextmanager
    def using(self, ctx: BudgetCtx):
        with use(ctx):
            yield ctx

    # ------------------------------------------------------------ бюджеты
    def init_budget(self, budget: Budget) -> bool:
        """Миграции и умолчания одного бюджета. Не вышло — status='migration_failed', остальные работают (§1.2)."""
        from budget.services import accounts, bootstrap, categories

        try:
            db = self.registry.open(budget.public_id, readonly=False, create=True)
            db.init()
            ctx = self.system_ctx(budget)
            with use(ctx):
                bootstrap.ensure_defaults(db)                 # только на совсем пустой базе
                with db.write() as conn:                      # «как называю в тексте» и значки — один раз
                    accounts.seed_text_aliases(conn)
                    categories.seed_icons(conn)
            return True
        except Exception as exc:  # noqa: BLE001
            log.error("бюджет %s не открылся (%s) — закрыт до исправления", budget.public_id, type(exc).__name__)
            with self.core.write() as conn:
                budgets.set_status(conn, budget.id, "migration_failed")
            self.registry.forget(budget.public_id)
            return False

    def create_budget(self, conn, name: str, owner_id: int | None, created_by: int | None, channel: str) -> Budget:
        """Строка в core (внутри транзакции conn) + пустая папка. Файл и умолчания — init_budget() после COMMIT."""
        budget = budgets.create_row(conn, name, owner_id, created_by, channel)
        self.registry.folder(budget.public_id).mkdir(parents=True, exist_ok=True)
        return budget

    # ------------------------------------------------------------ бот (B4)
    def bot_user(self, tg_user_id: int) -> User | None:
        """Gate бота: включённый пользователь с этим Telegram id или None (неизвестным — молчание, §5)."""
        with self.core.read() as conn:
            user = users.by_tg(conn, tg_user_id)
        return None if user is None or user.disabled else user

    def bot_ctx(self, tg_user_id: int, public_id: str | None = None) -> BudgetCtx:
        """Контекст апдейта бота: пользователь → bot_budget_id (или явный public_id из callback_data) → роль.

        Неизвестный / отключённый → ApiError forbidden not_invited; нет доступа к бюджету → not_found entity=budget.
        Просмотр админом чужого бюджета пишется в журнал так же, как в API.
        """
        with self.core.read() as conn:
            user = users.by_tg(conn, tg_user_id)
            if user is None or user.disabled:
                raise users.not_invited()
            if public_id is not None:                       # из callback_data: только этот, без подмены
                budget, role = budgets.resolve(conn, user, public_id)
            else:
                chosen = budgets.by_id(conn, user.bot_budget_id) if user.bot_budget_id is not None else None
                try:
                    budget, role = budgets.resolve(conn, user, chosen.public_id if chosen else None)
                except ApiError:                            # активный отозвали или закрыли — назад к своему
                    budget, role = budgets.resolve(conn, user, None)
        if role == "admin_view":
            budgets.note_admin_view(self.core, user, budget, "bot")
        return self.ctx(user, budget, role, "bot")

    def budgets_of(self, user: User) -> list[dict]:
        """/budget в боте: [{id: public_id, name, role, is_default, status}] — как GET /me (у админа и чужие)."""
        with self.core.read() as conn:
            return budgets.list_for(conn, user)

    def active_tg_ids(self) -> frozenset[int]:
        """Telegram id всех включённых пользователей (кнопка меню)."""
        with self.core.read() as conn:
            return users.active_tg_ids(conn)

    @staticmethod
    def run_in(ctx: BudgetCtx, fn, *args, **kwargs):
        """Синхронная работа с базой бюджета в его контексте (audit с user_id, personal.json бюджета).
        Для бота: await asyncio.to_thread(hub.run_in, ctx, fn, …)."""
        with use(ctx):
            return fn(*args, **kwargs)

    def set_bot_budget(self, user: User, public_id: str) -> Budget:
        """/budget в боте: выбрать активный бюджет (свой, где есть участие, или любой у админа)."""
        with self.core.write() as conn:
            budget, _ = budgets.resolve(conn, user, public_id)
            conn.execute("UPDATE users SET bot_budget_id=? WHERE id=?", (budget.id, user.id))
        return budget

    def digest_targets(self) -> list[tuple[BudgetCtx, int]]:
        """Сводки (§5): по каждому рабочему бюджету — (контекст владельца, Telegram id владельца). viewer не получают."""
        out = []
        with self.core.read() as conn:
            rows = conn.execute(
                "SELECT b.*, u.tg_user_id FROM budgets b JOIN memberships m ON m.budget_id=b.id AND m.role='owner' "
                "JOIN users u ON u.id=m.user_id WHERE b.status='ok' AND u.tg_user_id IS NOT NULL "
                "AND u.disabled_at IS NULL ORDER BY b.id").fetchall()
        for r in rows:
            budget = Budget(r["id"], r["public_id"], r["name"], r["status"])
            try:
                out.append((self.owner_ctx(budget, "bot"), r["tg_user_id"]))
            except ApiError:
                continue
        return out

    def reminder_targets(self) -> list[tuple[User, dict, list[BudgetCtx]]]:
        """Напоминания (волна 6, п. 5): включённые пользователи с Telegram → (человек, его настройки, контексты
        бюджетов, где он владелец). Чужие бюджеты (viewer, просмотр админом) напоминаний не дают."""
        from budget.access import user_settings

        out = []
        with self.core.read() as conn:
            people = [u for u in users.all_users(conn) if u.tg_user_id and not u.disabled]
            plan = []
            for user in people:
                settings = user_settings.reminders(conn, user.id)
                owned = [budgets.by_id(conn, r[0]) for r in conn.execute(
                    "SELECT m.budget_id FROM memberships m JOIN budgets b ON b.id=m.budget_id "
                    "WHERE m.user_id=? AND m.role='owner' AND b.status='ok' ORDER BY m.budget_id", (user.id,))]
                plan.append((user, settings, owned))
        for user, settings, owned in plan:
            ctxs = []
            for budget in owned:
                try:
                    ctxs.append(self.ctx(user, budget, "owner", "bot"))
                except ApiError:
                    continue
            out.append((user, settings, ctxs))
        return out

    def require_admin(self, user: User) -> None:
        if not user.is_admin:
            raise ApiError(ErrorCode.FORBIDDEN, "Это может только админ.", {"reason": "admin_only"})

    @property
    def data_dir(self) -> Path:
        return self.config.data_dir
