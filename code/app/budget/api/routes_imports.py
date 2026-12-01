"""/imports… — файл принимает ядро, разбирает модуль B2, пишет снова ядро (§8)."""
from __future__ import annotations

from fastapi import APIRouter, File, Form, Request, UploadFile

from budget import schemas as S
from budget.api import common as api
from budget.services import imports

router = APIRouter()


@router.post("/imports")
def create_import(request: Request, file: UploadFile = File(...), account_code: str | None = Form(None)):
    content = file.file.read(imports.MAX_FILE_BYTES + 1)   # больше предела не читаем
    data = imports.create(api.db_of(request), api.config_of(request).data_dir, file.filename or "statement",
                          content, account_code or None, api.actor_of(request))
    return api.respond(S.ImportOut, data, status=201)


@router.get("/imports")
def list_imports(request: Request):
    return api.respond(S.Page[S.ImportOut], api.page(api.read(request, imports.list_out)))


@router.get("/imports/{import_id}")
def get_import(request: Request, import_id: int, only: str | None = None):
    data = api.read(request, lambda c: imports.import_out(c, import_id, only_questions=only == "questions"))
    return api.respond(S.ImportOut, data)


@router.post("/imports/{import_id}/answers")
def answers(request: Request, import_id: int, body: S.ImportAnswersIn):
    items = [x.model_dump() for x in body.answers]
    return api.write(request, lambda c, a: imports.answer(c, import_id, items, a), model=S.ImportOut, body=body)


@router.post("/imports/{import_id}/commit")
def commit(request: Request, import_id: int):
    return api.write(request, lambda c, a: imports.commit(c, import_id, a), model=S.ImportCommitOut)


@router.post("/imports/{import_id}/discard")
def discard(request: Request, import_id: int):
    return api.write(request, lambda c, a: imports.discard(c, import_id, a), model=S.ImportOut)


@router.post("/imports/{import_id}/rollback")
def rollback(request: Request, import_id: int):
    return api.write(request, lambda c, a: imports.rollback(c, import_id, a), model=S.ImportOut)
