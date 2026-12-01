"""Ответы GET на настоящей базе после переноса совпадают по форме с моками."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import shapes
from budget.api.app import create_app
from budget.db import Database
from corelib import add_demo_limits, make_config, needs_real_data

initial = pytest.importorskip("budget.migrate.initial")   # разовый перенос есть только у владельца


@needs_real_data
def test_every_mocked_route_has_the_same_shape(tmp_path):
    config = make_config(tmp_path)
    database = Database(config.data_dir / "budget.sqlite")
    database.init()
    initial.run(database, initial.sources_for(config))
    add_demo_limits(database)           # в моках есть демо-лимиты, владелец своих ещё не задавал
    with TestClient(create_app(config, db=database)) as client:
        client.post("/api/v1/backups")  # в моке есть одна копия

        def get(url: str):
            response = client.get(url)
            return response.status_code, response.json()

        checked, failures = shapes.check_all(get)
    assert checked >= 70
    assert not failures, "\n".join(failures)


def test_write_examples_from_contract_are_accepted_by_models():
    """Все примеры запросов контракта проходят модели, которыми ядро проверяет вход."""
    from budget import schemas as S
    from corelib import EXAMPLES, NO_EXAMPLES, load_json

    if not (EXAMPLES / "index.json").is_file():
        pytest.skip(NO_EXAMPLES)
    index = load_json(EXAMPLES / "index.json")
    requests = [e for e in index if e["file"].endswith(".request.json") and e["model"]]
    assert len(requests) > 30
    for entry in requests:
        getattr(S, entry["model"]).model_validate(load_json(EXAMPLES / entry["file"]))
