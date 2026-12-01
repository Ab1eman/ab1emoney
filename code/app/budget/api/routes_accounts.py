"""/accounts, /accounts/{id}/snapshots, /categories."""
from __future__ import annotations

from fastapi import APIRouter, Request

from budget import schemas as S
from budget.api import common as api
from budget.services import accounts, categories

router = APIRouter()


@router.get("/accounts")
def list_accounts(request: Request):
    return api.respond(S.Page[S.AccountOut], api.page(api.read(request, accounts.list_out)))


@router.post("/accounts")
def create_account(request: Request, body: S.AccountIn):
    return api.write(request, lambda c, a: accounts.create(c, body.model_dump(), a),
                     model=S.AccountOut, body=body, status=201)


@router.patch("/accounts/{account_id}")
def patch_account(request: Request, account_id: int, body: S.AccountPatch):
    return api.write(request, lambda c, a: accounts.patch(c, account_id, api.sent(body), a),
                     model=S.AccountOut, body=body)


@router.post("/accounts/{account_id}/snapshots")
def add_snapshot(request: Request, account_id: int, body: S.SnapshotIn):
    return api.write(request, lambda c, a: accounts.add_snapshot(c, account_id, body.model_dump(), a),
                     model=S.AccountOut, body=body)


@router.get("/categories")
def list_categories(request: Request):
    return api.respond(S.Page[S.CategoryGroupOut], api.page(api.read(request, categories.tree)))


@router.post("/category-groups")
def create_group(request: Request, body: S.CategoryGroupIn):
    return api.write(request, lambda c, a: categories.create_group(c, body.model_dump(), a),
                     model=S.CategoryGroupOut, body=body, status=201)


@router.patch("/category-groups/{group_id}")
def patch_group(request: Request, group_id: int, body: S.CategoryGroupPatch):
    return api.write(request, lambda c, a: categories.patch_group(c, group_id, api.sent(body), a),
                     model=S.CategoryGroupOut, body=body)


@router.delete("/category-groups/{group_id}")
def delete_group(request: Request, group_id: int):
    return api.write(request, lambda c, a: categories.delete_group(c, group_id, a), model=S.TreeDeleted)


@router.delete("/categories/{category_id}")
def delete_category(request: Request, category_id: int, move_to: int | None = None):
    return api.write(request, lambda c, a: categories.delete(c, category_id, move_to, a), model=S.TreeDeleted)


@router.post("/categories")
def create_category(request: Request, body: S.CategoryIn):
    return api.write(request, lambda c, a: categories.create(c, body.model_dump(), a),
                     model=S.CategoryOut, body=body, status=201)


@router.patch("/categories/{category_id}")
def patch_category(request: Request, category_id: int, body: S.CategoryPatch):
    return api.write(request, lambda c, a: categories.patch(c, category_id, api.sent(body), a),
                     model=S.CategoryOut, body=body)
