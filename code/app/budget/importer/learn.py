"""learn_from_correction: алиас или learned-правило из исправления владельца (§8.5)."""
from __future__ import annotations

import re

from .base import AliasDraft, Correction, ImportContext, OperationSnapshot, RuleDraft
from .common import ALWAYS_ASK_CATEGORY, is_anonymous, is_person_like, norm_alias, similar
from .timewindow import TimeWindow, window_of

LEARNED_PRIORITY = 10
# долговые типы не превращаются в правило: следующий перевод тому же человеку — не обязательно займ
DEBT_TYPES = ("loan_out", "loan_back", "my_debt", "for_other")


def _statement_format(ctx: ImportContext, account_id: int) -> str | None:
    return next((a for a in ctx.accounts if a.id == account_id), ctx.account).format


def _alias(op: OperationSnapshot, person_id: int, ctx: ImportContext) -> AliasDraft | None:
    counterparty = (op.counterparty or "").strip()
    norm = norm_alias(counterparty)
    if not norm or any(norm in p.aliases_norm for p in ctx.people):
        return None  # уже известен: тому же человеку нечего добавить, чужой алиас не отбираем
    return AliasDraft(person_id=person_id, alias=counterparty)


def _looks_like_person(op: OperationSnapshot, person_id: int, ctx: ImportContext) -> bool:
    cp = op.counterparty or ""
    if is_person_like(cp, "", _statement_format(ctx, op.account_id)) or cp.startswith("QR-перевод: "):
        return True
    person = next((p for p in ctx.people if p.id == person_id), None)
    return bool(person) and any(similar(n, cp) for n in (person.full_name, person.display_name) if n)


def _timed_window(op: OperationSnapshot, ctx: ImportContext) -> TimeWindow | None:
    """Окно времени из первого правила по времени, под шаблон которого подходит контрагент."""
    counterparty = (op.counterparty or "").strip()
    direction = "in" if op.amount > 0 else "out"
    for rule in sorted(ctx.rules, key=lambda r: (r.priority, r.id)):
        if rule.account_id not in (None, op.account_id) or rule.direction not in ("any", direction):
            continue
        try:
            window = window_of(rule.pattern)
            if window is None:
                continue
            text = counterparty if rule.field == "counterparty" else f"{counterparty} || "
            if re.search(rule.pattern, text):
                return window.base()
        except (re.error, ValueError):
            continue
    return None


def learn_from_correction(op: OperationSnapshot, new: Correction,
                          ctx: ImportContext) -> RuleDraft | AliasDraft | None:
    """new — только исправленные поля (None = не меняли). Ничего не пишет: черновик сохраняет ядро."""
    counterparty = (op.counterparty or "").strip()
    if not counterparty or is_anonymous(counterparty, ctx.anonymous_counterparties):
        return None
    if ALWAYS_ASK_CATEGORY.search(counterparty):
        return None        # MTravel: категорию спрашиваем каждый раз, правилом не запоминаем
    type_changed = new.type is not None and new.type != op.type
    category_changed = new.category_id is not None and new.category_id != op.category_id
    person_changed = new.person_id is not None and new.person_id != op.person_id
    if not (type_changed or category_changed or person_changed):
        return None
    new_type = new.type or op.type

    if new_type in DEBT_TYPES:
        if new.person_id is not None and _looks_like_person(op, new.person_id, ctx):
            return _alias(op, new.person_id, ctx)
        return None
    if person_changed and not type_changed and not category_changed:
        if _looks_like_person(op, new.person_id, ctx):
            return _alias(op, new.person_id, ctx)

    # У контрагента есть правило по времени → выученное правило действует только в той же части
    # недели (в рабочие часы или вне их), иначе одна правка отменила бы деление по времени.
    prefix = ""
    window = _timed_window(op, ctx)
    if window is not None:
        if op.ts is None:
            return None  # не знаем, когда была покупка, — лучше не учить ничего
        part = window if window.allows(op.ts) else window.opposite()
        prefix = part.marker()

    code_by_id = {v: k for k, v in ctx.category_ids.items()}
    category_id = None
    if new_type in ("expense", "income"):
        category_id = new.category_id if new.category_id is not None else op.category_id
    person_name = None
    if person_changed:
        person = next((p for p in ctx.people if p.id == new.person_id), None)
        if person:
            person_name = person.full_name or person.display_name
    return RuleDraft(
        priority=LEARNED_PRIORITY,
        origin="learned",
        field="counterparty",
        pattern=prefix + "^" + re.escape(counterparty) + "$",
        direction="in" if op.amount > 0 else "out",
        set_type=new_type,
        set_category_code=code_by_id.get(category_id),
        set_person_full_name=person_name,
    )
