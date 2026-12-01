"""Файлы бюджетов: DATA_DIR/budgets/<public_id>/budget.sqlite (docs/accounts.md §1.3).

Один объект Database (и один замок записи) на файл; отдельный объект только для чтения (mode=ro) — для viewer
и просмотра админом. public_id приходит только из core.sqlite, но путь всё равно проверяется по образцу:
ничего вне папки budgets/ открыть нельзя.
"""
from __future__ import annotations

import re
import threading
from dataclasses import dataclass
from pathlib import Path

from budget.db import Database

PUBLIC_ID_RE = re.compile(r"b[a-z2-7]{12}")
BUDGET_FILE = "budget.sqlite"


@dataclass(frozen=True)
class Place:
    folder: Path
    db_path: Path
    personal_file: Path | None = None       # None → folder/personal.json


class Registry:
    def __init__(self, data_dir: Path) -> None:
        self.root = data_dir / "budgets"
        self._open: dict[tuple[str, bool], Database] = {}
        self._pinned: dict[str, Place] = {}
        self._lock = threading.Lock()

    def pin(self, public_id: str, db: Database, folder: Path, personal_file: Path | None = None) -> None:
        """Бюджет в готовом файле вне budgets/ (create_app(db=…): тесты и прежние вызовы с одной базой)."""
        self._pinned[public_id] = Place(folder, db.path, personal_file)
        self._open[(public_id, False)] = db

    def place(self, public_id: str) -> Place:
        if not PUBLIC_ID_RE.fullmatch(public_id or ""):
            raise ValueError("неверный public_id")
        if public_id in self._pinned:
            return self._pinned[public_id]
        folder = self.root / public_id
        return Place(folder, folder / BUDGET_FILE)

    def folder(self, public_id: str) -> Path:
        return self.place(public_id).folder

    def exists(self, public_id: str) -> bool:
        return self.place(public_id).db_path.is_file()

    def open(self, public_id: str, *, readonly: bool, create: bool = False) -> Database:
        """Файла нет → FileNotFoundError (пустую базу молча не создаём; create=True — только новый бюджет)."""
        key = (public_id, readonly)
        with self._lock:
            db = self._open.get(key)
            if db is None:
                place = self.place(public_id)
                if not place.db_path.is_file() and (readonly or not create):
                    raise FileNotFoundError(public_id)
                db = self._open[key] = Database(place.db_path, readonly=readonly)
            return db

    def forget(self, public_id: str) -> None:
        with self._lock:
            self._open.pop((public_id, False), None)
            self._open.pop((public_id, True), None)
