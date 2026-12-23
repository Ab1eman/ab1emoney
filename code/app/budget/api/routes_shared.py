"""Общие траты с соседом — раздел «Квартира» (contract.md §4.27)."""
from __future__ import annotations

from fastapi import APIRouter, Query, Request

from budget import schemas as S
from budget.access import shares as access_shares
from budget.access.policy import policy
from budget.api import common as api
from budget.services import shared, shares

router = APIRouter()


@router.get("/shared", dependencies=[policy("read")])
def list_spaces(request: Request):
    return api.respond(S.Page[S.SharedSpaceOut], api.page(api.read(request, shared.list_spaces)))


@router.post("/shared", dependencies=[policy("write")])
def create_space(request: Request, body: S.SharedSpaceIn):
    return api.write(request, lambda c, a: shared.create_space(c, body.model_dump(), a), model=S.SharedSpaceOut,
                     body=body, status=201)


@router.patch("/shared/expenses/{ident}", dependencies=[policy("write")])
def patch_expense(request: Request, ident: int, body: S.SharedExpensePatch):
    return api.write(request, lambda c, a: shared.patch_expense(c, ident, api.sent(body), a),
                     model=S.SharedExpenseOut, body=body)


@router.delete("/shared/expenses/{ident}", dependencies=[policy("write")])
def delete_expense(request: Request, ident: int, keep_mine: bool = False):
    return api.write(request, lambda c, a: shared.delete_expense(c, ident, a, keep_mine))


@router.get("/shared/{ident}", dependencies=[policy("read")])
def get_space(request: Request, ident: int, month: str | None = Query(None, pattern=r"^\d{4}-(0[1-9]|1[0-2])$")):
    return api.respond(S.SharedDetailOut, api.read(request, lambda c: shared.detail(c, ident, month)))


@router.patch("/shared/{ident}", dependencies=[policy("write")])
def patch_space(request: Request, ident: int, body: S.SharedSpacePatch):
    return api.write(request, lambda c, a: shared.patch_space(c, ident, api.sent(body), a), model=S.SharedSpaceOut,
                     body=body)


@router.post("/shared/{ident}/expenses", dependencies=[policy("write")])
def add_expense(request: Request, ident: int, body: S.SharedExpenseIn):
    return api.write(request, lambda c, a: shared.add_expense(c, ident, body.model_dump(), a),
                     model=S.SharedExpenseOut, body=body, status=201)


@router.post("/shared/{ident}/settle", dependencies=[policy("write")])
def settle(request: Request, ident: int, body: S.SharedSettleIn):
    return api.write(request, lambda c, a: shared.settle(c, ident, body.model_dump(), a), model=S.SharedSpaceOut,
                     body=body, status=201)


@router.get("/shared/{ident}/shares", dependencies=[policy("owner")])
def list_shares(request: Request, ident: int):
    return api.respond(S.Page[S.ShareOut], api.page(api.read(request, lambda c: shares.active_space(c, ident))))


@router.post("/shared/{ident}/shares", dependencies=[policy("owner")])
def create_share(request: Request, ident: int, body: S.ShareIn):
    # как у страницы должника (routes_people.create_share): в ответе сам токен — через api.write его нельзя
    token = shares.new_token()
    access_shares.add_route(request.app.state.access, api.ctx_of(request), token)
    with api.writing(request) as conn:
        made = shares.create_space(conn, ident, body.days, body.note, api.actor_of(request), token=token)
    return api.respond(S.ShareOut, made, status=201)
