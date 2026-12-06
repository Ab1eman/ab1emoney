"""Файлы от бота (волна 6): отчёт 1-го числа и зашифрованная копия раз в неделю.

Получатель — личный чат владельца бюджета; файл после отправки удаляется (и после сбоя тоже); в подписи нет
пароля и сумм; при постоянном сбое — не больше трёх попыток.
"""
from __future__ import annotations

import re

from bot_support import OWNER
from test_accounts_bot import BOB, VIEWER
from test_reminders_bot import documents, settings_of, tick, world  # noqa: F401 — фикстура world

FIRST = "2026-12-01T09:05:00+06:00"
SUNDAY = "2026-12-06T09:05:00+06:00"
PASSWORD = "пароль-для-тестов-12345"


def exports(world, user: int = OWNER):
    folder = world.hub.bot_ctx(user).folder / "exports"
    return sorted(folder.glob("*")) if folder.is_dir() else []


def set_password(world, password: str | None) -> None:
    from budget.services import encrypted_backup

    encrypted_backup.set_password(world.hub.bot_ctx(OWNER).folder, password)


def only_files(world) -> None:
    """Выключить обычные напоминания, чтобы считать только файлы."""
    for who in (OWNER, BOB):
        settings_of(world, who, promises=False, incomes=False, obligations=False, credit=False)


def test_month_report_goes_on_the_first_to_owners_only(world, set_now):
    only_files(world)
    set_now(FIRST)
    assert tick(world) == 1           # у Боба бюджет пуст — отчёт ему не шлём (T5-18)
    sent = documents(world)
    assert {d.chat_id for d in sent} == {OWNER} and VIEWER not in {d.chat_id for d in sent}
    for d in sent:
        assert d.caption.startswith("Отчёт за ноябрь 2026")
        assert not re.search(r"\d", d.caption.replace("2026", "")), "в подписи нет сумм"
    assert exports(world) == [] and exports(world, BOB) == [], "файл после отправки удалён"
    assert tick(world) == 0, "за месяц один раз"
    set_now("2026-12-02T09:05:00+06:00")
    assert tick(world) == 0 and len(documents(world)) == 1, "в тот же месяц повторно не шлём"


def test_month_report_can_be_switched_off(world, set_now):
    only_files(world)
    for who in (OWNER, BOB):
        settings_of(world, who, month_report=False)
    set_now(FIRST)
    assert tick(world) == 0 and not documents(world)


def test_weekly_backup_needs_a_password_and_hides_it(world, set_now):
    only_files(world)
    settings_of(world, OWNER, month_report=False)             # 6-е ещё в окне догона отчёта — здесь считаем копию
    set_now(SUNDAY)
    assert tick(world) == 1 and not documents(world), "без пароля копии нет, только одно сообщение об этом (T5-25)"
    assert tick(world) == 0, "сообщение — раз в неделю"
    set_password(world, PASSWORD)
    assert tick(world) == 1
    (sent,) = documents(world)
    assert sent.chat_id == OWNER and "decrypt-backup" in sent.caption
    assert PASSWORD not in sent.caption and not re.search(r"\d", sent.caption)
    assert exports(world) == [], "зашифрованная копия после отправки удалена"
    assert tick(world) == 0, "за неделю одна"
    set_now("2026-12-07T09:05:00+06:00")
    assert tick(world) == 0 and len(documents(world)) == 1, "только по воскресеньям"


def test_backup_switch_and_password_removal(world, set_now):
    only_files(world)
    set_password(world, PASSWORD)
    settings_of(world, OWNER, weekly_backup=False)
    settings_of(world, OWNER, month_report=False)
    set_now(SUNDAY)
    assert tick(world) == 0 and not documents(world)
    settings_of(world, OWNER, weekly_backup=True)
    set_password(world, None)                                 # пароль удалили — функция выключена, остаётся одно сообщение
    assert tick(world) == 1 and not documents(world)


def test_failed_send_still_removes_the_file_and_stops_after_three_tries(world, set_now, monkeypatch, caplog):
    only_files(world)
    settings_of(world, OWNER, month_report=False)
    set_password(world, PASSWORD)
    set_now(SUNDAY)
    attempts = []

    async def boom(chat_id, document, **kwargs):
        attempts.append(document.path)
        raise RuntimeError("пароль и суммы в тексте ошибки")

    monkeypatch.setattr(world.tg.bot, "send_document", boom)
    for _ in range(6):
        tick(world)
    assert len(attempts) == 3, "при постоянном сбое — три попытки, а не новая копия каждые полминуты"
    assert exports(world) == [], "после сбоя файл тоже удалён"
    assert "RuntimeError" in caplog.text and PASSWORD not in caplog.text and "суммы" not in caplog.text
    assert not documents(world)
