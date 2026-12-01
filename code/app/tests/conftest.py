"""Общие фикстуры pytest (создано C0; владелец — B1).

Договорённости:
* тесты не трогают data/budget.sqlite — только tmp_path (BUDGET_DATA_DIR=tmp_path);
* эталонные цифры — docs/fixtures/seed/check.json; golden-ответы — docs/fixtures/api/*.json;
* папки: tests/core (B1), tests/importer (B2), tests/bot (B4), tests/export (B5);
* тестовые базы делаются из настоящих данных, поэтому ВСЕ временные файлы тестов (tmp_path,
  tempfile, дочерние процессы) — внутри проекта, в data/_tmp/run-<pid>, и удаляются после прогона.
"""
import os
import shutil
import tempfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[3]
DOCS = PROJECT_ROOT / "docs"
SEED = DOCS / "fixtures" / "seed"
GOLDEN = DOCS / "fixtures" / "api"

# своя папка на каждый прогон: два прогона одновременно друг другу не мешают
TMP_ROOT = PROJECT_ROOT / "data" / "_tmp"
RUN_TMP = TMP_ROOT / f"run-{os.getpid()}"
RUN_TMP.mkdir(parents=True, exist_ok=True)
if not (TMP_ROOT / ".gitignore").is_file():
    (TMP_ROOT / ".gitignore").write_text("*\n", encoding="utf-8")
for _name in ("TMP", "TEMP", "TMPDIR"):
    os.environ[_name] = str(RUN_TMP)
os.environ.pop("PYTEST_DEBUG_TEMPROOT", None)     # иначе pytest увёл бы tmp_path в другое место
tempfile.tempdir = str(RUN_TMP)


def pytest_unconfigure(config):
    shutil.rmtree(RUN_TMP, ignore_errors=True)
