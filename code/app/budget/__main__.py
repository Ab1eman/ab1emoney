"""Командная строка: python -m budget <команда>.

serve             — API + интерфейс (+ бот, если TG_BOT_ENABLED=1), порт 8077 (§2)
upgrade           — обновить уже работающую базу: копия, новая схема, разовые правки
migrate           — разовый перенос прежних данных (§7); есть только там, где лежит скрипт переноса
import-statement  — разбор выписки без интерфейса (B2, §8.6)
bot               — только бот, для отладки (B4)
backup | restore  — резервная копия (§5.2)
export-xlsx       — выгрузка в Excel (B5, §9)
"""
from __future__ import annotations

import argparse
import json
import logging
import socket
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

from budget import money, timeutil
from budget.config import Config, ConfigError, keep_temp_inside, load_config
from budget.db import Database


def _utf8() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")


def _port_busy(host: str, port: int) -> bool:
    probe = "127.0.0.1" if host in ("0.0.0.0", "::") else host
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex((probe, port)) == 0


def cmd_serve(config: Config, args) -> int:
    import uvicorn

    from budget.api.app import create_app

    if args.port:
        config.port = args.port
    app = create_app(config)
    with app.state.db.read() as conn:
        fresh = not conn.execute("SELECT 1 FROM operations LIMIT 1").fetchone()
    if fresh:
        print("Записей ещё нет: открой приложение, задай счета и остатки (бот — «Настройки → Телеграм»).",
              file=sys.stderr)
    shown = "127.0.0.1" if config.host == "0.0.0.0" else config.host
    print(f"Ab1emoney: http://{shown}:{config.port}{config.base_path}/  (вход: {config.auth_mode}, "
          f"данные: {config.data_dir})")
    _file_log(config.data_dir / "logs" / "server.log")
    # журнал всех запросов выключен: в адресах бывают имена и текст поиска.
    # Отклонённые (4xx) пишутся отдельно — без параметров и значений (api/app.py).
    uvicorn.run(app, host=config.host, port=config.port, log_level=config.log_level, access_log=False)
    return 0


def _file_log(path: Path) -> None:
    """Журнал приложения в файл (по кругу, 3 × 1 МБ): переживает перезапуск и окно консоли."""
    path.parent.mkdir(parents=True, exist_ok=True)
    ignore = path.parent / ".gitignore"
    if not ignore.is_file():
        ignore.write_text("*\n", encoding="utf-8")
    handler = RotatingFileHandler(path, maxBytes=1_000_000, backupCount=2, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logging.getLogger("budget").addHandler(handler)


def cmd_upgrade(config: Config, args) -> int:
    """Работающая база → новая схема и общие правила. Сначала резервная копия."""
    from budget.services import accounts, backup, categories, places

    try:                                    # разовые правки прежней установки: в репозиторий не входят
        from budget.migrate import wave4
    except ImportError:
        wave4 = None

    if _port_busy(config.host, config.port):
        print(f"Порт {config.port} занят — похоже, сервер работает. Останови его и повтори.", file=sys.stderr)
        return 1
    if not config.db_path.is_file():
        print(f"Базы нет: {config.db_path}. Новую создаст сам сервер: python -m budget serve", file=sys.stderr)
        return 1
    db = Database(config.db_path)
    made = backup.create(db, config.data_dir, args.keep)
    print(f"• Копия до обновления: {config.backups_dir / made['name']} ({made['size']} байт)")
    applied = db.init()
    print(f"• Схема: {'применены миграции ' + ', '.join(map(str, applied)) if applied else 'уже новая'}.")
    with db.write() as conn:
        notes = (wave4.upgrade_data(conn) if wave4 else []) + places.seed(conn)
        if filled := accounts.seed_text_aliases(conn):
            notes.append(f"Слова счетов для строки ввода заполнены: {filled}.")
        if icons := categories.seed_icons(conn):
            notes.append(f"Значки категорий заданы: {icons}.")
    for note in notes:
        print("•", note)
    return 0


def cmd_migrate(config: Config, args) -> int:
    try:
        from budget.migrate import initial
    except ImportError:
        print("Скрипт переноса прежних данных в репозиторий не входит. Новая установка начинается сразу: "
              "python -m budget serve.", file=sys.stderr)
        return 2

    db = Database(config.db_path)
    db.init()
    overrides = {"sheet_snapshot": args.sheet_snapshot, "owner_answers": not args.no_owner_answers,
                 "sync_sheet": args.sync_sheet}
    if args.no_labels:
        overrides["labels"] = None
    try:
        result = initial.run(db, initial.sources_for(config, **overrides), dry_run=args.dry_run)
    except initial.MigrationError as exc:
        print(exc, file=sys.stderr)
        return 1
    report = result.report()
    out = sys.stderr if args.report_json else sys.stdout
    for note in result.notes:
        print("•", note, file=out)
    if not args.dry_run:
        _load_rate(db, config, out)
    differences = initial.compare_with_expected(result.check)
    if differences:
        print("Цифры отличаются от эталона на 01.12.2026 (это нормально, если лист долгов с тех пор менялся "
              "или перенос запущен без ответов владельца):", file=out)
        for line in differences:
            print("  ", line, file=out)
    if args.report_json:
        print(json.dumps(report, ensure_ascii=False, indent=1))
    else:
        print(f"Операций: создано {report['operations_created']}, уже были {report['operations_skipped']}")
        print(f"Записей долгов: создано {report['debt_events_created']}, уже были {report['debt_events_skipped']}")
        print(f"Людей создано: {report['people_created']}, алиасов: {report['aliases_created']}")
        for key, value in report["check"].items():
            print(f"  {key}: {money.format_som(value)}")
    return 0


def _load_rate(db: Database, config: Config, out) -> None:
    """Сразу взять курс НБКР, чтобы первый же экран считался по нему. Нет сети — сервер возьмёт позже."""
    from budget.errors import ApiError
    from budget.services import rates

    try:
        current = rates.refresh(db, config.nbkr_url)["effective"]
    except ApiError as exc:
        print("•", exc.message, file=out)
        return
    kind = {"nbkr": "НБКР", "manual": "ручной", "fallback": "запасной — НБКР не ответил"}[current["source"]]
    print(f"• Курс $: {money.format_rate(current['rate_e4'])} ({kind}).", file=out)


def cmd_backup(config: Config, args) -> int:
    from budget.services import backup, settings

    db = Database(config.db_path)
    db.init()
    with db.read() as conn:
        keep = settings.get(conn, "backup_keep")
    made = backup.create(db, config.data_dir, keep)
    print(f"Копия: {config.backups_dir / made['name']} ({made['size']} байт)")
    return 0


def cmd_restore(config: Config, args) -> int:
    from budget.services import backup

    if _port_busy(config.host, config.port):
        print(f"Порт {config.port} занят — похоже, сервер работает. Останови его и повтори.", file=sys.stderr)
        return 1
    archive = Path(args.zip)
    if not archive.is_file():
        archive = config.backups_dir / args.zip
    try:
        done = backup.restore(archive, config.data_dir)
    except backup.RestoreError as exc:
        print(exc, file=sys.stderr)
        return 1
    print(f"Восстановил копию от {done['manifest'].get('created_at')}. Прежние данные — в {done['previous']}")
    return 0


def cmd_export(config: Config, args) -> int:
    from budget.export.xlsx import build_workbook

    db = Database(config.db_path)
    db.init()
    for value in (args.month_from, args.month_to):
        if value:
            try:
                timeutil.parse_month(value)
            except ValueError:
                print(f"Месяц нужен в виде 2026-12, а не «{value}».", file=sys.stderr)
                return 1
    if args.month_from and args.month_to and args.month_from > args.month_to:
        print("Начало периода позже конца.", file=sys.stderr)
        return 1
    suffix = "-no-details" if args.no_details else ""
    target = Path(args.out) if args.out else config.exports_dir / f"budget-{timeutil.today()}{suffix}.xlsx"
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        with db.read() as conn:
            path = build_workbook(conn, args.month_from, args.month_to, target, today=timeutil.today(),
                                  bank_details=not args.no_details)
    except NotImplementedError:
        print("Выгрузка в Excel ещё не готова.", file=sys.stderr)
        return 2
    print(path)
    return 0


def cmd_bot(config: Config, args) -> int:
    from budget.bot import main as bot

    try:
        return bot.run()
    except NotImplementedError:
        print("Бот ещё не готов.", file=sys.stderr)
        return 2


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="python -m budget", description="Ab1emoney — личный бюджет")
    sub = ap.add_subparsers(dest="command", required=True)
    p = sub.add_parser("upgrade", help="обновить рабочую базу (сервер остановлен); копия делается сама")
    p.add_argument("--keep", type=int, default=100, help="сколько обычных копий оставить")
    p.set_defaults(func=cmd_upgrade)
    p = sub.add_parser("serve", help="запустить приложение")
    p.add_argument("--port", type=int)
    p.set_defaults(func=cmd_serve)
    p = sub.add_parser("migrate", help="разовый перенос прежних данных")
    p.add_argument("--dry-run", action="store_true", help="посчитать и ничего не записывать")
    p.add_argument("--report-json", action="store_true", help="в stdout — только отчёт JSON")
    p.add_argument("--sync-sheet", action="store_true",
                   help="лист долгов изменился: убрать пропавшие записи и добавить новые")
    p.add_argument("--sheet-snapshot", action="store_true", help="журнал долгов из снимка 01.12, а не из книги")
    p.add_argument("--no-labels", action="store_true", help="не брать разметку части A")
    p.add_argument("--no-owner-answers", action="store_true", help="без ответов владельца (часть 2)")
    p.set_defaults(func=cmd_migrate)
    sub.add_parser("import-statement", help="разобрать выписку", add_help=False)
    sub.add_parser("bot", help="только бот (отладка)").set_defaults(func=cmd_bot)
    sub.add_parser("backup", help="сделать резервную копию").set_defaults(func=cmd_backup)
    p = sub.add_parser("restore", help="восстановить из копии (сервер должен быть остановлен)")
    p.add_argument("zip", help="путь к копии или её имя из папки копий")
    p.set_defaults(func=cmd_restore)
    p = sub.add_parser("export-xlsx", help="выгрузить в Excel")
    p.add_argument("--from", dest="month_from")
    p.add_argument("--to", dest="month_to")
    p.add_argument("--out")
    p.add_argument("--no-details", action="store_true", help="без строк из банка и длинных номеров")
    p.set_defaults(func=cmd_export)
    return ap


def main(argv: list[str] | None = None) -> int:
    _utf8()
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["import-statement"]:
        from budget.importer.cli import main as import_main

        return import_main(argv[1:])
    args = build_parser().parse_args(argv)
    try:
        config = load_config()
    except ValueError as exc:
        print(f"Настройки: {exc}", file=sys.stderr)
        return 1
    logging.basicConfig(level=getattr(logging, config.log_level.upper(), logging.INFO),
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    keep_temp_inside(config.data_dir / "_tmp")
    try:
        return args.func(config, args)
    except ConfigError as exc:
        print(f"Настройки: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
