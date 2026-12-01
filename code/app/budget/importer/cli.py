"""python -m budget import-statement <файл…> [--account <code>] [--dry-run] — итог и вопросы (§8.6).

--dry-run  ничего не пишет; контекст берётся из docs/fixtures/seed (как после переноса).
--fresh    вместе с --dry-run: как будто эти выписки ещё не загружали.
Несколько файлов разбираются по очереди, каждый следующий видит операции предыдущих
(Мбанк лучше первым: по нему узнаются свои «ElQR» на Симбанке).
Запись в базу делает ядро (веб или API /imports): эта команда в базу не пишет.
"""
from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path

from .base import ImportPlan, UnsupportedFile
from .detect import detect, parse, resolve
from .matcher import category_names, plan_import
from .seed_context import SEED_DIR, SeedStore

TYPE_LABELS = {"expense": "Расход", "income": "Доход", "transfer": "Перевод между своими",
               "loan_out": "Займ выдан", "loan_back": "Возврат займа", "my_debt": "Мой долг",
               "for_other": "За другого", "inflow": "Поступление от людей", "saving": "Отложил"}


def _money(amount: int) -> str:
    sign = "−" if amount < 0 else ""
    return sign + f"{abs(amount) / 100:,.2f}".replace(",", " ").replace(".", ",")


def format_plan(plan: ImportPlan, store: SeedStore, *, show_lines: bool = False) -> str:
    info = plan.info
    decisions = Counter(l.decision for l in plan.lines)
    fresh = [l for l in plan.lines if l.decision != "duplicate"]
    questions = [l for l in plan.lines if l.question]
    codes = {v: k for k, v in store.category_ids.items()}
    names = {p.id: p.display_name for p in store.people}
    out = [
        f"{info.parser} · {info.account_code} · {info.period_from} — {info.period_to}",
        f"строк {len(plan.lines)}: новых {decisions['new']}, склеено с ручными {decisions['merge']}, "
        f"уже были {decisions['duplicate']}; строк комиссии {sum(l.proposal.is_fee_row_needed for l in fresh)}; "
        f"вопросов {len(questions)}",
        f"приход {_money(sum(l.row.amount for l in plan.lines if l.row.amount > 0))}, "
        f"расход {_money(-sum(l.row.amount for l in plan.lines if l.row.amount < 0))} сом",
    ]
    if fresh:
        by_type: Counter[str] = Counter()
        sums: Counter[str] = Counter()
        for l in fresh:
            by_type[l.proposal.type] += 1
            sums[l.proposal.type] += l.row.amount
        out.append("по типам: " + "; ".join(
            f"{TYPE_LABELS.get(t, t)} {n} ({_money(sums[t])})" for t, n in by_type.most_common()))
    if show_lines:
        for l in fresh:
            p = l.proposal
            category = category_names().get(codes.get(p.category_id, ""), "")
            out.append("  " + " | ".join(filter(None, [
                l.row.ts[:16].replace("T", " "), _money(l.row.amount), l.row.counterparty,
                TYPE_LABELS.get(p.type, p.type), category, names.get(p.person_id), p.comment,
                "склеить" if l.decision == "merge" else None])))
    if questions:
        out.append("вопросы:")
        for n, l in enumerate(questions, 1):
            out.append(f"  {n}. [{l.question.kind}] {l.question.text}")
            out.append("     " + " / ".join(o.label for o in l.question.options))
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    """Разбор без базы (на seed-фикстурах): правила personal.json — прежнего общего файла, как у бюджета №1
    после переноса (`BUDGET_PERSONAL_FILE` или data/personal.json). Контекст бюджета обязателен (accounts.md §1.6)."""
    from budget import personal, scope

    ctx = scope.BudgetCtx(budget_id=0, public_id="", name="import-statement", role="system", db=None,
                          folder=personal.legacy_path().parent, channel="import", personal_file=personal.legacy_path())
    with scope.use(ctx):
        return _main(argv)


def _main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(prog="python -m budget import-statement", description="Разбор банковской выписки")
    ap.add_argument("files", nargs="+", type=Path, help="PDF Симбанка или XLS Мбанка")
    ap.add_argument("--account", help="ожидаемый счёт; если файл от другого — ошибка")
    ap.add_argument("--dry-run", action="store_true", help="только показать, ничего не писать")
    ap.add_argument("--fresh", action="store_true", help="считать, что выписки ещё не загружали")
    ap.add_argument("--lines", action="store_true", help="показать разметку каждой новой строки")
    ap.add_argument("--seed", type=Path, default=SEED_DIR, help=argparse.SUPPRESS)
    args = ap.parse_args(argv)

    if not args.dry_run:
        print("Запись в базу из этой команды не делается: загрузи файл в приложении (Импорт) "
              "или запусти с --dry-run, чтобы посмотреть разбор.", file=sys.stderr)
        return 2
    try:
        store = SeedStore(args.seed, fresh=args.fresh)
    except FileNotFoundError as e:
        print(f"Нет данных для контекста: {e.filename}", file=sys.stderr)
        return 1
    for path in args.files:
        try:
            data = path.read_bytes()
            info = resolve(detect(path.name, data), store.account_rows, args.account)
            rows = parse(data, info)
        except OSError as e:
            print(f"{path}: не открывается ({e.strerror})", file=sys.stderr)
            return 1
        except UnsupportedFile as e:
            print(f"{path.name}: {e}", file=sys.stderr)
            return 1
        if not rows:
            print(f"{path.name}: операций в выписке нет")
            continue
        days = sorted(r.ts[:10] for r in rows)
        plan = plan_import(rows, store.context(info.account_code, days[0], days[-1]))
        store.apply(plan)
        print(f"\n=== {path.name}")
        print(format_plan(plan, store, show_lines=args.lines))
    print("\n--dry-run: ничего не записано")
    return 0


if __name__ == "__main__":
    sys.exit(main())
