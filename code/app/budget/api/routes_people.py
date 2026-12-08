"""/people (+фото, алиасы, reminder), /debts, /debts/events, /promises."""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, File, Request, UploadFile
from fastapi.responses import FileResponse

from budget import schemas as S
from budget.access import shares as access_shares
from budget.access.policy import policy
from budget.api import common as api
from budget.services import debts, people, shares

router = APIRouter()


@router.get("/people", dependencies=[policy("read")])
def list_people(request: Request, q: str | None = None, relation: str | None = None, include_archived: bool = False):
    data = api.read(request, lambda c: people.list_out(c, q, relation, include_archived))
    return api.respond(S.Page[S.PersonOut], api.page(data))


@router.post("/people", dependencies=[policy("write")])
def create_person(request: Request, body: S.PersonIn):
    return api.write(request, lambda c, a: people.create(c, body.model_dump(), a),
                     model=S.PersonOut, body=body, status=201)


@router.get("/people/{person_id}", dependencies=[policy("read")])
def dossier(request: Request, person_id: int):
    return api.respond(S.DossierOut, api.read(request, lambda c: debts.dossier(c, person_id)))


@router.patch("/people/{person_id}", dependencies=[policy("write")])
def patch_person(request: Request, person_id: int, body: S.PersonPatch):
    return api.write(request, lambda c, a: people.patch(c, person_id, api.sent(body), a),
                     model=S.PersonOut, body=body)


@router.get("/people/{person_id}/merge", dependencies=[policy("write")])
def merge_preview(request: Request, person_id: int, from_id: int):
    return api.respond(S.PersonMergePreview, api.read(request, lambda c: people.merge_preview(c, person_id, from_id)))


@router.post("/people/{person_id}/merge", dependencies=[policy("write")])
def merge_person(request: Request, person_id: int, body: S.PersonMergeIn):
    return api.write(request, lambda c, a: people.merge(c, person_id, body.from_id, body.display_name, a),
                     model=S.PersonOut, body=body)


@router.put("/people/{person_id}/photo", dependencies=[policy("owner")])
def put_photo(request: Request, person_id: int, file: UploadFile = File(...)):
    content = file.file.read(people.MAX_PHOTO_BYTES + 1)   # больше предела не читаем
    data_dir = api.folder_of(request)
    return api.write(request, lambda c, a: people.set_photo(c, data_dir, person_id, content, a), model=S.PersonOut)


@router.get("/people/{person_id}/photo", dependencies=[policy("owner")])
def get_photo(request: Request, person_id: int):
    data_dir = api.folder_of(request)
    path, media = api.read(request, lambda c: people.get_photo(c, data_dir, person_id))
    return FileResponse(path, media_type=media, headers={"Cache-Control": "private, max-age=31536000"})


@router.delete("/people/{person_id}/photo", dependencies=[policy("owner")])
def delete_photo(request: Request, person_id: int):
    data_dir = api.folder_of(request)
    return api.write(request, lambda c, a: people.delete_photo(c, data_dir, person_id, a), model=S.PersonOut)


@router.post("/people/{person_id}/aliases", dependencies=[policy("write")])
def add_alias(request: Request, person_id: int, body: S.AliasIn):
    return api.write(request, lambda c, a: people.add_alias(c, person_id, body.alias, a, body.note),
                     model=S.AliasOut, body=body, status=201)


@router.delete("/people/{person_id}/aliases/{alias_id}", dependencies=[policy("write")])
def delete_alias(request: Request, person_id: int, alias_id: int):
    return api.write(request, lambda c, a: people.delete_alias(c, person_id, alias_id, a))


@router.get("/people/{person_id}/reminder", dependencies=[policy("owner")])
def reminder(request: Request, person_id: int,
             tone: Literal["soft", "neutral", "firm", "notice", "due", "repeat"] = "neutral"):
    return api.respond(S.ReminderOut, api.read(request, lambda c: debts.reminder(c, person_id, tone)))


@router.get("/people/{person_id}/shares", dependencies=[policy("owner")])
def list_shares(request: Request, person_id: int):
    data = api.read(request, lambda c: shares.active(c, person_id))
    return api.respond(S.Page[S.ShareOut], api.page(data))


@router.post("/people/{person_id}/shares", dependencies=[policy("owner")])
def create_share(request: Request, person_id: int, body: S.ShareIn):
    # Не через api.write: тот хранит ответ для повторов, а в этом ответе — сам токен, ему в базе не место.
    # Сначала маршрут в core (по нему страница должника найдёт файл бюджета), потом сама ссылка в бюджете:
    # лишняя строка в core безвредна — без строки в бюджете ссылка всё равно 404 (accounts.md §3.5).
    token = shares.new_token()
    access_shares.add_route(request.app.state.access, api.ctx_of(request), token)
    with api.writing(request) as conn:
        made = shares.create(conn, person_id, body.days, body.note, api.actor_of(request), token=token)
    return api.respond(S.ShareOut, made, status=201)


@router.delete("/shares/{ident}", dependencies=[policy("owner")])
def revoke_share(request: Request, ident: int):
    return api.write(request, lambda c, a: shares.revoke(c, ident, a))


@router.get("/debts", dependencies=[policy("read")])
def list_debts(request: Request):
    return api.respond(S.DebtsOut, api.read(request, debts.debts_out))


@router.post("/debts/events", dependencies=[policy("write")])
def create_event(request: Request, body: S.DebtEventIn):
    return api.write(request, lambda c, a: debts.create_event(c, body.model_dump(), a),
                     model=S.DebtEventCreated, body=body, status=201)


@router.patch("/debts/events/{event_id}", dependencies=[policy("write")])
def patch_event(request: Request, event_id: int, body: S.DebtEventPatch):
    return api.write(request, lambda c, a: debts.patch_event(c, event_id, api.sent(body), a),
                     model=S.DebtEventOut, body=body)


@router.delete("/debts/events/{event_id}", dependencies=[policy("write")])
def delete_event(request: Request, event_id: int, keep_operations: bool = False):
    # T1-4: операции записи удаляются вместе с ней; keep_operations=true — оставить их (только отвязать)
    return api.write(request, lambda c, a: debts.delete_event(c, event_id, a, keep_operations))


@router.get("/promises", dependencies=[policy("read")])
def list_promises(request: Request, status: str | None = None, person: int | None = None):
    data = api.read(request, lambda c: debts.list_promises(c, status, person))
    return api.respond(S.Page[S.PromiseOut], api.page(data))


@router.post("/promises", dependencies=[policy("write")])
def create_promise(request: Request, body: S.PromiseIn):
    return api.write(request, lambda c, a: debts.create_promise(c, body.model_dump(), a),
                     model=S.PromiseOut, body=body, status=201)


@router.patch("/promises/{promise_id}", dependencies=[policy("write")])
def patch_promise(request: Request, promise_id: int, body: S.PromisePatch):
    return api.write(request, lambda c, a: debts.patch_promise(c, promise_id, api.sent(body), a),
                     model=S.PromiseOut, body=body)
