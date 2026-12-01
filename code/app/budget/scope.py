"""Контекст бюджета (docs/accounts.md §3.1): чей файл сейчас открыт и кто действует.

`current_budget` ставится там, где идёт работа с данными бюджета: `api/common.read()/write()` (в потоке маршрута),
обёртка апдейта бота, фоновые задачи, команды CLI. Без контекста `personal.load()` и `services.common.audit()`
бросают исключение — «общего бюджета по умолчанию» нет.

Модуль без зависимостей от остального приложения: его импортируют personal.py и services/common.py.
"""
from __future__ import annotations

import contextvars
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator

ROLES = ("owner", "viewer", "admin_view", "system")


class NoBudgetContext(RuntimeError):
    """Обращение к данным бюджета вне контекста — ошибка программы, не пользователя."""


@dataclass(frozen=True)
class BudgetCtx:
    budget_id: int
    public_id: str
    name: str
    role: str                         # owner | viewer | admin_view | system
    db: Any                           # budget.db.Database; для viewer/admin_view — readonly
    folder: Path                      # DATA_DIR/budgets/<public_id>/ — фото, импорты, выгрузки, копии
    user: Any = None                  # budget.access.users.User; None — система
    channel: str = "web"              # web | miniapp | bot | system | migration | import
    personal_file: Path | None = None  # None → folder/personal.json
    extra: dict = field(default_factory=dict, compare=False)

    @property
    def user_id(self) -> int | None:
        return None if self.user is None else self.user.id

    @property
    def readonly(self) -> bool:
        return self.role in ("viewer", "admin_view")

    @property
    def personal_path(self) -> Path:
        return self.personal_file if self.personal_file is not None else self.folder / "personal.json"


current_budget: contextvars.ContextVar[BudgetCtx | None] = contextvars.ContextVar("current_budget", default=None)


def current() -> BudgetCtx | None:
    return current_budget.get()


def require(what: str = "данные бюджета") -> BudgetCtx:
    ctx = current_budget.get()
    if ctx is None:
        raise NoBudgetContext(f"{what} без контекста бюджета")
    return ctx


@contextmanager
def use(ctx: BudgetCtx) -> Iterator[BudgetCtx]:
    token = current_budget.set(ctx)
    try:
        yield ctx
    finally:
        current_budget.reset(token)
