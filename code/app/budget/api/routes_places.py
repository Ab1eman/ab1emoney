"""/merchants — места и правила объединения разных написаний (п. 20)."""
from __future__ import annotations

from fastapi import APIRouter, Request

from budget import schemas as S
from budget.access.policy import policy
from budget.api import common as api
from budget.services import places

router = APIRouter()


@router.get("/merchants", dependencies=[policy("read")])
def list_merchants(request: Request, q: str | None = None):
    return api.respond(S.Page[S.MerchantOut], api.page(api.read(request, lambda c: places.list_out(c, q))))


@router.post("/merchants", dependencies=[policy("write")])
def create_merchant(request: Request, body: S.MerchantIn):
    return api.write(request, lambda c, a: places.create(c, body.model_dump(), a),
                     model=S.MerchantOut, body=body, status=201)


@router.patch("/merchants/{ident}", dependencies=[policy("write")])
def patch_merchant(request: Request, ident: int, body: S.MerchantPatch):
    return api.write(request, lambda c, a: places.patch(c, ident, api.sent(body), a), model=S.MerchantOut, body=body)


@router.delete("/merchants/{ident}", dependencies=[policy("write")])
def delete_merchant(request: Request, ident: int):
    return api.write(request, lambda c, a: places.delete(c, ident, a))


@router.post("/merchants/{ident}/aliases", dependencies=[policy("write")])
def add_alias(request: Request, ident: int, body: S.MerchantAliasIn):
    return api.write(request, lambda c, a: places.add_alias(c, ident, body.pattern, body.match, a),
                     model=S.MerchantAliasOut, body=body, status=201)


@router.delete("/merchants/{ident}/aliases/{alias_id}", dependencies=[policy("write")])
def delete_alias(request: Request, ident: int, alias_id: int):
    return api.write(request, lambda c, a: places.delete_alias(c, ident, alias_id, a))
