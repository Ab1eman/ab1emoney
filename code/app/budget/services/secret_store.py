"""Секреты, введённые в приложении (сейчас — токен бота), в отдельном файле DATA_DIR/secrets.json.

Файл только для владельца процесса (0600), в резервные копии и выгрузки не входит, в базу и в ответы API
его содержимое не попадает. Пустая строка значит «удалено в приложении» (значение из .env не возвращается).
"""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path

FILE = "secrets.json"
_lock = threading.Lock()


def path(data_dir: Path) -> Path:
    return data_dir / FILE


def read(data_dir: Path) -> dict[str, str]:
    file = path(data_dir)
    if not file.is_file():
        return {}
    return json.loads(file.read_text(encoding="utf-8"))


def write(data_dir: Path, values: dict[str, str]) -> None:
    """Дописать значения. Файл заменяется целиком и сразу создаётся с правами 0600."""
    with _lock:
        merged = {**read(data_dir), **values}
        data_dir.mkdir(parents=True, exist_ok=True)
        draft = data_dir / f"{FILE}.new"
        draft.unlink(missing_ok=True)
        handle = os.open(draft, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(handle, "w", encoding="utf-8") as out:
            json.dump(merged, out)
        os.replace(draft, path(data_dir))
        os.chmod(path(data_dir), 0o600)
