"""Запуск сервера: бот без токена и временные файлы внутри проекта."""
from __future__ import annotations

import logging
import os
import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from budget.api.app import create_app
from budget.config import PROJECT_ROOT, keep_temp_inside
from corelib import make_config

LINE = "бот выключен: нет токена"


def _started(db, config) -> int:
    with TestClient(create_app(config, db=db)) as client:
        return client.get("/api/v1/health").status_code


def test_bot_enabled_without_token_core_works_and_logs_one_line(db, tmp_path, caplog, monkeypatch):
    from budget.bot import main as bot

    async def must_not_run(state):
        raise AssertionError("бот без токена запускаться не должен")

    monkeypatch.setattr(bot, "start_polling", must_not_run)
    config = make_config(tmp_path, tg_bot_enabled=True, tg_bot_token="")
    with caplog.at_level(logging.INFO, logger="budget"):
        assert _started(db, config) == 200
    about_bot = [r.getMessage() for r in caplog.records if "бот" in r.getMessage().lower()]
    assert about_bot == [LINE]


@pytest.mark.parametrize("enabled,token", [(False, ""), (False, "111111:test-only-not-a-real-token")])
def test_bot_switched_off_says_nothing_and_never_logs_token(db, tmp_path, caplog, enabled, token):
    config = make_config(tmp_path, tg_bot_enabled=enabled, tg_bot_token=token)
    with caplog.at_level(logging.DEBUG, logger="budget"):
        assert _started(db, config) == 200
    assert LINE not in caplog.text
    assert not token or token not in caplog.text


def test_temporary_files_of_tests_stay_inside_the_project(tmp_path):
    """Тестовые базы делаются из настоящих данных: в %TEMP% их быть не должно."""
    inside = (PROJECT_ROOT / "data" / "_tmp").resolve()
    assert tmp_path.resolve().is_relative_to(inside), tmp_path
    with tempfile.TemporaryDirectory() as folder:
        assert Path(folder).resolve().is_relative_to(inside)


def test_app_commands_keep_temporary_files_inside_data_dir(tmp_path, monkeypatch):
    for name in ("TMP", "TEMP", "TMPDIR"):
        monkeypatch.setenv(name, os.environ.get(name, ""))
    monkeypatch.setattr(tempfile, "tempdir", tempfile.tempdir)
    folder = keep_temp_inside(tmp_path / "_tmp")
    assert Path(tempfile.gettempdir()) == folder and os.environ["TEMP"] == str(folder)
    assert (folder / ".gitignore").read_text(encoding="utf-8") == "*\n"
    with tempfile.SpooledTemporaryFile(max_size=1) as spooled:   # так сервер принимает большую выписку
        spooled.write(b"x" * 10)
        spooled.flush()
        assert spooled._rolled
