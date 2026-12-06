"""plan_import: дубли по line_key (§8.3), разметка, склейка с ручными, сверка с журналом долгов, вопросы (§8.4).

Порядок: дубли → правила и свои переводы → склейка с ручными записями → журнал долгов →
ожидаемые доходы → вопросы (только по непонятному, не больше одного на строку).

Кто главнее: ручная запись > правка с окном времени (override) > журнал долгов >
правила learned/manual/classify > значения по умолчанию.
"""
from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from budget import personal

from . import codes as C
from .base import (DebtEventRef, ImportContext, ImportPlan, OpRef, Option, ParserInfo, PersonRef, PlannedLine,
                   Proposal, Question, RuleRef, StatementRow)
from .common import (ALWAYS_ASK_CATEGORY, envelope_name, is_anonymous, is_hidden_sender, is_person_like, norm_alias,
                     principal, similar)
from .timewindow import window_of

MANUAL_SOURCES = ("manual", "bot", "template")
CLASSIFY_FROM = 100                  # правила с priority >= 100 — классификаторные

UNSORTED_FROM = 500_000              # от 5 000 сом без журнала — «Не разобрано» и вопрос
ASK_ANON_FROM = 10_000               # обезличенное поступление: спрашивать от 100 сом
ASK_MERCHANT_FROM = 10_000           # незнакомый магазин: спрашивать от 100 сом
ASK_DEBT_STRANGER_FROM = 50_000      # сумма как в журнале, но имя другое: спрашивать от 500 сом

DEBT_WINDOW_DAYS = 7
DEBT_ANON_AUTO_DAYS = 2
PAIR_WINDOW_DAYS = 3
SUM_TOLERANCE = 100                  # 1 сом
OWN_MIRROR_SECONDS = 30 * 60
TRANSFER_HINT_SECONDS = 10 * 60
INCOME_WINDOW_DAYS = 3
INCOME_AMOUNT_TOLERANCE = 0.10       # курс $ плавает
INCOME_GUESS_TOLERANCE = 0.03

BASE_CATEGORY_NAMES = {code: name for (_, name), code in C.BY_NAME.items()}
BASE_CATEGORY_NAMES.update({"income.other": "Прочие доходы", "income.salary": "Зарплата",
                            "income.micro": "Микропроекты", "income.family": "От семьи",
                            "income.interest": "Проценты банка"})


def category_names() -> dict[str, str]:
    """Подписи категорий по коду. personal.json — свой у бюджета, поэтому читается на каждый разбор (§1.6)."""
    names = {code: name for (_, name), code in C.by_name().items()}
    names.update(BASE_CATEGORY_NAMES)
    names.update(personal.get("category_names") or {})          # свои источники дохода — из personal.json
    # без personal.json названий группы «близкого человека» нет — нейтральные подписи
    names.setdefault(C.PARTNER_RENT, "Квартира")
    names.setdefault(C.PARTNER_OTHER, "Близкий человек — прочее")
    return names


# ------------------------------------------------------------------ мелочи
def rule_matches(rule: RuleRef, *, counterparty: str | None, description: str | None, amount: int,
                 account_id: int, ts: str) -> bool:
    """Подходит ли правило. Одна проверка для импорта и для «перекрасить похожие» в ядре.
    field='any' — поиск по строке «контрагент || описание»."""
    if rule.account_id is not None and rule.account_id != account_id:
        return False
    if (rule.direction == "in" and amount <= 0) or (rule.direction == "out" and amount >= 0):
        return False
    if rule.amount_min is not None and abs(amount) < rule.amount_min:
        return False
    if rule.amount_max is not None and abs(amount) > rule.amount_max:
        return False
    if (rule.ts_from and ts < rule.ts_from) or (rule.ts_to and ts > rule.ts_to):
        return False
    cp, desc = counterparty or "", description or ""
    text = cp if rule.field == "counterparty" else desc if rule.field == "description" else f"{cp} || {desc}"
    try:
        window = window_of(rule.pattern)  # день недели и время суток, если заданы
        if window is not None and not window.allows(ts):
            return False
        return re.search(rule.pattern, text) is not None
    except (re.error, ValueError):
        return False


def _dt(ts: str) -> datetime:
    return datetime.fromisoformat(ts)


def _day(ts: str) -> date:
    return date.fromisoformat(ts[:10])


def _money(amount: int) -> str:
    s = f"{abs(amount) / 100:,.2f}".replace(",", " ").replace(".", ",")
    return s[:-3] if s.endswith(",00") else s


def _short(ts_or_day: str) -> str:
    return f"{ts_or_day[8:10]}.{ts_or_day[5:7]}"


@dataclass
class _Item:
    row: StatementRow
    proposal: Proposal
    anon: bool
    person_like: bool
    alias_person: int | None
    rule: RuleRef | None = None
    category_code: str | None = None
    confident: bool = False          # разметка из правила или журнала, а не по умолчанию
    default_kind: str | None = None  # 'unsorted' | 'merchant' — почему стоит спросить
    decision: str = "new"
    merge_with: int | None = None
    question: Question | None = None

    @property
    def locked(self) -> bool:
        """Правка владельца с окном времени: журнал долгов её не перебивает."""
        return self.rule is not None and bool(self.rule.ts_from or self.rule.ts_to)


class _Planner:
    def __init__(self, ctx: ImportContext):
        self.ctx = ctx
        self.code_by_id = {v: k for k, v in ctx.category_ids.items()}
        self.people: dict[int, PersonRef] = {p.id: p for p in ctx.people}
        owners: dict[str, set[int]] = defaultdict(set)
        for p in ctx.people:
            for a in p.aliases_norm:
                owners[a].add(p.id)
        self.alias_owner = {a: next(iter(ids)) for a, ids in owners.items() if len(ids) == 1}
        self.rules = sorted(ctx.rules, key=lambda r: (r.priority, r.id))

    # -------------------------------------------------------------- справочное
    def cat_id(self, code: str | None) -> int | None:
        return self.ctx.category_ids.get(code) if code else None

    def person_by_alias(self, counterparty: str) -> int | None:
        if is_anonymous(counterparty, self.ctx.anonymous_counterparties):
            return None
        return self.alias_owner.get(norm_alias(counterparty))

    def person_by_envelope(self, row: StatementRow) -> int | None:
        """Подарок конвертом: имя — в середине описания («… / Арман Т. / …»). Человек привязывается только при
        ТОЧНОМ совпадении с алиасом; по имени и первой букве фамилии не угадываем (решение мозга, T4-R3)."""
        name = envelope_name(row.description) or envelope_name(row.counterparty)
        return self.alias_owner.get(norm_alias(name)) if name else None

    def name(self, person_id: int) -> str:
        p = self.people.get(person_id)
        return p.display_name if p else f"человек №{person_id}"

    def category_options(self, codes: list[str]) -> list[Option]:
        return [Option(f"cat:{self.ctx.category_ids[c]}", self.category_name(c))
                for c in codes if c in self.ctx.category_ids]

    def category_name(self, code: str) -> str:
        return self.ctx.category_names.get(self.ctx.category_ids.get(code)) or category_names().get(code, code)

    def set_category(self, item: _Item, code: str | None) -> None:
        item.category_code = code
        item.proposal.category_id = self.cat_id(code)

    # -------------------------------------------------------------- дубли
    def split_duplicates(self, rows: list[StatementRow]) -> set[int]:
        """Индексы уже импортированных строк. Сначала точный line_key; затем — тот же счёт, время и
        описание с суммой между «без комиссии» и «с комиссией» (перенос для займов считал ключ
        по полной сумме или по сумме из журнала долгов)."""
        free = set(self.ctx.existing_line_keys)
        dup: set[int] = set()
        for i, r in enumerate(rows):
            if r.line_key in free:
                free.discard(r.line_key)
                dup.add(i)
        loose: dict[tuple[str, str, str], list[tuple[int, str]]] = defaultdict(list)
        for key in sorted(free):
            parts = key.split("|")
            if len(parts) == 5 and parts[2].lstrip("-").isdigit():
                loose[(parts[0], parts[1], parts[3])].append((int(parts[2]), key))
        for i, r in enumerate(rows):
            if i in dup:
                continue
            code, ts, _, digest, _ = r.line_key.split("|")
            lo, hi = sorted((r.amount, principal(r)))
            found = [c for c in loose.get((code, ts, digest), []) if lo <= c[0] <= hi]
            if found:
                best = min(found, key=lambda c: abs(c[0] - principal(r)))
                loose[(code, ts, digest)].remove(best)
                dup.add(i)
        return dup

    # -------------------------------------------------------------- разметка
    def classify(self, row: StatementRow) -> _Item:
        acc = self.ctx.account
        alias = self.person_by_alias(row.counterparty)
        if alias is None:
            alias = self.person_by_envelope(row)
        always_ask = row.amount < 0 and bool(ALWAYS_ASK_CATEGORY.search(f"{row.counterparty} {row.description}"))
        item = _Item(
            row=row,
            proposal=Proposal(type=None),
            anon=is_hidden_sender(row.counterparty, row.description),
            person_like=alias is not None or is_person_like(row.counterparty, row.description, acc.format),
            alias_person=alias,
        )
        rule = None if always_ask else next((r for r in self.rules if rule_matches(
            r, counterparty=row.counterparty, description=row.description, amount=row.amount,
            account_id=acc.id, ts=row.ts)), None)
        if (rule is None or rule.priority >= CLASSIFY_FROM) and self.own_mirror(row):
            item.proposal = Proposal(type="transfer", comment="перевод из своего Мбанка")
            item.confident = True
            return item
        if always_ask:      # MTravel и т. п.: категорию не подставляем никогда — спросим (решение владельца)
            item.proposal = Proposal(type="expense", person_id=alias)
            item.default_kind = "ask_category"
            self.set_category(item, C.UNSORTED)
        elif rule is not None and (rule.set_type or rule.set_category_id):
            self.apply_rule(item, rule)
        else:
            self.apply_default(item)
            if rule is not None:  # правило только про человека или комментарий
                item.rule = rule
                item.proposal.rule_id = rule.id
                item.proposal.person_id = rule.set_person_id or item.proposal.person_id
                item.proposal.comment = rule.set_comment or item.proposal.comment
        self.name_the_envelope(item)
        return item

    def name_the_envelope(self, item: _Item) -> None:
        """Подарок конвертом: имя из описания — в комментарий (людей не заводим и не угадываем), T4-R3."""
        row = item.row
        name = envelope_name(row.description) or envelope_name(row.counterparty)
        if not name or item.proposal.type not in ("expense", "inflow") or item.proposal.person_id is not None:
            return
        if item.proposal.type == "inflow":
            item.proposal.comment = ("подарок (перевод с денежным конвертом)" if item.anon
                                     else f"подарок от {name} (перевод с денежным конвертом)")
        else:
            item.proposal.comment = f"подарок на день рождения: {name} (перевод с денежным конвертом)"

    def apply_rule(self, item: _Item, rule: RuleRef) -> None:
        code = self.code_by_id.get(rule.set_category_id) if rule.set_category_id else None
        income = rule.set_category_id in self.ctx.income_category_ids or bool(code and code.startswith("income."))
        typ = rule.set_type or ("income" if income else "expense")
        person = rule.set_person_id
        if person is None and (typ in ("inflow", "income") or code in (C.TREATS, C.PARENTS)):
            person = item.alias_person
        item.rule = rule
        item.confident = True
        item.category_code = code
        item.proposal = Proposal(type=typ, category_id=rule.set_category_id, person_id=person,
                                 comment=rule.set_comment, rule_id=rule.id)

    def apply_default(self, item: _Item) -> None:
        row = item.row
        if row.amount > 0:
            item.proposal = Proposal(type="inflow", person_id=item.alias_person)
            return
        item.proposal = Proposal(type="expense", person_id=item.alias_person)
        if -row.amount >= UNSORTED_FROM:
            item.default_kind = "unsorted"
            self.set_category(item, C.UNSORTED)
        else:
            item.default_kind = None if item.person_like else "merchant"
            self.set_category(item, C.TREATS)

    def own_mirror(self, row: StatementRow) -> bool:
        """«ElQR» на Симбанке — зеркало QR-перевода из своего Мбанка себе же."""
        if self.ctx.account.format != "simbank_pdf" or row.counterparty.strip() != "ElQR" or row.amount <= 0:
            return False
        mbank = {a.id for a in self.ctx.accounts if a.format == "mbank_xls"}
        return any(
            o.account_id in mbank and o.amount == -row.amount and "Simbank" in (o.merchant or "")
            and abs((_dt(o.ts) - _dt(row.ts)).total_seconds()) < OWN_MIRROR_SECONDS
            for o in self.ctx.existing_ops
        )

    def partner_refunds(self, items: list[_Item]) -> None:
        """Её деньги в месяц, когда была оплата хозяйке, — возврат за квартиру."""
        rent_id = self.cat_id(C.PARTNER_RENT)
        months = {i.row.ts[:7] for i in items if i.category_code == C.PARTNER_RENT and i.row.amount < 0}
        months |= {o.ts[:7] for o in self.ctx.existing_ops
                   if rent_id is not None and o.category_id == rent_id and o.amount < 0}
        for i in items:
            if i.category_code != C.PARTNER_OTHER or i.row.amount <= 0 or i.locked:
                continue
            if i.rule is None or i.rule.priority < CLASSIFY_FROM:
                continue
            if i.row.ts[:7] in months:
                self.set_category(i, C.PARTNER_RENT)
                i.proposal.comment = "её возврат за квартиру"
            else:
                i.proposal.comment = "её возврат"

    # -------------------------------------------------------------- склейка с ручными
    def merge_manual(self, items: list[_Item]) -> None:
        acc = self.ctx.account
        manual = [o for o in self.ctx.existing_ops
                  if o.source in MANUAL_SOURCES and o.statement_line_id is None and o.account_id == acc.id]
        if not manual:
            return
        window = 1 if acc.format == "mbank_xls" else 2
        cands: dict[int, list[OpRef]] = {}
        pairs: list[tuple[float, int, int]] = []
        by_id = {o.id: o for o in manual}
        for n, item in enumerate(items):
            r = item.row
            amounts = {r.amount}
            if acc.kind == "credit_card" and r.fee:
                amounts.add(principal(r))
            found = [o for o in manual if o.amount in amounts and abs((_day(o.ts) - _day(r.ts)).days) <= window]
            found.sort(key=lambda o: (abs((_dt(o.ts) - _dt(r.ts)).total_seconds()), o.id))
            cands[n] = found
            pairs += [(abs((_dt(o.ts) - _dt(r.ts)).total_seconds()), n, o.id) for o in found]
        used: set[int] = set()
        chosen: dict[int, OpRef] = {}
        for _, n, op_id in sorted(pairs):
            if n not in chosen and op_id not in used:
                chosen[n] = by_id[op_id]
                used.add(op_id)
        for n, op in chosen.items():
            self.apply_merge(items[n], op, cands[n], used)

    def apply_merge(self, item: _Item, op: OpRef, found: list[OpRef], used: set[int]) -> None:
        r = item.row
        needs_fee = bool(r.fee) and op.amount == principal(r) and op.type != "for_other"
        if needs_fee:  # строку комиссии владелец мог уже записать сам
            child = next((o for o in self.ctx.existing_ops
                          if o.account_id == op.account_id and o.id not in used and o.amount == -r.fee
                          and o.source in MANUAL_SOURCES and o.statement_line_id is None and o.ts == op.ts), None)
            if child:
                used.add(child.id)
                needs_fee = False
        auto = item.proposal
        differs = False
        if item.confident:
            differs = auto.type != op.type or bool(
                auto.category_id and op.category_id and auto.category_id != op.category_id)
        if auto.person_id and op.person_id and auto.person_id != op.person_id:
            differs = True
        several = len({(o.type, o.category_id, o.person_id) for o in found}) > 1
        if several or differs:
            options = [Option(f"merge:{o.id}", self.op_label(o)) for o in found[:4]]
            options.append(Option("new", "Нет, это другая операция"))
            text = (f"{_money(r.amount)} сом {_short(r.ts)} «{r.counterparty}»: это та же операция, "
                    "что записана вручную?")
            item.question = Question("merge", text, options)
        item.decision = "merge"
        item.merge_with = op.id
        item.confident = True
        item.default_kind = None
        item.category_code = self.code_by_id.get(op.category_id) if op.category_id else None
        item.proposal = Proposal(type=op.type, category_id=op.category_id, person_id=op.person_id,
                                 is_fee_row_needed=needs_fee)

    def op_label(self, op: OpRef) -> str:
        parts = [f"{_short(op.ts)}, {_money(op.amount)} сом"]
        code = self.code_by_id.get(op.category_id) if op.category_id else None
        if code:
            parts.append(self.category_name(code))
        if op.person_id:
            parts.append(self.name(op.person_id))
        if op.merchant:
            parts.append(op.merchant)
        return "Да: " + " · ".join(parts)

    # -------------------------------------------------------------- журнал долгов
    @staticmethod
    def may_be_debt(item: _Item) -> bool:
        """Свой перевод с долгом не сверяем. Исключение — взнос наличными через терминал:
        так мог вернуть долг другой человек (CASH IN ДОСКРЕДО — это всегда свой Симбанк)."""
        if item.proposal.type != "transfer":
            return True
        desc = item.row.description
        return item.row.amount > 0 and "CASH IN" in desc and "ДОСКРЕДО" not in desc
    def tier(self, item: _Item, person_id: int) -> int:
        """0 — имя совпало, 1 — отправитель обезличен, 2 — другое имя."""
        if item.alias_person is not None:
            return 0 if item.alias_person == person_id else 2
        p = self.people.get(person_id)
        if p and not item.anon and any(
                similar(n, item.row.counterparty) for n in (p.full_name, p.display_name) if n):
            return 0
        return 1 if item.anon else 2

    @staticmethod
    def hit(row: StatementRow, amount: int) -> str | None:
        full = abs(row.amount)
        base = full - row.fee
        if abs(full - amount) <= SUM_TOLERANCE:
            return "full"
        if abs(base - amount) <= SUM_TOLERANCE:
            return "principal"
        if base - SUM_TOLERANCE <= amount <= full + SUM_TOLERANCE:
            return "partial"
        return None

    def mark_debt(self, item: _Item, event: DebtEventRef, comment: str, fee_row: bool) -> None:
        typ = "loan_out" if event.kind == "lent" else "loan_back"
        item.proposal = Proposal(type=typ, person_id=event.person_id, comment=comment,
                                 debt_event_id=event.id, is_fee_row_needed=fee_row)
        item.category_code = None
        item.confident = True
        item.default_kind = None
        item.question = None

    def match_debts(self, items: list[_Item]) -> None:
        events = sorted((e for e in self.ctx.debt_events
                         if not e.has_operations and e.kind in ("lent", "repaid")),
                        key=lambda e: (e.date, e.id))
        free = [i for i in items if i.decision == "new" and self.may_be_debt(i) and not i.locked]
        used: set[int] = set()
        unmatched: list[DebtEventRef] = []
        suggestions: list[tuple[int, int, int, _Item, DebtEventRef]] = []
        for e in events:
            sign = -1 if e.kind == "lent" else 1
            found = []
            for n, item in enumerate(free):
                if n in used or item.row.amount * sign <= 0:
                    continue
                days = abs((_day(item.row.ts) - date.fromisoformat(e.date)).days)
                if days > DEBT_WINDOW_DAYS:
                    continue
                kind = self.hit(item.row, e.amount)
                if kind:
                    found.append((self.tier(item, e.person_id), days, n, kind))
            found.sort()
            if found and (found[0][0] == 0 or (found[0][0] == 1 and found[0][1] <= DEBT_ANON_AUTO_DAYS)):
                tier, days, n, kind = found[0]
                item = free[n]
                rivals = self.rivals(item, e, events, days) if tier == 1 and kind != "partial" else []
                if rivals:
                    self.ask_which_debt(item, [e, *rivals])
                    continue
                used.add(n)
                note = f"журнал долгов: {_short(e.date)}, {_money(e.amount)}"
                if tier == 1:
                    note += "; отправитель не виден, сверено по сумме и дате"
                full = abs(abs(item.row.amount) - e.amount) <= SUM_TOLERANCE
                self.mark_debt(item, e, note, fee_row=e.kind == "lent" and bool(item.row.fee) and not full)
                continue
            unmatched.append(e)
            for tier, days, n, kind in found:
                item = free[n]
                if kind == "partial" or (tier == 2 and item.alias_person is not None):
                    continue  # получатель известен и это другой человек — не спрашиваем
                if tier == 1 or (tier == 2 and (item.person_like or item.anon)
                                 and abs(item.row.amount) >= ASK_DEBT_STRANGER_FROM):
                    suggestions.append((tier, days, n, item, e))
                    break
        self.match_pairs(unmatched, free, used)
        asked_events: set[int] = set()
        for _, days, n, item, e in sorted(suggestions, key=lambda s: s[:3]):
            if n in used or item.question or item.locked or e.id in asked_events:
                continue
            if item.rule is not None and not item.anon and not item.person_like:
                continue
            verb = "возврат долга от" if e.kind == "repaid" else "займ для"
            text = (f"{_money(item.row.amount)} сом {_short(item.row.ts)} «{item.row.counterparty}» — это {verb} "
                    f"«{self.name(e.person_id)}» (в журнале {_short(e.date)}, {_money(e.amount)})?")
            item.question = Question("debt_match", text, [
                Option(f"debt:{e.id}", f"Да, это {self.name(e.person_id)}"),
                Option("new", "Нет"),
            ])
            asked_events.add(e.id)

    def rivals(self, item: _Item, event: DebtEventRef, events: list[DebtEventRef], days: int) -> list[DebtEventRef]:
        """Другие люди с такой же суммой в тот же срок: анонимный перевод не отличить."""
        out = []
        for other in events:
            if other.id == event.id or other.kind != event.kind or other.person_id == event.person_id:
                continue
            if abs((_day(item.row.ts) - date.fromisoformat(other.date)).days) != days:
                continue
            if self.hit(item.row, other.amount) in ("full", "principal"):
                out.append(other)
        return out

    def ask_which_debt(self, item: _Item, events: list[DebtEventRef]) -> None:
        if item.question:
            return
        text = f"{_money(item.row.amount)} сом {_short(item.row.ts)}: по сумме подходят несколько долгов. Чей это?"
        options = [Option(f"debt:{e.id}", f"{self.name(e.person_id)} (журнал {_short(e.date)}, {_money(e.amount)})")
                   for e in events[:4]]
        options.append(Option("new", "Ничей из них"))
        item.question = Question("debt_match", text, options)

    def match_pairs(self, unmatched: list[DebtEventRef], free: list[_Item], used: set[int]) -> None:
        """Один займ из журнала ушёл двумя переводами."""
        for e in unmatched:
            if e.kind != "lent":
                continue
            pool = [(n, i) for n, i in enumerate(free)
                    if n not in used and i.row.amount < 0 and self.tier(i, e.person_id) == 0
                    and abs((_day(i.row.ts) - date.fromisoformat(e.date)).days) <= PAIR_WINDOW_DAYS]
            pair = next(((a, b) for x, a in enumerate(pool) for b in pool[x + 1:]
                         if abs(-(a[1].row.amount + b[1].row.amount) - e.amount) / e.amount <= 0.03), None)
            if not pair:
                continue
            total = -(pair[0][1].row.amount + pair[1][1].row.amount)
            base = -(principal(pair[0][1].row) + principal(pair[1][1].row))
            fee_row = abs(total - e.amount) > SUM_TOLERANCE and abs(base - e.amount) <= SUM_TOLERANCE
            note = (f"журнал долгов: {_short(e.date)}, {_money(e.amount)} "
                    f"(двумя переводами, в выписке {_money(total)})")
            for n, item in pair:
                used.add(n)
                self.mark_debt(item, e, note, fee_row=fee_row and bool(item.row.fee))

    # -------------------------------------------------------------- комиссия
    def fee_rows(self, items: list[_Item]) -> None:
        """Комиссия банка — отдельной строкой. Кроме «за другого»: там он возвращает всю сумму.
        Для займов из журнала и склеек это уже решено при сверке."""
        for i in items:
            if i.decision != "new" or i.proposal.type == "for_other" or i.proposal.debt_event_id:
                continue
            i.proposal.is_fee_row_needed = i.row.fee > 0

    # -------------------------------------------------------------- ожидаемые доходы
    def link_incomes(self, items: list[_Item]) -> None:
        taken: set[int] = set()
        for item in items:
            p, r = item.proposal, item.row
            if r.amount <= 0 or item.decision != "new":
                continue
            day = _day(r.ts)
            near = [x for x in self.ctx.expected_incomes if x.id not in taken
                    and date.fromisoformat(x.window_from) - timedelta(days=INCOME_WINDOW_DAYS) <= day
                    <= date.fromisoformat(x.window_to) + timedelta(days=INCOME_WINDOW_DAYS)]
            if p.type == "income":
                found = next((x for x in near if x.category_id and x.category_id == p.category_id), None)
                if not found:
                    continue
                p.expected_income_id = found.id
                taken.add(found.id)
                if found.amount_kgs and abs(r.amount - found.amount_kgs) > found.amount_kgs * INCOME_AMOUNT_TOLERANCE:
                    self.ask_income(item, found, f"cat:{p.category_id}")
            elif p.type == "inflow" and not item.question:
                found = next((x for x in near if x.category_id and x.amount_kgs
                              and abs(r.amount - x.amount_kgs) <= x.amount_kgs * INCOME_GUESS_TOLERANCE), None)
                if found:
                    taken.add(found.id)
                    self.ask_income(item, found, f"cat:{found.category_id}")

    def ask_income(self, item: _Item, income, yes_code: str) -> None:
        r = item.row
        text = (f"Пришло {_money(r.amount)} сом {_short(r.ts)} («{r.counterparty}»). Это «{income.source}» "
                f"(ждали ≈ {_money(income.amount_kgs)})?")
        options = [Option(yes_code, f"Да, это {income.source}")]
        options += [o for o in self.category_options([C.INCOME_OTHER]) if o.code != yes_code]
        options.append(Option("new", "Нет, оставить как есть"))
        item.question = Question("category", text, options)

    # -------------------------------------------------------------- вопросы
    def ask(self, item: _Item) -> None:
        if item.question or item.decision != "new" or item.proposal.type in ("loan_out", "loan_back"):
            return
        if item.locked:
            return
        p, r = item.proposal, item.row
        head = f"{_money(r.amount)} сом {_short(r.ts)}"
        unclear = p.type == "inflow" or item.default_kind is not None
        if unclear and self.looks_like_own_transfer(r):
            item.question = Question("transfer", f"{head} «{r.counterparty}» — это перевод между своими счетами?",
                                     [Option("transfer", "Да, перевод между своими"), Option("new", "Нет")])
        elif p.type == "inflow" and item.anon and p.person_id is None:
            if r.amount >= ASK_ANON_FROM:
                item.question = self.who_sent(r, head)
        elif p.type == "inflow" and p.person_id is not None:
            person = self.people.get(p.person_id)
            if person and person.owed_to_me > 0 and r.amount <= person.owed_to_me * 1.05:
                text = (f"{head} от «{person.display_name}» — это возврат долга? "
                        f"Сейчас должен {_money(person.owed_to_me)}.")
                item.question = Question("debt_match", text, [
                    Option(f"person:{person.id}", "Да, возврат долга"), Option("new", "Нет, оставить поступлением")])
        elif item.default_kind == "ask_category":
            options = self.category_options([C.TRAVEL, C.PARTNER_OTHER, C.SHOP_OTHER, C.OTHER])
            item.question = Question(
                "category", f"{head} «{r.counterparty}» — в какую категорию записать? Такие траты бывают разными: "
                            f"поездка, билеты для близкого человека, покупка.", options + [Option("new", "Разберу потом")])
        elif item.default_kind == "unsorted":
            options = self.category_options([C.TREATS, C.PARENTS, C.SHOP_OTHER, C.OTHER])
            if p.person_id is not None:
                options.insert(0, Option(f"person:{p.person_id}", f"Дал в долг: {self.name(p.person_id)}"))
            item.question = Question(
                "category", f"Крупный перевод {head} → «{r.counterparty}», в журнале долгов его нет. Что это?",
                options + [Option("new", "Разберу потом")])
        elif item.default_kind == "merchant" and -r.amount >= ASK_MERCHANT_FROM:
            options = self.category_options([C.CAFE, C.GROCERIES, C.COFFEE, C.SHOP_OTHER, C.OTHER])
            item.question = Question("category", f"{head} «{r.counterparty}» — что это за трата?",
                                     options + [Option("new", "Оставить как предложено")])

    def looks_like_own_transfer(self, r: StatementRow) -> bool:
        return any(
            o.account_id != self.ctx.account.id and o.amount in (-r.amount, -principal(r))
            and o.type not in ("loan_out", "loan_back", "for_other", "my_debt")
            and abs((_dt(o.ts) - _dt(r.ts)).total_seconds()) <= TRANSFER_HINT_SECONDS
            for o in self.ctx.existing_ops
        )

    def who_sent(self, r: StatementRow, head: str) -> Question:
        debtors = [p for p in self.ctx.people if p.owed_to_me > 0 and p.owed_to_me >= r.amount * 0.95]
        debtors.sort(key=lambda p: (abs(p.owed_to_me - r.amount) > r.amount * 0.05, p.owed_to_me - r.amount, p.id))
        options = [Option(f"person:{p.id}", f"{p.display_name} — возврат долга (должен {_money(p.owed_to_me)})")
                   for p in debtors[:3]]
        options += [Option(o.code, "Это доход") for o in self.category_options([C.INCOME_OTHER])]
        if r.counterparty.strip() == "ElQR":  # так выглядит и свой перевод, если Мбанк ещё не загружен
            options.append(Option("transfer", "Это мой перевод между счетами"))
        options.append(Option("new", "Оставить «Поступление от людей»"))
        return Question("person", f"От кого пришло {head}? В выписке видно только «{r.counterparty}».", options)


def plan_import(rows: list[StatementRow], ctx: ImportContext) -> ImportPlan:
    planner = _Planner(ctx)
    duplicates = planner.split_duplicates(rows)
    # классифицируются и дубли: оплата хозяйке из прошлой загрузки влияет на разметку возвратов
    everything = [planner.classify(r) for r in rows]
    planner.partner_refunds(everything)
    items = [item for n, item in enumerate(everything) if n not in duplicates]
    planner.merge_manual(items)
    planner.match_debts(items)
    planner.fee_rows(items)
    planner.link_incomes(items)
    for item in items:
        planner.ask(item)

    parser = ctx.account.format or "simbank_pdf"
    days = sorted(r.ts[:10] for r in rows)
    info = ParserInfo(parser, ctx.account.code, days[0] if days else None, days[-1] if days else None)
    plan = ImportPlan(info=info)
    for n, item in enumerate(everything):
        if n in duplicates:
            plan.lines.append(PlannedLine(row=item.row, decision="duplicate", proposal=item.proposal))
        else:
            plan.lines.append(PlannedLine(row=item.row, decision=item.decision, proposal=item.proposal,
                                          merge_with=item.merge_with, question=item.question))
    return plan
