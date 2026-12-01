"""GET /export/xlsx (книгу строит budget.export.xlsx, часть B5), /backups."""
from __future__ import annotations

from fastapi import APIRouter, Query, Request
from fastapi.responses import FileResponse

from budget import schemas as S, timeutil
from budget.api import common as api
from budget.errors import ApiError, ErrorCode
from budget.services import backup, common, plan, settings

router = APIRouter()
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@router.get("/export/xlsx")
def export_xlsx(request: Request, month_from: str | None = Query(None, alias="from"),
                month_to: str | None = Query(None, alias="to"), details: bool = True):
    """Без from/to — вся история; details=false — без сырых строк выписки и длинных номеров."""
    month_from = plan.check_month(month_from, "from") if month_from else None
    month_to = plan.check_month(month_to, "to") if month_to else None
    if month_from and month_to and month_from > month_to:
        raise common.invalid({"from": "начало позже конца"})
    suffix = "" if details else "-no-details"
    target = api.config_of(request).exports_dir / f"budget-{timeutil.today()}{suffix}.xlsx"
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        from budget.export.xlsx import build_workbook

        with api.db_of(request).read() as conn:
            path = build_workbook(conn, month_from, month_to, target, today=timeutil.today(), bank_details=details)
    except (ImportError, NotImplementedError) as exc:
        raise ApiError(ErrorCode.NOT_IMPLEMENTED, "Выгрузка в Excel ещё не готова.") from exc
    return FileResponse(path, media_type=XLSX, filename=target.name, headers={"Cache-Control": "no-store"})


@router.get("/backups")
def list_backups(request: Request):
    return api.respond(S.BackupsOut, {"items": backup.list_backups(api.config_of(request).backups_dir)})


@router.post("/backups")
def create_backup(request: Request):
    db = api.db_of(request)
    with db.read() as conn:
        keep = settings.get(conn, "backup_keep")
    return api.respond(S.BackupOut, backup.create(db, api.config_of(request).data_dir, keep), status=201)


@router.get("/backups/{name}")
def download_backup(request: Request, name: str):
    path = backup.path_for(api.config_of(request).backups_dir, name)
    return FileResponse(path, media_type="application/zip", filename=name, headers={"Cache-Control": "no-store"})
