"""Примеры API аккаунтов (docs/examples/accounts, contract.md §4.19) проходят модели; схема core в примерах = код."""
from __future__ import annotations

import json

import pytest
from pydantic import TypeAdapter

from budget import schemas as S
from budget.db import CORE_SQL_DIR
from corelib import EXAMPLES, NO_EXAMPLES

FOLDER = EXAMPLES / "accounts"


def _model(name: str):
    return S.Page[getattr(S, name[5:-1])] if name.startswith("Page[") else getattr(S, name)


def test_every_accounts_example_matches_its_model():
    if not (FOLDER / "index.json").is_file():
        pytest.skip(NO_EXAMPLES)
    index = json.loads((FOLDER / "index.json").read_text(encoding="utf-8"))
    assert {e["file"] for e in index} == {p.name for p in FOLDER.glob("*.json")} - {"index.json"}
    for entry in index:
        data = json.loads((FOLDER / entry["file"]).read_text(encoding="utf-8"))
        TypeAdapter(_model(entry["model"])).validate_python(data)


def test_core_schema_example_is_the_code():
    if not (FOLDER / "core_schema.sql").is_file():
        pytest.skip(NO_EXAMPLES)
    example = (FOLDER / "core_schema.sql").read_text(encoding="utf-8").split("\n", 1)[1]
    assert example == (CORE_SQL_DIR / "C001_init.sql").read_text(encoding="utf-8")
