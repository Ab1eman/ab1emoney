"""Резервная копия: zip = база (sqlite backup API) + фото + personal.json бюджета + manifest.json (contract.md §5.2).

personal.json — личные правила разбора выписок бюджета (свои карты, «Азия», источники дохода): без него после
восстановления следующая выписка размечается по-другому (T4-11). secrets.json (токен бота, пароль копии) в
обычный zip НЕ входит. Копии — личные данные, лежат только в DATA_DIR/backups.
"""
from __future__ import annotations

import json
import logging
import re
import shutil
import sqlite3
import tempfile
import zipfile
from datetime import datetime, timedelta
from pathlib import Path

from budget import __version__, scope, timeutil
from budget.services import common

log = logging.getLogger("budget.backup")
NAME_RE = re.compile(r"^budget-(\d{4}-\d{2}-\d{2})T(\d{2})(\d{2})(?:-(\d+))?\.zip$")


class RestoreError(Exception):
    pass


def _created_at(match: re.Match) -> str:
    return f"{match[1]}T{match[2]}:{match[3]}:00+06:00"


def list_backups(backups_dir: Path) -> list[dict]:
    """Новые сверху."""
    found = []
    if backups_dir.is_dir():
        for path in backups_dir.iterdir():
            m = NAME_RE.match(path.name)
            if m and path.is_file():
                found.append(((_created_at(m), int(m[4] or 1)),
                              {"name": path.name, "size": path.stat().st_size, "created_at": _created_at(m)}))
    return [item for _, item in sorted(found, key=lambda x: x[0], reverse=True)]


def latest_ts(backups_dir: Path) -> str | None:
    items = list_backups(backups_dir)
    return items[0]["created_at"] if items else None


def path_for(backups_dir: Path, name: str) -> Path:
    """Имя только по шаблону — никаких путей наружу."""
    if not NAME_RE.match(name) or not (backups_dir / name).is_file():
        raise common.not_found("backup", name)
    return backups_dir / name


def personal_file_of(data_dir: Path, personal: Path | None = None) -> Path:
    """Где лежит personal.json бюджета: явно заданный → файл текущего бюджета (контекст) → в папке бюджета."""
    if personal is not None:
        return personal
    ctx = scope.current()
    return ctx.personal_path if ctx is not None else data_dir / "personal.json"


def create(db, data_dir: Path, keep: int = 30, personal: Path | None = None) -> dict:
    """Копия на ходу: база не останавливается."""
    backups_dir = data_dir / "backups"
    backups_dir.mkdir(parents=True, exist_ok=True)
    with db.write_lock:
        stamp = timeutil.now().strftime("%Y-%m-%dT%H%M")
        name, n = f"budget-{stamp}.zip", 1
        while (backups_dir / name).exists():
            n += 1
            name = f"budget-{stamp}-{n}.zip"
        with tempfile.TemporaryDirectory(dir=backups_dir) as tmp:
            copy = Path(tmp) / "budget.sqlite"
            source, target = sqlite3.connect(db.path), sqlite3.connect(copy)
            try:
                source.backup(target)
                tables = [r[0] for r in target.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
                counts = {t: target.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]  # noqa: S608
                          for t in tables}
                version = target.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0]
            finally:
                source.close()
                target.close()
            personal_path = personal_file_of(data_dir, personal)
            has_personal = personal_path.is_file()
            manifest = {"app_version": __version__, "schema_version": version, "created_at": timeutil.now_ts(),
                        "tables": counts, "personal": has_personal}
            part = Path(tmp) / name
            with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED) as zf:
                zf.write(copy, "budget.sqlite")
                zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=1))
                if has_personal:
                    zf.write(personal_path, "personal.json")
                photos = data_dir / "photos"
                if photos.is_dir():
                    for photo in sorted(photos.iterdir()):
                        if photo.is_file():
                            zf.write(photo, f"photos/{photo.name}")
            part.replace(backups_dir / name)
        _rotate(backups_dir, keep)
    final = backups_dir / name
    return {"name": name, "size": final.stat().st_size, "created_at": _created_at(NAME_RE.match(name))}


def _rotate(backups_dir: Path, keep: int) -> None:
    for item in list_backups(backups_dir)[max(keep, 1):]:
        (backups_dir / item["name"]).unlink(missing_ok=True)


def auto_if_stale(db, data_dir: Path, keep: int = 30, hours: int = 24) -> dict | None:
    """При старте: копия, если последней больше суток. Пустую базу не копируем."""
    with db.read() as conn:
        if not conn.execute("SELECT 1 FROM operations LIMIT 1").fetchone() and \
                not conn.execute("SELECT 1 FROM debt_events LIMIT 1").fetchone():
            return None
    last = latest_ts(data_dir / "backups")
    if last and timeutil.now() - datetime.fromisoformat(last) < timedelta(hours=hours):
        return None
    return create(db, data_dir, keep)


def restore(zip_path: Path, data_dir: Path, personal: Path | None = None) -> dict:
    """Восстановить из копии. Вызывать только при остановленном сервере.

    Текущая база, фото и personal.json не удаляются, а переносятся в backups/before-restore-<время>/.
    personal.json из копии ложится туда, откуда бюджет его читает (`personal`, иначе файл бюджета из контекста,
    иначе папка бюджета); в старой копии без него текущий personal.json остаётся как есть.
    """
    if not zip_path.is_file():
        raise RestoreError(f"нет файла {zip_path}")
    data_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=data_dir) as tmp:
        stage = Path(tmp)
        (stage / "photos").mkdir()
        try:
            with zipfile.ZipFile(zip_path) as zf:
                manifest = json.loads(zf.read("manifest.json"))
                (stage / "budget.sqlite").write_bytes(zf.read("budget.sqlite"))
                if "personal.json" in zf.namelist():
                    stored = zf.read("personal.json")
                    json.loads(stored)                 # битый файл не должен затереть рабочий
                    (stage / "personal.json").write_bytes(stored)
                for member in zf.namelist():
                    # только плоские имена внутри photos/: путь из архива наружу не выйдет
                    m = re.fullmatch(r"photos/([\w.-]+)", member)
                    if m and not m[1].startswith("."):
                        (stage / "photos" / m[1]).write_bytes(zf.read(member))
        except (zipfile.BadZipFile, KeyError, ValueError) as exc:
            raise RestoreError(f"это не копия бюджета: {exc}") from exc
        check = sqlite3.connect(stage / "budget.sqlite")
        try:
            if check.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise RestoreError("база в копии повреждена")
        except sqlite3.DatabaseError as exc:
            raise RestoreError(f"база в копии не читается: {exc}") from exc
        finally:
            check.close()
        saved = data_dir / "backups" / f"before-restore-{timeutil.now():%Y-%m-%dT%H%M%S}"
        saved.mkdir(parents=True, exist_ok=True)
        for name in ("budget.sqlite", "budget.sqlite-wal", "budget.sqlite-shm", "photos"):
            current = data_dir / name
            if current.exists():
                shutil.move(str(current), str(saved / name))
        shutil.move(str(stage / "budget.sqlite"), str(data_dir / "budget.sqlite"))
        shutil.move(str(stage / "photos"), str(data_dir / "photos"))
        restored_personal = False
        if (stage / "personal.json").is_file():
            target = personal_file_of(data_dir, personal)
            if target.is_file():
                shutil.copy2(target, saved / "personal.json")
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(stage / "personal.json"), str(target))
            restored_personal = True
    return {"manifest": manifest, "previous": str(saved), "personal_restored": restored_personal}
