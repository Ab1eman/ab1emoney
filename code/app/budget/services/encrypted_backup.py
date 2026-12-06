"""Зашифрованная копия бюджета для Telegram (волна 6, п. 7; contract.md §4.26).

Пароль задаёт владелец бюджета в настройках; хранится как секрет бюджета — в `<папка бюджета>/secrets.json`
(права 0600, не в базе, не в обычных копиях, не в ответах API). Без пароля функция выключена.

Формат файла `.ab1e` (v1): `AB1EBAK1` | соль 16 байт | nonce 12 байт | AES-256-GCM(zip обычной копии), ключ — scrypt
(n=2^15, r=8, p=1) из пароля; заголовок и соль — associated data (подмену заметит проверка). Расшифровать:
`python -m budget decrypt-backup <файл>` → обычный zip копии (`restore` принимает его как есть).
"""
from __future__ import annotations

import os
from pathlib import Path

from budget import timeutil
from budget.errors import ApiError, ErrorCode
from budget.services import backup, common, secret_store

MAGIC = b"AB1EBAK1"
PASSWORD_KEY = "backup_password"
CHANGED_KEY = "backup_password_changed_at"
MIN_LENGTH = 8
SALT, NONCE = 16, 12


class WrongPassword(Exception):
    """Пароль не подошёл или файл повреждён (AES-GCM не различает)."""


def _key(password: str, salt: bytes) -> bytes:
    from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

    return Scrypt(salt=salt, length=32, n=2 ** 15, r=8, p=1).derive(password.encode("utf-8"))


def encrypt(data: bytes, password: str) -> bytes:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    salt, nonce = os.urandom(SALT), os.urandom(NONCE)
    return MAGIC + salt + nonce + AESGCM(_key(password, salt)).encrypt(nonce, data, MAGIC + salt)


def decrypt(blob: bytes, password: str) -> bytes:
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    if not blob.startswith(MAGIC) or len(blob) < len(MAGIC) + SALT + NONCE + 16:
        raise WrongPassword("это не зашифрованная копия Ab1emoney")
    salt = blob[len(MAGIC):len(MAGIC) + SALT]
    nonce = blob[len(MAGIC) + SALT:len(MAGIC) + SALT + NONCE]
    try:
        return AESGCM(_key(password, salt)).decrypt(nonce, blob[len(MAGIC) + SALT + NONCE:], MAGIC + salt)
    except InvalidTag:
        raise WrongPassword("пароль не подошёл или файл повреждён") from None


# ------------------------------------------------------------------ пароль (секрет бюджета)
def password_state(folder: Path) -> dict:
    stored = secret_store.read(folder)
    return {"set": bool(stored.get(PASSWORD_KEY)), "changed_at": stored.get(CHANGED_KEY) or None}


def set_password(folder: Path, password: str | None) -> dict:
    """None или "" — удалить (функция выключается)."""
    if password:
        if len(password) < MIN_LENGTH or len(password) > 200:
            raise common.invalid({"password": f"от {MIN_LENGTH} до 200 символов"})
    secret_store.write(folder, {PASSWORD_KEY: password or "", CHANGED_KEY: timeutil.now_ts() if password else ""})
    return password_state(folder)


def make(ctx) -> Path | None:
    """Зашифрованная копия бюджета ctx → путь к `.ab1e` в папке бюджета (exports/) или None, если пароля нет.
    Только владелец (п. 28а: просмотр без выгрузок). Файл удалить после отправки — забота вызывающего."""
    if ctx.role not in ("owner", "system"):
        raise ApiError(ErrorCode.FORBIDDEN, "Копия — только владельцу бюджета.", {"reason": "owner_only"})
    password = secret_store.read(ctx.folder).get(PASSWORD_KEY)
    if not password:
        return None
    from budget.services import settings

    with ctx.db.read() as conn:
        keep = settings.get(conn, "backup_keep")
    made = backup.create(ctx.db, ctx.folder, keep, ctx.personal_path)   # обычная копия — заодно и в «Резервных копиях»
    plain = ctx.folder / "backups" / made["name"]
    target = ctx.folder / "exports" / (made["name"].removesuffix(".zip") + ".ab1e")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(encrypt(plain.read_bytes(), password))
    return target
