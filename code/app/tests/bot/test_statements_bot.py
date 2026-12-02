"""Выписка документом в бот (волна 6): файл → импорт ядра → вопросы кнопками → запись и откат.

Разбор PDF/XLS подменён: parse() отдаёт выдуманные строки, а разметка, вопросы, ответы и запись — настоящие
(services.imports). Имена в строках выдуманные.
"""
from __future__ import annotations

import pytest

from bot_support import OWNER, Tg
from budget.importer import base
from budget.importer.common import with_line_keys
from budget.services import common, imports
from test_accounts_bot import BOB, VIEWER, World, count_rows, fingerprint

STATEMENT = "statement-test.xls"


def rows(account_code: str) -> list[base.StatementRow]:
    def row(ts, amount, who, desc):
        return base.StatementRow(ts=ts, amount=amount, fee=0, counterparty=who, description=desc,
                                 raw={}, line_key="")

    return with_line_keys(account_code, [
        row("2026-12-01T09:00:00+06:00", -45000, "Кафе Тестовое", "Покупка Кафе Тестовое"),
        row("2026-12-01T12:30:00+06:00", -250000, "Т. Тестов", "Перевод Т. Тестов"),
        row("2026-12-01T18:00:00+06:00", 700000, "Неизвестный Плательщик", "Входящий перевод"),
    ])


@pytest.fixture
def fake_parser(monkeypatch):
    monkeypatch.setattr(base, "detect", lambda name, data: base.ParserInfo("mbank_xls", ""))
    monkeypatch.setattr(base, "parse", lambda data, info: rows("mbank"))


@pytest.fixture
def world(db, fake_parser, monkeypatch) -> World:
    world = World(Tg(db))
    world.downloads = []

    async def download(file, destination=None, **kwargs):
        world.downloads.append(file.file_id)
        destination.write(b"fake statement bytes")

    monkeypatch.setattr(world.tg.bot, "download", download)
    return world


def buttons_of(calls) -> dict[str, str]:
    return Tg.buttons(calls)


def settle(world: World, calls, user: int = OWNER):
    """Отвечает первым вариантом на каждый вопрос, пока бот не предложит записать. → кнопки подтверждения."""
    for _ in range(20):
        found = buttons_of(calls)
        asking = [data for data in found.values() if data.startswith("q:")]
        if not asking:
            return found
        calls = world.tg.press(asking[0], 900, user=user)
    raise AssertionError("вопросы не кончаются")


def test_statement_end_to_end_and_rollback(world):
    db = world.db(world.a)
    before = count_rows(db, "operations")
    calls = world.tg.send_file(STATEMENT)
    text = world.tg.texts(calls)
    assert "Разбираю выписку" in text and "Выписка:" in text and "Строк: 3" in text
    assert all(len(data.encode()) <= 64 for data in buttons_of(calls).values())
    found = settle(world, calls)
    assert "✓ Записать" in found and "✗ Отменить" in found
    assert count_rows(db, "operations") == before, "до подтверждения ничего не записано"
    done = world.tg.press(found["✓ Записать"], 900)
    assert "Записано: новых 3, склеено 0." in world.tg.texts(done)
    assert count_rows(db, "operations") == before + 3
    undo = buttons_of(done)["↩ Откатить импорт"]
    assert "Импорт откатан" in world.tg.texts(world.tg.press(undo, 900))
    with db.read() as conn:
        assert common.scalar(conn, "SELECT COUNT(*) FROM operations WHERE deleted_at IS NULL") == before


def test_cancel_writes_nothing_and_file_can_be_sent_again(world):
    db = world.db(world.a)
    before, imports_before = count_rows(db, "operations"), count_rows(db, "imports")
    calls = world.tg.send_file(STATEMENT)
    cancel = next(data for data in buttons_of(calls).values() if data.startswith("i:") and data.endswith(":no"))
    assert "Импорт отменён" in world.tg.texts(world.tg.press(cancel, 900))
    assert "Строк: 3" in world.tg.texts(world.tg.send_file(STATEMENT))       # отменённый черновик освобождает файл
    assert count_rows(db, "operations") == before
    assert count_rows(db, "imports") == imports_before + 2


def test_second_upload_of_a_committed_file_is_refused(world):
    found = settle(world, world.tg.send_file(STATEMENT))
    world.tg.press(found["✓ Записать"], 900)
    assert "уже загружена" in world.tg.texts(world.tg.send_file(STATEMENT))


def test_wrong_file_and_big_file(world):
    assert "PDF Симбанка и XLS Мбанка" in world.tg.texts(world.tg.send_file("photo.png"))
    big = world.tg.send_file(STATEMENT, size=imports.MAX_FILE_BYTES + 1)
    assert "МБ" in world.tg.texts(big) and "Разбираю" not in world.tg.texts(big)
    assert world.downloads == [], "слишком большой файл и чужой формат не скачиваются"


def test_viewer_and_strangers_cannot_import(world):
    before = fingerprint(world.db(world.a))
    assert "только просмотр" in world.tg.texts(world.tg.send_file(STATEMENT, user=VIEWER))
    assert world.tg.send_file(STATEMENT, user=2002) == []
    assert fingerprint(world.db(world.a)) == before
    assert world.downloads == [], "отказ приходит до скачивания файла"


def test_buttons_of_another_budget_do_nothing(world):
    calls = world.tg.send_file(STATEMENT)
    asked = next(data for data in buttons_of(calls).values() if data.startswith(("q:", "i:")))
    before = fingerprint(world.db(world.a)), fingerprint(world.db(world.b))
    assert "недоступен" in world.tg.alerts(world.tg.press(asked, 900, user=BOB))
    assert "только просмотр" in world.tg.alerts(world.tg.press(asked, 900, user=VIEWER))
    assert (fingerprint(world.db(world.a)), fingerprint(world.db(world.b))) == before


def test_answered_question_cannot_be_answered_twice(world):
    calls = world.tg.send_file(STATEMENT)
    asking = [data for data in buttons_of(calls).values() if data.startswith("q:")]
    if not asking:
        pytest.skip("в этих строках разметка обошлась без вопросов")
    world.tg.press(asking[0], 900)
    assert "уже отвечено" in world.tg.alerts(world.tg.press(asking[0], 900))
