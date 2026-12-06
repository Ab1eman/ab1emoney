"""/rules, /rules/{id}/apply (§8.5)."""
from __future__ import annotations

from fastapi import APIRouter, Request

from budget import schemas as S
from budget.access.policy import policy
from budget.api import common as api
from budget.services import rules

router = APIRouter()


@router.get("/rules", dependencies=[policy("owner")])
def list_rules(request: Request):
    """Только владелец (T3-2): в правилах — как люди записаны в банке и номера счетов/карт, то, что от зрителя
    скрыто у людей. Интерфейсу зрителя они не нужны (импорт и подсказки у него закрыты)."""
    return api.respond(S.Page[S.RuleOut], api.page(api.read(request, rules.list_out)))


@router.post("/rules", dependencies=[policy("write")])
def create_rule(request: Request, body: S.RuleIn):
    return api.write(request, lambda c, a: rules.create(c, body.model_dump(), a),
                     model=S.RuleOut, body=body, status=201)


@router.patch("/rules/{rule_id}", dependencies=[policy("write")])
def patch_rule(request: Request, rule_id: int, body: S.RulePatch):
    return api.write(request, lambda c, a: rules.patch(c, rule_id, api.sent(body), a), model=S.RuleOut, body=body)


@router.delete("/rules/{rule_id}", dependencies=[policy("write")])
def delete_rule(request: Request, rule_id: int):
    return api.write(request, lambda c, a: rules.delete(c, rule_id, a))


@router.post("/rules/{rule_id}/apply", dependencies=[policy("write")])
def apply_rule(request: Request, rule_id: int):
    return api.write(request, lambda c, a: rules.apply(c, rule_id, a), model=S.RuleApplyOut)
