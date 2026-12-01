"""Ручная проверка на КОПИИ рабочей базы (не pytest).

    python tests/export/make_check.py
Рабочую базу открывает только на чтение; копия и книга — в data/_b5_check/ (личные данные, удалить после проверки).
"""
from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

APP = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(APP))

from budget import db, timeutil  # noqa: E402
from budget.export.xlsx import build_workbook  # noqa: E402
from budget.services import forecast, plan, reports  # noqa: E402

PROJECT = APP.parents[1]
OUT = PROJECT / "data" / "_b5_check"


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    source = sqlite3.connect((PROJECT / "data" / "budget.sqlite").as_uri() + "?mode=ro", uri=True)
    target = sqlite3.connect(OUT / "copy.sqlite")
    source.backup(target)
    source.close()
    target.close()
    today = timeutil.today()
    database = db.Database(OUT / "copy.sqlite")
    with database.read() as conn:
        full = build_workbook(conn, None, None, OUT / "full.xlsx", today=today)
        build_workbook(conn, "2026-10", "2026-11", OUT / "period_nodetails.xlsx", today=today, bank_details=False)
    with database.write() as conn:  # копия: ожидания месяца, как делает API перед прогнозом
        plan.create_plan_incomes(conn, [timeutil.current_month()])
    with database.read() as conn:
        outlook = forecast.forecast(conn)
        months = {m["month"]: m for m in reports.months_series(conn)["items"]}
        owed = {r["display_name"]: r["owed_to_me"] for r in conn.execute("SELECT * FROM v_person_debt")
                if r["owed_to_me"] >= 100}
    expected = {
        "months": {m: [v["income"] / 100, v["real_expenses"] / 100] for m, v in months.items()},
        "owed_total": sum(owed.values()) / 100,
        "owed_max": max(owed.values()) / 100,
        **{k: outlook[k] / 100 for k in ("on_hand_a", "on_hand_b", "saved", "spendable", "after_regular",
                                          "spendable_per_day")},
    }
    (OUT / "expected.json").write_text(json.dumps(expected, ensure_ascii=False, indent=1), encoding="utf-8")
    print(full)
    print(json.dumps(expected, ensure_ascii=False))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
