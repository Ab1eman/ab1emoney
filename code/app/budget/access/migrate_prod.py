"""`python -m budget accounts migrate` — перенос базы до аккаунтов в бюджет №1 (docs/accounts.md §6).

Ничего не делает, если core.sqlite уже есть. Порядок:
1. integrity_check старой базы; владелец: Telegram id (--admin-tg-id → settings.tg_allowed_user_ids базы →
   TG_ALLOWED_USER_IDS, ровно один), почта (--admin-email → personal.json owner_email), имя (owner_name);
2. budgets/<public_id>/budget.sqlite — копией через sqlite3 backup (не копированием файла при открытом WAL), 009;
3. photos/, imports/, exports/ → в папку бюджета; personal.json — копией (оригинал остаётся для отката);
4. core.sqlite собирается во временном файле: бюджет «Мой бюджет», админ, участие owner, tg_* → instance_settings,
   share_routes из share_links (и отозванные — чтобы старые ссылки отвечали 404 тем же путём);
5. сверка цифр «до» (старый файл) и «после» (новый): строки каждой таблицы, сумма по месяцам, сальдо по людям,
   контрольные цифры. Расхождение или ошибка — всё возвращается как было, код выхода ≠ 0;
6. только после сверки: core.sqlite ставится на место, старый файл → budget.sqlite.pre-accounts-<дата>.

Откат после успешного переноса (§6.4) — rollback(): budgets/<id>/budget.sqlite → data/budget.sqlite, фото назад,
core.sqlite в сторону. Старый код пропускает незнакомую миграцию 009 и не видит столбец user_id.
"""
from __future__ import annotations

import json
from contextlib import closing
import shutil
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

from budget import personal, scope, timeutil
from budget.access import budgets, core, shares, telegram_settings, users
from budget.access.core import CoreDB
from budget.config import Config
from budget.db import Database

MOVED_DIRS = ("photos", "imports", "exports")
CONTROL_MONTH = "2026-11"


class MigrationStop(Exception):
    """Перенос остановлен до изменений (или откатан). Текст — для человека."""


@dataclass
class Result:
    public_id: str = ""
    before: dict = field(default_factory=dict)
    after: dict = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    @property
    def same(self) -> bool:
        return self.before == self.after


# ------------------------------------------------------------------ сверка цифр
def numbers(path: Path) -> dict:
    """Цифры базы для сверки до/после. Только чтение (mode=ro)."""
    from budget.services import debts, reports

    db = Database(path, readonly=True)
    ctx = scope.BudgetCtx(budget_id=0, public_id="", name="verify", role="system", db=db, folder=path.parent)
    with scope.use(ctx), db.read() as conn:
        tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' "
                                             "AND name NOT LIKE 'sqlite_%' AND name <> 'schema_migrations' ORDER BY name")]
        counts = {t: conn.execute(f'SELECT count(*) FROM "{t}"').fetchone()[0] for t in tables}  # noqa: S608
        by_month = {r[0]: r[1] for r in conn.execute(
            "SELECT month, SUM(amount_kgs) FROM v_ops GROUP BY month ORDER BY month")}
        by_person = {str(r[0]): [r[1], r[2]] for r in conn.execute(
            "SELECT person_id, owed_to_me, i_owe FROM v_person_debt ORDER BY person_id")}
        total_ops = conn.execute("SELECT count(*) FROM operations WHERE deleted_at IS NULL").fetchone()[0]
        control = {"owed_to_me_total": debts.debts_out(conn)["owed_to_me_total"],
                   f"real_expenses_{CONTROL_MONTH}": reports.real_expenses(conn, CONTROL_MONTH),
                   f"income_{CONTROL_MONTH}": reports.income_split(conn, CONTROL_MONTH)[0],
                   "operations": total_ops}
    counts.pop("audit_log", None)       # журнал не меняется переносом, но 009 добавляет столбец — считаем отдельно
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as raw:
        audit_rows = raw.execute("SELECT count(*) FROM audit_log").fetchone()[0]
    return {"tables": counts, "audit_log": audit_rows, "by_month": by_month, "by_person": by_person,
            "control": control}


# ------------------------------------------------------------------ владелец
def _owner(config: Config, legacy: Path, admin_tg_id: int | None, admin_email: str | None) -> tuple[int | None, str | None, str]:
    own = {}
    legacy_personal = personal.legacy_path()
    if legacy_personal.is_file():
        own = json.loads(legacy_personal.read_text(encoding="utf-8"))
    tg = admin_tg_id
    if tg is None:
        with closing(sqlite3.connect(legacy.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
            r = conn.execute("SELECT value FROM settings WHERE key='tg_allowed_user_ids'").fetchone()
        ids = sorted(set(json.loads(r[0]))) if r else sorted(config.tg_allowed_user_ids)
        if len(ids) != 1:
            raise MigrationStop(f"Не понять Telegram id владельца (в настройках {len(ids)} id). "
                                "Укажи явно: --admin-tg-id <число>")
        tg = int(ids[0])
    email = (admin_email or own.get("owner_email") or "").strip().lower() or None
    if email is None and config.auth_mode == "cf_access":
        raise MigrationStop("Не знаю почту владельца для входа через Cloudflare Access. "
                            "Укажи --admin-email или добавь owner_email в personal.json")
    name = users.clean_name(own.get("owner_name"), "Владелец")
    return tg, email, name


# ------------------------------------------------------------------ перенос
def migrate(config: Config, *, admin_tg_id: int | None = None, admin_email: str | None = None,
            verify=numbers) -> Result:
    data = config.data_dir
    legacy, core_file = config.legacy_db_path, core.core_path(data)
    result = Result()
    if core_file.is_file():
        result.notes.append("core.sqlite уже есть — переносить нечего.")
        return result
    if not legacy.is_file():
        raise MigrationStop(f"Нет старой базы {legacy}. Новая установка переноса не требует: python -m budget serve")
    with closing(sqlite3.connect(legacy)) as conn:
        state = conn.execute("PRAGMA integrity_check").fetchone()[0]
        if state != "ok":
            raise MigrationStop(f"Старая база повреждена (integrity_check: {state}). Перенос не начат.")
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")       # всё из WAL — в основной файл до копии
    tg, email, name = _owner(config, legacy, admin_tg_id, admin_email)
    result.before = _measure_legacy(config, legacy, verify)

    public_id = budgets.new_public_id()
    folder = data / "budgets" / public_id
    staged_core = data / "core.sqlite.new"
    moved: list[tuple[Path, Path]] = []
    try:
        folder.mkdir(parents=True, exist_ok=False)
        target = folder / "budget.sqlite"
        src, dst = sqlite3.connect(legacy.resolve().as_uri() + "?mode=ro", uri=True), sqlite3.connect(target)
        try:
            src.backup(dst)
        finally:
            src.close()
            dst.close()
        db = Database(target)
        ctx = scope.BudgetCtx(budget_id=0, public_id=public_id, name=budgets.DEFAULT_NAME, role="system", db=db,
                              folder=folder, channel="migration")
        with scope.use(ctx):
            applied = db.init()                           # 009 (и всё, чего не хватало)
        result.notes.append(f"Схема бюджета: применены {applied or 'ничего'}.")
        for name_ in MOVED_DIRS:
            source = data / name_
            if source.is_dir():
                shutil.move(str(source), str(folder / name_))
                moved.append((folder / name_, source))
        legacy_personal = personal.legacy_path()
        if legacy_personal.is_file():
            shutil.copy2(legacy_personal, folder / "personal.json")
            result.notes.append("personal.json скопирован в папку бюджета (оригинал оставлен для отката).")

        staged_core.unlink(missing_ok=True)
        core_db = CoreDB(staged_core)
        core_db.init()
        with core_db.write() as conn, db.read() as bconn:
            user_id = users.create(conn, name=name, email=email, tg_user_id=tg, is_admin=True)
            budget = budgets.create_row(conn, budgets.DEFAULT_NAME, user_id, user_id, "migration", public_id=public_id)
            moved_keys = telegram_settings.copy_from_budget(conn, bconn)
            links = shares.copy_routes(conn, bconn, budget.id)
            core.audit(conn, user_id, "migration", "admin.setup", f"user:{user_id}", {"from": "budget.sqlite"})
        result.notes.append(f"Админ и владелец бюджета: «{name}» (Telegram {'есть' if tg else 'нет'}, "
                            f"почта {'есть' if email else 'нет'}); настройки бота: {len(moved_keys)}; "
                            f"ссылок должникам: {links}.")
        result.after = verify(target)
        if not result.same:
            raise MigrationStop("Цифры после переноса не совпали — всё возвращено как было. " + _diff(result))
        _close_wal(target)
        staged_core.replace(core_file)
        for suffix in ("-wal", "-shm"):
            (data / f"core.sqlite.new{suffix}").unlink(missing_ok=True)
        stamp = timeutil.now().strftime("%Y-%m-%dT%H%M%S")
        legacy.rename(data / f"budget.sqlite.pre-accounts-{stamp}")
        for suffix in ("-wal", "-shm"):
            side = data / f"budget.sqlite{suffix}"
            if side.is_file() and side.stat().st_size == 0:
                side.unlink()
        result.public_id = public_id
        result.notes.append(f"Старая база оставлена рядом: budget.sqlite.pre-accounts-{stamp}.")
        return result
    except BaseException:
        for here, back in reversed(moved):
            if here.exists() and not back.exists():
                shutil.move(str(here), str(back))
        for suffix in ("", "-wal", "-shm"):
            (data / f"core.sqlite.new{suffix}").unlink(missing_ok=True)
        if core_file.is_file() and not legacy.is_file():
            pass                                    # сюда не попадаем: core ставится последним шагом
        shutil.rmtree(folder, ignore_errors=True)
        raise


def _measure_legacy(config: Config, legacy: Path, verify) -> dict:
    """Цифры «до». Схема старой базы текущая (кроме 009) — прямо по файлу, только чтение. Старее — по временной
    копии, доведённой до текущей схемы: иначе считать нечем (запросы сверки написаны под текущую схему)."""
    from budget.db import applied_versions, migration_files

    with closing(sqlite3.connect(legacy.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
        done = applied_versions(conn)
    if {v for v, _, _ in migration_files() if v != 9} <= done:
        return verify(legacy)
    tmp = config.data_dir / "_tmp" / f"accounts-verify-{timeutil.now():%Y%m%dT%H%M%S}.sqlite"
    tmp.parent.mkdir(parents=True, exist_ok=True)
    src, dst = sqlite3.connect(legacy.resolve().as_uri() + "?mode=ro", uri=True), sqlite3.connect(tmp)
    try:
        src.backup(dst)
    finally:
        src.close()
        dst.close()
    try:
        db = Database(tmp)
        with scope.use(scope.BudgetCtx(budget_id=0, public_id="", name="verify", role="system", db=db,
                                       folder=tmp.parent, channel="migration")):
            db.init()
        return verify(tmp)
    finally:
        for suffix in ("", "-wal", "-shm"):
            Path(f"{tmp}{suffix}").unlink(missing_ok=True)
        shutil.rmtree(tmp.parent / "backups", ignore_errors=True)


def _close_wal(path: Path) -> None:
    conn = sqlite3.connect(path)
    try:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        conn.close()


def _diff(result: Result) -> str:
    out = []
    for key in result.before:
        if result.before[key] != result.after.get(key):
            out.append(key)
    return "Отличаются: " + ", ".join(out)


# ------------------------------------------------------------------ откат (§6.4)
def rollback(config: Config) -> list[str]:
    """Вернуть установку к одному файлу: бюджет админа → data/budget.sqlite, фото назад, core.sqlite в сторону.

    Записи, сделанные после переноса, сохраняются: старый код читает новый файл (009 ему не мешает).
    """
    data = config.data_dir
    core_file = core.core_path(data)
    if not core_file.is_file():
        raise MigrationStop("core.sqlite нет — откатывать нечего.")
    if config.legacy_db_path.exists():
        raise MigrationStop(f"{config.legacy_db_path.name} уже есть — не перезаписываю.")
    core_db = CoreDB(core_file)
    with core_db.read() as conn:
        admin = users.first_admin(conn)
        budget = budgets.default_for(conn, admin) if admin else None
    if budget is None:
        raise MigrationStop("Не нашёл бюджет админа.")
    folder = data / "budgets" / budget.public_id
    _close_wal(folder / "budget.sqlite")
    notes = []
    src, dst = sqlite3.connect(folder / "budget.sqlite"), sqlite3.connect(config.legacy_db_path)
    try:
        src.backup(dst)
    finally:
        src.close()
        dst.close()
    notes.append(f"Бюджет {budget.public_id} → {config.legacy_db_path.name} (копией; папка бюджета не тронута).")
    for name_ in MOVED_DIRS:
        here = folder / name_
        if here.is_dir() and not (data / name_).exists():
            shutil.copytree(here, data / name_)
            notes.append(f"{name_}/ скопирована обратно.")
    stamp = timeutil.now().strftime("%Y-%m-%dT%H%M%S")
    for suffix in ("", "-wal", "-shm"):
        side = data / f"core.sqlite{suffix}"
        if side.is_file():
            side.rename(data / f"core.sqlite{suffix}.rolled-back-{stamp}")
    notes.append("core.sqlite отложен в сторону (старый код его не читает).")
    return notes
