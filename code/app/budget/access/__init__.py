"""Аккаунты: пользователи, бюджеты, участие, приглашения (docs/accounts.md).

Только этот пакет открывает core.sqlite. Сервисы бюджета (budget/services/**) его не импортируют.
Точка входа процесса — `Hub` (app.state.access); маршруты — `policy`; бот — `Hub.bot_ctx()`.
"""
from budget.access.hub import Hub
from budget.access.policy import policy

__all__ = ["Hub", "policy"]
