"""/people (+фото, алиасы, reminder), /debts, /debts/events, /promises."""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, File, Request, UploadFile
from fastapi.responses import FileResponse

from budget import schemas as S
from budget.api import common as api
from budget.services import debts, people, shares

router = APIRouter()


@router.get("/people")
def list_people(request: Request, q: str | None = None, relation: str | None = None, include_archived: bool = False):
    data = api.read(request, lambda c: people.list_out(c, q, relation, include_archived))
    return api.respond(S.Page[S.PersonOut], api.page(data))


@router.post("/people")
def create_person(request: Request, body: S.PersonIn):
    return api.write(request, lambda c, a: people.create(c, body.model_dump(), a),
                     model=S.PersonOut, body=body, status=201)


@router.get("/people/{person_id}")
def dossier(request: Request, person_id: int):
    return api.respond(S.DossierOut, api.read(request, lambda c: debts.dossier(c, person_id)))


@router.patch("/people/{person_id}")
def patch_person(request: Request, person_id: int, body: S.PersonPatch):
    return api.write(request, lambda c, a: people.patch(c, person_id, api.sent(body), a),
                     model=S.PersonOut, body=body)


@router.put("/people/{person_id}/photo")
def put_photo(request: Request, person_id: int, file: UploadFile = File(...)):
    content = file.file.read(people.MAX_PHOTO_BYTES + 1)   # больше предела не читаем
    data_dir = api.config_of(request).data_dir
    return api.write(request, lambda c, a: people.set_photo(c, data_dir, person_id, content, a), model=S.PersonOut)


@router.get("/people/{person_id}/photo")
def get_photo(request: Request, person_id: int):
    data_dir = api.config_of(request).data_dir
    path, media = api.read(request, lambda c: people.get_photo(c, data_dir, person_id))
    return FileResponse(path, media_type=media, headers={"Cache-Control": "private, max-age=31536000"})


@router.delete("/people/{person_id}/photo")
def delete_photo(request: Request, person_id: int):
    data_dir = api.config_of(request).data_dir
    return api.write(request, lambda c, a: people.delete_photo(c, data_dir, person_id, a), model=S.PersonOut)


@router.post("/people/{person_id}/aliases")
def add_alias(request: Request, person_id: int, body: S.AliasIn):
    return api.write(request, lambda c, a: people.add_alias(c, person_id, body.alias, a, body.note),
                     model=S.AliasOut, body=body, status=201)


@router.delete("/people/{person_id}/aliases/{alias_id}")
def delete_alias(request: Request, person_id: int, alias_id: int):
    return api.write(request, lambda c, a: people.delete_alias(c, person_id, alias_id, a))


@router.get("/people/{person_id}/reminder")
def reminder(request: Request, person_id: int,
             tone: Literal["soft", "neutral", "firm", "notice", "due", "repeat"] = "neutral"):
    return api.respond(S.ReminderOut, api.read(request, lambda c: debts.reminder(c, person_id, tone)))


@router.get("/people/{person_id}/shares")
def list_shares(request: Request, person_id: int):
    data = api.read(request, lambda c: shares.active(c, person_id))
    return api.respond(S.Page[S.ShareOut], api.page(data))


@router.post("/people/{person_id}/shares")
def create_share(request: Request, person_id: int, body: S.ShareIn):
    # Не через api.write: тот хранит ответ для повторов, а в этом ответе — сам токен, ему в базе не место
    with api.db_of(request).write() as conn:
        made = shares.create(conn, person_id, body.days, body.note, api.actor_of(request))
    return api.respond(S.ShareOut, made, status=201)


@router.delete("/shares/{ident}")
def revoke_share(request: Request, ident: int):
    return api.write(request, lambda c, a: shares.revoke(c, ident, a))


@router.get("/debts")
def list_debts(request: Request):
    return api.respond(S.DebtsOut, api.read(request, debts.debts_out))


@router.post("/debts/events")
def create_event(request: Request, body: S.DebtEventIn):
    return api.write(request, lambda c, a: debts.create_event(c, body.model_dump(), a),
                     model=S.DebtEventCreated, body=body, status=201)


@router.patch("/debts/events/{event_id}")
def patch_event(request: Request, event_id: int, body: S.DebtEventPatch):
    return api.write(request, lambda c, a: debts.patch_event(c, event_id, api.sent(body), a),
                     model=S.DebtEventOut, body=body)


@router.delete("/debts/events/{event_id}")
def delete_event(request: Request, event_id: int):
    return api.write(request, lambda c, a: debts.delete_event(c, event_id, a))


@router.get("/promises")
def list_promises(request: Request, status: str | None = None, person: int | None = None):
    data = api.read(request, lambda c: debts.list_promises(c, status, person))
    return api.respond(S.Page[S.PromiseOut], api.page(data))


@router.post("/promises")
def create_promise(request: Request, body: S.PromiseIn):
    return api.write(request, lambda c, a: debts.create_promise(c, body.model_dump(), a),
                     model=S.PromiseOut, body=body, status=201)


@router.patch("/promises/{promise_id}")
def patch_promise(request: Request, promise_id: int, body: S.PromisePatch):
    return api.write(request, lambda c, a: debts.patch_promise(c, promise_id, api.sent(body), a),
                     model=S.PromiseOut, body=body)
