"""/operations, POST /quick/parse, /templates."""
from __future__ import annotations

from fastapi import APIRouter, Query, Request

from budget import schemas as S, timeutil
from budget.access.policy import policy
from budget.api import common as api
from budget.services import common, operations, plan, quickparse, split, templates

router = APIRouter()


def _date(value: str | None, field: str) -> str | None:
    if value:
        try:
            timeutil.parse_date(value)
        except ValueError as exc:
            raise common.invalid({field: "нужна дата вида 2026-12-01"}) from exc
    return value


@router.get("/operations", dependencies=[policy("read")])
def list_operations(request: Request, month: str | None = None, date_from: str | None = Query(None, alias="from"),
                    date_to: str | None = Query(None, alias="to"), type: str | None = None,
                    group: str | None = None, category: str | None = None, account: str | None = None,
                    person: int | None = None, place: str | None = None, q: str | None = None, status: str | None = None,
                    source: str | None = None, include_deleted: bool = False, updated_since: str | None = None,
                    limit: int = Query(100, ge=1, le=500), cursor: str | None = None):
    if month:
        plan.check_month(month)
    if updated_since:
        try:
            updated_since = timeutil.normalize_ts(updated_since.replace(" ", "+"))
        except ValueError as exc:
            raise common.invalid({"updated_since": "нужно время ISO 8601"}) from exc
    filters = {"month": month, "from": _date(date_from, "from"), "to": _date(date_to, "to"), "type": type,
               "group": group, "category": category, "account": account, "person": person, "place": place, "q": q,
               "status": status, "source": source, "include_deleted": include_deleted,
               "updated_since": updated_since}
    data = api.read(request, lambda c: operations.list_ops(c, filters, limit, cursor))
    return api.respond(S.Page[S.OperationOut], data)


@router.get("/operations/{op_id}", dependencies=[policy("read")])
def get_operation(request: Request, op_id: int):
    return api.respond(S.OperationOut, api.read(request, lambda c: operations.get_out(c, op_id)))


@router.post("/operations", dependencies=[policy("write")])
def create_operation(request: Request, body: S.OperationCreate):
    return api.write(request, lambda c, a: operations.create(c, body.model_dump(), a),
                     model=S.OperationCreated, body=body, status=201)


@router.patch("/operations/{op_id}", dependencies=[policy("write")])
def patch_operation(request: Request, op_id: int, body: S.OperationPatch):
    return api.write(request, lambda c, a: operations.patch(c, op_id, api.sent(body), a),
                     model=S.OperationUpdated, body=body)


@router.delete("/operations/{op_id}", dependencies=[policy("write")])
def delete_operation(request: Request, op_id: int):
    return api.write(request, lambda c, a: operations.delete(c, op_id, a), model=S.OperationOut)


@router.post("/operations/{op_id}/restore", dependencies=[policy("write")])
def restore_operation(request: Request, op_id: int):
    return api.write(request, lambda c, a: operations.restore(c, op_id, a), model=S.OperationOut)


@router.post("/operations/split", dependencies=[policy("write")])
def split_operation(request: Request, body: S.SplitIn):
    """Разделить счёт (волна 6): моя доля — расход, доли людей — «Займ выдан» или «За другого», одной транзакцией."""
    return api.write(request, lambda c, a: split.split(c, body.model_dump(), a), model=S.SplitOut, body=body,
                     status=201)


@router.post("/quick/parse", dependencies=[policy("write")])
def quick_parse(request: Request, body: S.QuickParseIn):
    data = api.read(request, lambda c: quickparse.parse(c, body.text, body.account_id))
    return api.respond(S.QuickParseOut, data)


@router.get("/templates", dependencies=[policy("read")])
def list_templates(request: Request):
    return api.respond(S.Page[S.TemplateOut], api.page(api.read(request, templates.list_out)))


@router.post("/templates", dependencies=[policy("write")])
def create_template(request: Request, body: S.TemplateIn):
    return api.write(request, lambda c, a: templates.create(c, body.model_dump(), a),
                     model=S.TemplateOut, body=body, status=201)


@router.patch("/templates/{template_id}", dependencies=[policy("write")])
def replace_template(request: Request, template_id: int, body: S.TemplateIn):
    return api.write(request, lambda c, a: templates.replace(c, template_id, body.model_dump(), a),
                     model=S.TemplateOut, body=body)


@router.delete("/templates/{template_id}", dependencies=[policy("write")])
def delete_template(request: Request, template_id: int):
    return api.write(request, lambda c, a: templates.archive(c, template_id, a))


@router.post("/templates/{template_id}/use", dependencies=[policy("write")])
def use_template(request: Request, template_id: int, body: S.TemplateUseIn):
    return api.write(request, lambda c, a: templates.use(c, template_id, body.model_dump(), a),
                     model=S.OperationCreated, body=body, status=201)
