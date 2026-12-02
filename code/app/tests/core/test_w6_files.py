"""Волна 6, пп. 6–7 — отчёт месяца в Excel и зашифрованная копия для бота (contract.md §4.25–4.26). Без личных данных."""
from __future__ import annotations

import io
import zipfile

import pytest
from fastapi.testclient import TestClient

from accounts_support import ALICE, BOB, VIEWER, make_stand
from budget import scope
from budget.access import budgets, users
from budget.api.app import create_app
from budget.export import monthly
from budget.services import encrypted_backup
from corelib import budget_db, make_config

API = "/api/v1"


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(make_config(tmp_path))) as c:
        yield c


def owner_ctx(client):
    hub = client.app.state.access
    with hub.core.read() as conn:
        admin = users.first_admin(conn)
        budget = budgets.default_for(conn, admin)
    return hub.ctx(admin, budget, "owner", "bot")


def test_month_report_is_one_month_of_one_budget(client):
    category = client.get(API + "/meta").json()["groups"][0]["categories"][0]["id"]
    for n, ts in enumerate(("2026-11-10T10:00:00+06:00", "2026-12-01T08:00:00+06:00")):
        r = client.post(API + "/operations", json={"client_id": f"rep-xlsx-{n:06d}", "amount": -10000 - n,
                                                   "type": "expense", "category_id": category, "ts": ts})
        assert r.status_code == 201
    assert monthly.previous_month() == "2026-11"
    ctx = owner_ctx(client)
    path = monthly.month_report(ctx)
    assert path.is_file() and path.parent == ctx.folder / "exports" and path.name == "report-2026-11-no-details.xlsx"
    from openpyxl import load_workbook

    text = " ".join(str(c.value) for ws in load_workbook(path, read_only=True) for row in ws.iter_rows()
                    for c in row if c.value is not None)
    assert "100" in text or "-100" in text
    viewer = scope.BudgetCtx(**{**ctx.__dict__, "role": "viewer"})
    with pytest.raises(PermissionError):
        monthly.month_report(viewer)


def test_encrypted_backup_needs_a_password_and_round_trips(client, tmp_path):
    ctx = owner_ctx(client)
    assert encrypted_backup.make(ctx) is None                                   # без пароля — выключено
    assert client.get(API + "/settings/backup-password").json() == {"set": False, "changed_at": None}
    assert client.put(API + "/settings/backup-password", json={"password": "short"}).status_code == 422
    state = client.put(API + "/settings/backup-password", json={"password": "correct horse 42"}).json()
    assert state["set"] and state["changed_at"]
    with budget_db(client).read() as conn:
        assert "correct horse" not in "\n".join(conn.iterdump())             # пароль не в базе
    secret_file = ctx.folder / "secrets.json"
    assert secret_file.is_file()
    blob_path = encrypted_backup.make(ctx)
    blob = blob_path.read_bytes()
    assert blob.startswith(encrypted_backup.MAGIC) and b"budget.sqlite" not in blob and b"PK" not in blob[:40]
    plain = encrypted_backup.decrypt(blob, "correct horse 42")
    with zipfile.ZipFile(io.BytesIO(plain)) as zf:
        assert {"budget.sqlite", "manifest.json"} <= set(zf.namelist())
        assert "secrets.json" not in zf.namelist()
    with pytest.raises(encrypted_backup.WrongPassword):
        encrypted_backup.decrypt(blob, "wrong password!")
    with pytest.raises(encrypted_backup.WrongPassword):
        encrypted_backup.decrypt(blob[:-1] + bytes([blob[-1] ^ 1]), "correct horse 42")
    assert "correct horse" not in client.get(API + "/settings/backup-password").text
    assert client.delete(API + "/settings/backup-password").json()["set"] is False
    with budget_db(client).read() as conn:
        notes = [r[0] for r in conn.execute("SELECT diff FROM audit_log WHERE diff LIKE '%backup_password%' ORDER BY id")]
    assert notes == ['{"backup_password": "задан"}', '{"backup_password": "удалён"}']
    assert encrypted_backup.make(ctx) is None


def test_files_are_per_budget_and_owner_only(tmp_path):
    stand = make_stand(tmp_path)
    try:
        body = {"password": "alice secret 1"}
        assert stand.call("PUT", "/settings/backup-password", VIEWER, stand.a, json=body).status_code == 403
        assert stand.call("PUT", "/settings/backup-password", BOB, stand.a, json=body).status_code == 404
        assert stand.call("PUT", "/settings/backup-password", ALICE, stand.a, json=body).status_code == 200
        assert stand.ok("GET", "/settings/backup-password", BOB, stand.b)["set"] is False
        assert stand.call("GET", "/settings/backup-password", VIEWER, stand.a).status_code == 403
        targets = {u.tg_user_id: ctxs for u, _, ctxs in stand.hub.reminder_targets()}
        assert encrypted_backup.make(targets[BOB][0]) is None                 # у Боба пароля нет
        assert encrypted_backup.make(targets[ALICE][0]).is_file()
    finally:
        stand.close()
