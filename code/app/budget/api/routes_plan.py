"""/obligations, /incomes, /income-plans, /purchases, /limits, /limits/status, PUT /months/{m}/plan."""
from __future__ import annotations

from fastapi import APIRouter, Request

from budget import schemas as S
from budget.access.policy import policy
from budget.api import common as api
from budget.services import forecast, goals, group_plan, plan

router = APIRouter()


# ---------------------------------------------------------------- обязательные
@router.get("/obligations", dependencies=[policy("read")])
def list_obligations(request: Request):
    return api.respond(S.Page[S.ObligationOut], api.page(api.read(request, plan.list_obligations)))


@router.post("/obligations", dependencies=[policy("write")])
def create_obligation(request: Request, body: S.ObligationIn):
    return api.write(request, lambda c, a: plan.create_obligation(c, body.model_dump(), a),
                     model=S.ObligationOut, body=body, status=201)


@router.patch("/obligations/{ident}", dependencies=[policy("write")])
def patch_obligation(request: Request, ident: int, body: S.ObligationPatch):
    return api.write(request, lambda c, a: plan.patch_obligation(c, ident, api.sent(body), a),
                     model=S.ObligationOut, body=body)


@router.delete("/obligations/{ident}", dependencies=[policy("write")])
def delete_obligation(request: Request, ident: int):
    return api.write(request, lambda c, a: plan.delete_obligation(c, ident, a))


@router.post("/obligations/{ident}/paid", dependencies=[policy("write")])
def obligation_paid(request: Request, ident: int, body: S.ObligationPaidIn):
    return api.write(request, lambda c, a: plan.mark_paid(c, ident, body.model_dump(), a),
                     model=S.ObligationOut, body=body)


@router.delete("/obligations/{ident}/paid", dependencies=[policy("write")])
def obligation_unpaid(request: Request, ident: int, period: str):
    return api.write(request, lambda c, a: plan.unmark_paid(c, ident, period, a), model=S.ObligationOut)


# ---------------------------------------------------------------- доходы
@router.get("/incomes", dependencies=[policy("read")])
def list_incomes(request: Request, month: str | None = None, include_cancelled: bool = False):
    if month:
        plan.check_month(month)
        api.ensure_months(request, [month])
    else:
        api.ensure_months(request, [api.today_month()])
    data = api.read(request, lambda c: plan.list_incomes(c, month, include_cancelled))
    return api.respond(S.Page[S.ExpectedIncomeOut], api.page(data))


@router.post("/incomes", dependencies=[policy("write")])
def create_income(request: Request, body: S.ExpectedIncomeIn):
    return api.write(request, lambda c, a: plan.create_income(c, body.model_dump(), a),
                     model=S.ExpectedIncomeOut, body=body, status=201)


@router.patch("/incomes/{ident}", dependencies=[policy("write")])
def patch_income(request: Request, ident: int, body: S.ExpectedIncomePatch):
    return api.write(request, lambda c, a: plan.patch_income(c, ident, api.sent(body), a),
                     model=S.ExpectedIncomeOut, body=body)


@router.delete("/incomes/{ident}", dependencies=[policy("write")])
def delete_income(request: Request, ident: int):
    return api.write(request, lambda c, a: plan.delete_income(c, ident, a))


@router.post("/incomes/{ident}/receive", dependencies=[policy("write")])
def receive_income(request: Request, ident: int, body: S.ReceiveIncomeIn):
    return api.write(request, lambda c, a: plan.receive_income(c, ident, body.model_dump(), a),
                     model=S.ExpectedIncomeOut, body=body)


# ---------------------------------------------------------------- повторяющиеся доходы
@router.get("/income-plans", dependencies=[policy("read")])
def list_income_plans(request: Request):
    return api.respond(S.Page[S.IncomePlanOut], api.page(api.read(request, plan.list_income_plans)))


@router.post("/income-plans", dependencies=[policy("write")])
def create_income_plan(request: Request, body: S.IncomePlanIn):
    return api.write(request, lambda c, a: plan.create_income_plan(c, body.model_dump(), a),
                     model=S.IncomePlanOut, body=body, status=201)


@router.patch("/income-plans/{ident}", dependencies=[policy("write")])
def patch_income_plan(request: Request, ident: int, body: S.IncomePlanPatch):
    return api.write(request, lambda c, a: plan.patch_income_plan(c, ident, api.sent(body), a),
                     model=S.IncomePlanOut, body=body)


@router.delete("/income-plans/{ident}", dependencies=[policy("write")])
def delete_income_plan(request: Request, ident: int):
    return api.write(request, lambda c, a: plan.delete_income_plan(c, ident, a))


# ---------------------------------------------------------------- цели накоплений (волна 6)
@router.get("/goals", dependencies=[policy("read")])
def list_goals(request: Request):
    return api.respond(S.Page[S.GoalOut], api.page(api.read(request, goals.list_goals)))


@router.post("/goals", dependencies=[policy("write")])
def create_goal(request: Request, body: S.GoalIn):
    return api.write(request, lambda c, a: goals.create(c, body.model_dump(), a), model=S.GoalOut, body=body,
                     status=201)


@router.patch("/goals/{ident}", dependencies=[policy("write")])
def patch_goal(request: Request, ident: int, body: S.GoalPatch):
    return api.write(request, lambda c, a: goals.patch(c, ident, api.sent(body), a), model=S.GoalOut, body=body)


@router.delete("/goals/{ident}", dependencies=[policy("write")])
def delete_goal(request: Request, ident: int):
    return api.write(request, lambda c, a: goals.delete(c, ident, a))


# ---------------------------------------------------------------- план по группам (волна 6)
@router.get("/group-plan", dependencies=[policy("read")])
def get_group_plan(request: Request, month: str | None = None):
    month = plan.check_month(month) if month else api.today_month()
    return api.respond(S.GroupPlanOut, api.read(request, lambda c: group_plan.status(c, month)))


@router.put("/group-plan/{month}", dependencies=[policy("write")])
def put_group_plan(request: Request, month: str, body: S.GroupPlanPut):
    month = plan.check_month(month)
    return api.write(request, lambda c, a: group_plan.put(c, month, [i.model_dump() for i in body.items], a),
                     model=S.GroupPlanOut, body=body)


@router.post("/group-plan/{month}/copy-previous", dependencies=[policy("write")])
def copy_group_plan(request: Request, month: str):
    """Шаблон «как в прошлом месяце»: план прошлого месяца, иначе его факт; заданное в этом месяце не трогает."""
    month = plan.check_month(month)
    return api.write(request, lambda c, a: group_plan.copy_previous(c, month, a), model=S.GroupPlanOut)


# ---------------------------------------------------------------- покупки
@router.get("/purchases", dependencies=[policy("read")])
def list_purchases(request: Request):
    return api.respond(S.Page[S.PurchaseOut], api.page(api.read(request, plan.list_purchases)))


@router.post("/purchases", dependencies=[policy("write")])
def create_purchase(request: Request, body: S.PurchaseIn):
    return api.write(request, lambda c, a: plan.create_purchase(c, body.model_dump(), a),
                     model=S.PurchaseOut, body=body, status=201)


@router.patch("/purchases/{ident}", dependencies=[policy("write")])
def patch_purchase(request: Request, ident: int, body: S.PurchasePatch):
    return api.write(request, lambda c, a: plan.patch_purchase(c, ident, api.sent(body), a),
                     model=S.PurchaseOut, body=body)


@router.delete("/purchases/{ident}", dependencies=[policy("write")])
def delete_purchase(request: Request, ident: int):
    return api.write(request, lambda c, a: plan.delete_purchase(c, ident, a))


# ---------------------------------------------------------------- лимиты
@router.get("/limits/status", dependencies=[policy("read")])
def limits_status(request: Request, month: str | None = None):
    month = plan.check_month(month or api.today_month())
    return api.respond(S.LimitsStatusOut, api.read(request, lambda c: plan.limits_status(c, month)))


@router.get("/limits", dependencies=[policy("read")])
def list_limits(request: Request):
    return api.respond(S.Page[S.LimitOut], api.page(api.read(request, plan.list_limits)))


@router.post("/limits", dependencies=[policy("write")])
def create_limit(request: Request, body: S.LimitIn):
    return api.write(request, lambda c, a: plan.create_limit(c, body.model_dump(), a),
                     model=S.LimitOut, body=body, status=201)


@router.patch("/limits/{ident}", dependencies=[policy("write")])
def replace_limit(request: Request, ident: int, body: S.LimitIn):
    return api.write(request, lambda c, a: plan.replace_limit(c, ident, body.model_dump(), a),
                     model=S.LimitOut, body=body)


@router.delete("/limits/{ident}", dependencies=[policy("write")])
def delete_limit(request: Request, ident: int):
    return api.write(request, lambda c, a: plan.delete_limit(c, ident, a))


# ---------------------------------------------------------------- «отложил»
@router.put("/months/{month}/plan", dependencies=[policy("write")])
def month_plan(request: Request, month: str, body: S.MonthPlanIn):
    plan.check_month(month)
    api.ensure_months(request, [month])

    def save(conn, actor):
        plan.set_month_plan(conn, month, body.saved_amount, actor)
        return forecast.forecast(conn, month)

    return api.write(request, save, model=S.ForecastOut, body=body)
