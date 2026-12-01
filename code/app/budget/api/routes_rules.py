"""/rules, /rules/{id}/apply (§8.5)."""
from __future__ import annotations

from fastapi import APIRouter, Request

from budget import schemas as S
from budget.api import common as api
from budget.services import rules

router = APIRouter()


@router.get("/rules")
def list_rules(request: Request):
    return api.respond(S.Page[S.RuleOut], api.page(api.read(request, rules.list_out)))


@router.post("/rules")
def create_rule(request: Request, body: S.RuleIn):
    return api.write(request, lambda c, a: rules.create(c, body.model_dump(), a),
                     model=S.RuleOut, body=body, status=201)


@router.patch("/rules/{rule_id}")
def patch_rule(request: Request, rule_id: int, body: S.RulePatch):
    return api.write(request, lambda c, a: rules.patch(c, rule_id, api.sent(body), a), model=S.RuleOut, body=body)


@router.delete("/rules/{rule_id}")
def delete_rule(request: Request, rule_id: int):
    return api.write(request, lambda c, a: rules.delete(c, rule_id, a))


@router.post("/rules/{rule_id}/apply")
def apply_rule(request: Request, rule_id: int):
    return api.write(request, lambda c, a: rules.apply(c, rule_id, a), model=S.RuleApplyOut)
