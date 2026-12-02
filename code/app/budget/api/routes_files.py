"""GET /export/xlsx (книгу строит budget.export.xlsx, часть B5), /backups."""
from __future__ import annotations

from fastapi import APIRouter, Query, Request
from fastapi.responses import FileResponse

from budget import schemas as S, timeutil
from budget.access.policy import policy
from budget.api import common as api
from budget.errors import ApiError, ErrorCode
from budget.services import backup, common, encrypted_backup, plan, settings

router = APIRouter()
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@router.get("/export/xlsx", dependencies=[policy("owner")])
def export_xlsx(request: Request, month_from: str | None = Query(None, alias="from"),
                month_to: str | None = Query(None, alias="to"), details: bool = True):
    """Без from/to — вся история; details=false — без сырых строк выписки и длинных номеров."""
    month_from = plan.check_month(month_from, "from") if month_from else None
    month_to = plan.check_month(month_to, "to") if month_to else None
    if month_from and month_to and month_from > month_to:
        raise common.invalid({"from": "начало позже конца"})
    suffix = "" if details else "-no-details"
    target = api.folder_of(request) / "exports" / f"budget-{timeutil.today()}{suffix}.xlsx"
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        from budget.export.xlsx import build_workbook

        with api.reading(request) as conn:
            path = build_workbook(conn, month_from, month_to, target, today=timeutil.today(), bank_details=details)
    except (ImportError, NotImplementedError) as exc:
        raise ApiError(ErrorCode.NOT_IMPLEMENTED, "Выгрузка в Excel ещё не готова.") from exc
    return FileResponse(path, media_type=XLSX, filename=target.name, headers={"Cache-Control": "no-store"})


@router.get("/backups", dependencies=[policy("owner")])
def list_backups(request: Request):
    return api.respond(S.BackupsOut, {"items": backup.list_backups(api.folder_of(request) / "backups")})


@router.post("/backups", dependencies=[policy("owner")])
def create_backup(request: Request):
    with api.reading(request) as conn:
        keep = settings.get(conn, "backup_keep")
    with api.in_scope(request) as ctx:
        made = backup.create(ctx.db, ctx.folder, keep)
    return api.respond(S.BackupOut, made, status=201)


@router.get("/settings/backup-password", dependencies=[policy("owner")])
def get_backup_password(request: Request):
    return api.respond(S.BackupPasswordOut, encrypted_backup.password_state(api.folder_of(request)))


@router.put("/settings/backup-password", dependencies=[policy("owner")])
def put_backup_password(request: Request, body: S.BackupPasswordIn):
    """Пароль зашифрованной копии для Telegram (волна 6). Не через api.write: секрет не хранится в ключах повторов."""
    state = encrypted_backup.set_password(api.folder_of(request), body.password.get_secret_value())
    _audit_password(request, "задан")
    return api.respond(S.BackupPasswordOut, state)


@router.delete("/settings/backup-password", dependencies=[policy("owner")])
def delete_backup_password(request: Request):
    state = encrypted_backup.set_password(api.folder_of(request), None)
    _audit_password(request, "удалён")
    return api.respond(S.BackupPasswordOut, state)


def _audit_password(request: Request, what: str) -> None:
    """В журнал бюджета — только факт (как у токена бота), без значения и длины."""
    with api.writing(request) as conn:
        common.audit(conn, api.actor_of(request), "settings", 0, "update", {"backup_password": what})


@router.get("/backups/{name}", dependencies=[policy("owner")])
def download_backup(request: Request, name: str):
    path = backup.path_for(api.folder_of(request) / "backups", name)
    return FileResponse(path, media_type="application/zip", filename=name, headers={"Cache-Control": "no-store"})
