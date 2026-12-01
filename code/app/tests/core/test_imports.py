"""Импорт-эндпоинты вместе с модулем B2 на настоящих выписках (только локально, личные данные)."""
from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient

from budget.api.app import create_app
from budget.db import Database
from corelib import make_config

initial = pytest.importorskip("budget.migrate.initial")   # разовый перенос есть только у владельца
API = "/api/v1"
MBANK = initial.STATEMENTS / "mbank.xls"
pytestmark = pytest.mark.skipif(not (MBANK.is_file() and initial.FIXTURE.is_file()),
                                reason="нет выписок (личные данные)")


def _prepared(tmp_path, with_operations: bool) -> tuple[Database, object]:
    """База после переноса; with_operations=False — как будто выписки ещё не загружали."""
    config = make_config(tmp_path)
    database = Database(config.data_dir / "budget.sqlite")
    database.init()
    source = initial.sources_for(config, sheet_snapshot=True, owner_answers=False, labels=None)
    if with_operations:
        initial.run(database, source)
        return database, config
    answers = initial._load(source.seed / "owner_answers.json")
    with database.write() as conn:
        step = initial._Migration(conn, source, initial.Result())
        step.references()
        step.people()
        step.debts(initial.sheet_events(source, answers), initial._load(source.fixture))
        step.plans()
        step.rules()
    return database, config


def _upload(client, path=MBANK, **data):
    return client.post(API + "/imports", files={"file": (path.name, path.read_bytes())}, data=data)


def test_same_statement_after_migration_is_duplicate(tmp_path):
    database, config = _prepared(tmp_path, with_operations=True)
    with TestClient(create_app(config, db=database)) as client:
        response = _upload(client)
        assert response.status_code == 409 and response.json()["error"]["code"] == "duplicate_file"
        assert client.post(API + "/imports/1/rollback").json()["error"]["code"] == "import_state"
        listed = client.get(API + "/imports").json()["items"]
        assert len(listed) == 3 and all(i["lines"] == [] for i in listed)


def test_overlapping_file_gives_only_duplicates(tmp_path):
    """Тот же набор строк в «другом» файле (другой sha256) — всё распознаётся как уже загруженное."""
    database, config = _prepared(tmp_path, with_operations=True)
    with database.write() as conn:
        conn.execute("UPDATE imports SET file_sha256='x' || id")
    with TestClient(create_app(config, db=database)) as client:
        response = _upload(client)
        assert response.status_code == 201, response.text
        counts = response.json()["counts"]
        assert counts["duplicate"] == counts["total"] and counts["new"] == 0 and counts["questions_open"] == 0
        done = client.post(f"{API}/imports/{response.json()['id']}/commit").json()
        assert done["created"] == 0 and done["merged"] == 0


def test_preview_answer_commit_rollback_reupload(tmp_path):
    database, config = _prepared(tmp_path, with_operations=False)

    def count(sql):
        with database.read() as conn:
            return conn.execute(sql).fetchone()[0]

    events_before = count("SELECT COUNT(*) FROM debt_events WHERE deleted_at IS NULL")
    with TestClient(create_app(config, db=database)) as client:
        # ручная запись, которую выписка должна «подхватить», а не задвоить
        mbank = next(a for a in client.get(API + "/accounts").json()["items"] if a["code"] == "mbank")
        preview = _upload(client).json()
        assert preview["status"] == "parsed" and preview["counts"]["new"] > 50
        assert count("SELECT COUNT(*) FROM operations") == 0, "предпросмотр не пишет операций"
        assert (config.data_dir / "imports").is_dir()
        line = next(x for x in preview["lines"] if x["proposed"]["type"] == "expense" and x["fee"] == 0
                    and x["question"] is None and x["decision"] == "new")
        assert client.post(f"{API}/imports/{preview['id']}/discard").json()["status"] == "discarded"

        groceries = next(c["id"] for g in client.get(API + "/categories").json()["items"]
                         for c in g["categories"] if c["code"] == "food.groceries")
        manual = client.post(API + "/operations", json={
            "client_id": str(uuid.uuid4()), "amount": line["amount"], "type": "expense", "account_id": mbank["id"],
            "category_id": groceries, "comment": "записал сам", "ts": line["ts"]})
        assert manual.status_code == 201, manual.text
        manual_id = manual.json()["operation"]["id"]

        again = _upload(client)
        assert again.status_code == 201, again.text
        data = again.json()
        merged = [x for x in data["lines"] if x["decision"] == "merge"]
        assert any(x["merge_with"] and x["merge_with"]["id"] == manual_id for x in merged)
        questions = client.get(f"{API}/imports/{data['id']}?only=questions").json()["lines"]
        assert len(questions) == data["counts"]["questions_open"]
        if questions:
            first = questions[0]
            option = first["question"]["options"][0]["code"]
            answered = client.post(f"{API}/imports/{data['id']}/answers",
                                   json={"answers": [{"line_id": first["line_id"], "choice": option}]})
            assert answered.status_code == 200, answered.text
            assert answered.json()["counts"]["questions_open"] == len(questions) - 1
        bad = client.post(f"{API}/imports/{data['id']}/answers",
                          json={"answers": [{"line_id": data["lines"][0]["line_id"], "choice": "cat:99999"}]})
        assert bad.status_code == 422

        committed = client.post(f"{API}/imports/{data['id']}/commit")
        assert committed.status_code == 200, committed.text
        out = committed.json()
        assert out["created"] > 50 and out["merged"] >= 1
        assert out["import"]["status"] == "committed"
        kept = client.get(f"{API}/operations/{manual_id}").json()
        assert kept["comment"] == "записал сам" and kept["category_id"] == groceries
        assert kept["import_id"] == data["id"] and kept["source"] == "manual"
        assert count("SELECT COUNT(*) FROM operations WHERE deleted_at IS NULL AND status='review'") > 0
        grown = count("SELECT COUNT(*) FROM debt_events WHERE deleted_at IS NULL") - events_before
        from_answers = count("SELECT COUNT(*) FROM debt_events e JOIN operations o ON o.debt_event_id=e.id "
                             "JOIN statement_lines s ON s.id=o.statement_line_id "
                             "WHERE e.source='import' AND s.answered_at IS NOT NULL")
        assert grown == from_answers <= 1, "журнал долгов импортом без ответа владельца не растёт"
        # расходы со счёта сходятся с выпиской: ничего не потерялось и не задвоилось
        total_lines = sum(x["amount"] for x in out["import"]["lines"] if x["decision"] in ("new", "merge"))
        total_ops = count(f"SELECT SUM(amount) FROM operations WHERE deleted_at IS NULL AND account_id={mbank['id']}")
        assert total_lines == total_ops
        assert _upload(client).json()["error"]["code"] == "duplicate_file"
        assert client.post(f"{API}/imports/{data['id']}/commit").json()["error"]["code"] == "import_state"

        back = client.post(f"{API}/imports/{data['id']}/rollback")
        assert back.status_code == 200 and back.json()["status"] == "rolled_back", back.text
        alive = count("SELECT COUNT(*) FROM operations WHERE deleted_at IS NULL")
        assert alive == 1, "осталась только ручная запись"
        assert client.get(f"{API}/operations/{manual_id}").json()["import_id"] is None

        third = _upload(client)
        assert third.status_code == 201, third.text
        redo = client.post(f"{API}/imports/{third.json()['id']}/commit")
        assert redo.status_code == 200, redo.text
        assert redo.json()["created"] >= out["created"]


def test_not_a_statement(tmp_path):
    database, config = _prepared(tmp_path, with_operations=False)
    with TestClient(create_app(config, db=database)) as client:
        response = client.post(API + "/imports", files={"file": ("photo.jpg", b"\xff\xd8\xffnot a statement")})
        assert response.status_code == 415 and response.json()["error"]["code"] == "unsupported_file"
        huge = client.post(API + "/imports", files={"file": ("big.pdf", b"0" * (20 * 1024 * 1024 + 10))})
        assert huge.status_code == 413


def test_import_without_parser_module_says_not_connected(tmp_path, monkeypatch):
    from budget.importer import base

    def stub(*args, **kwargs):
        raise NotImplementedError("B2")

    monkeypatch.setattr(base, "detect", stub)
    database, config = _prepared(tmp_path, with_operations=False)
    with TestClient(create_app(config, db=database)) as client:
        response = client.post(API + "/imports", files={"file": ("a.xls", b"x")})
        assert response.status_code == 501 and response.json()["error"]["code"] == "not_implemented"
        assert "не подключён" in response.json()["error"]["message"]
