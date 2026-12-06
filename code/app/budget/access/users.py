"""Пользователи: личность → пользователь (docs/accounts.md §2.1), имя, отключение, привязка входа."""
from __future__ import annotations

import sqlite3
import unicodedata
from dataclasses import dataclass
from datetime import datetime

from budget import timeutil
from budget.access import core
from budget.errors import ApiError, ErrorCode

SEEN_EVERY_SECONDS = 600            # last_seen_at не чаще раза в 10 минут
NOT_INVITED = "Тебя ещё не пригласили. Попроси ссылку у того, кто дал тебе адрес."
MAX_NAME = 60


@dataclass(frozen=True)
class User:
    id: int
    name: str
    email: str | None
    tg_user_id: int | None
    is_admin: bool
    default_budget_id: int | None
    bot_budget_id: int | None
    disabled: bool
    last_seen_at: str | None = None

    @property
    def login(self) -> list[str]:
        return [k for k, v in (("email", self.email), ("tg", self.tg_user_id)) if v]


def _user(r) -> User | None:
    if r is None:
        return None
    return User(id=r["id"], name=r["name"], email=r["email"], tg_user_id=r["tg_user_id"], is_admin=bool(r["is_admin"]),
                default_budget_id=r["default_budget_id"], bot_budget_id=r["bot_budget_id"],
                disabled=r["disabled_at"] is not None, last_seen_at=r["last_seen_at"])


def not_invited() -> ApiError:
    return ApiError(ErrorCode.FORBIDDEN, NOT_INVITED, {"reason": "not_invited"})


def by_id(conn: sqlite3.Connection, user_id: int) -> User | None:
    return _user(conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone())


def by_email(conn: sqlite3.Connection, email: str | None) -> User | None:
    if not email or not isinstance(email, str):
        return None
    return _user(conn.execute("SELECT * FROM users WHERE email=?", (email.strip().lower(),)).fetchone())


def by_tg(conn: sqlite3.Connection, tg_user_id: int | None) -> User | None:
    if not isinstance(tg_user_id, int) or tg_user_id <= 0:
        return None
    return _user(conn.execute("SELECT * FROM users WHERE tg_user_id=?", (tg_user_id,)).fetchone())


def first_admin(conn: sqlite3.Connection) -> User | None:
    return _user(conn.execute("SELECT * FROM users WHERE is_admin=1 AND disabled_at IS NULL ORDER BY id LIMIT 1")
                 .fetchone())


def count(conn: sqlite3.Connection) -> int:
    return conn.execute("SELECT count(*) FROM users").fetchone()[0]


def all_users(conn: sqlite3.Connection) -> list[User]:
    return [_user(r) for r in conn.execute("SELECT * FROM users ORDER BY id")]


def active_tg_ids(conn: sqlite3.Connection) -> frozenset[int]:
    """Telegram id всех включённых пользователей — кого бот вообще знает."""
    return frozenset(r[0] for r in conn.execute(
        "SELECT tg_user_id FROM users WHERE tg_user_id IS NOT NULL AND disabled_at IS NULL"))


def resolve(conn: sqlite3.Connection, identity, service_token_ids: frozenset[str] = frozenset()) -> User:
    """Подтверждённая личность → пользователь. Нет такого или отключён → 403 not_invited (§2.1).

    local / lan_pin — единственный админ (доступ к самому компьютеру или PIN). Сервисный токен Access без почты —
    админ, только если его common_name в CF_SERVICE_TOKEN_IDS.
    """
    mode = identity.auth_mode
    user = None
    if mode in ("local", "lan_pin"):
        user = first_admin(conn)
    elif mode == "telegram":
        user = by_tg(conn, identity.tg_user_id)
    elif mode == "cf_access":
        if identity.email:
            user = by_email(conn, identity.email)
        elif identity.service_token and identity.service_token in service_token_ids:
            user = first_admin(conn)
    if user is None and count(conn) == 0:
        raise ApiError(ErrorCode.FORBIDDEN, "Сервер ещё не настроен: введи код первого запуска из журнала сервера.",
                       {"reason": "setup_required"})
    if user is None or user.disabled:
        raise not_invited()
    return user


def touch_seen(core_db, user: User) -> None:
    """«Был сегодня» для «Доступа». Не чаще раза в 10 минут: запись в core на каждый запрос не нужна."""
    now = timeutil.now()
    if user.last_seen_at:
        try:
            if (now - datetime.fromisoformat(user.last_seen_at)).total_seconds() < SEEN_EVERY_SECONDS:
                return
        except ValueError:
            pass
    try:
        with core_db.write() as conn:
            conn.execute("UPDATE users SET last_seen_at=? WHERE id=?", (timeutil.now_ts(), user.id))
    except sqlite3.Error:
        pass                         # «был» — не повод отказать в запросе


ZWJ = "‍"                       # нужен только внутри эмодзи-семей (👨‍👩‍👧); остальные Cc/Cf — вон (T3-6)
# пустые на вид «буквы» и «символы» (T3-R2, T3-R6): Hangul filler, choseong/jungseong filler, halfwidth filler,
# Braille blank, нотная «пустая головка» U+1D159. Нотные форматирующие U+1D173–U+1D17A — категория Cf, их и так нет.
BLANK = {"ㅤ", "ᅟ", "ᅠ", "ﾠ", "⠀", "\U0001d159"}
MAX_MARKS = 2                         # комбинирующих знаков подряд («залго»)


def _emoji_side(ch: str) -> bool:
    return unicodedata.category(ch) in ("So", "Sk") or "🏻" <= ch <= "🏿" or ch == "️"


def plain(text: str | None) -> str:
    """Имя для показа: без управляющих и невидимых символов форматирования (T3-6), ZWJ — только между эмодзи,
    пустые на вид «буквы» — в пробел, не больше 2 комбинирующих знаков подряд (T3-R2); пробелы схлопнуты."""
    text = text or ""
    out: list[str] = []
    marks = 0
    for i, ch in enumerate(text):
        cat = unicodedata.category(ch)
        if ch == ZWJ:
            keep = 0 < i < len(text) - 1 and _emoji_side(text[i - 1]) and _emoji_side(text[i + 1])
            out.append(ch if keep else " ")
            marks = 0
            continue
        if cat in ("Cc", "Cf") or ch in BLANK:
            out.append(" ")
            marks = 0
            continue
        if cat in ("Mn", "Me") and ch != "️":
            marks += 1
            if marks > MAX_MARKS:
                continue
        else:
            marks = 0
        out.append(ch)
    return " ".join("".join(out).split())


def visible(text: str) -> bool:
    """Есть хоть один видимый знак: буква, цифра, знак препинания или символ (не пробел и не «пустая буква»)."""
    return any(unicodedata.category(ch)[0] in "LNPS" and ch not in BLANK for ch in text)


def clean_name(name: str | None, default: str = "Без имени") -> str:
    name = plain(name)[:MAX_NAME].strip()
    return name if visible(name) else default


def check_name(name: str | None, what: str = "имя") -> str:
    """Имя пользователя или бюджета от человека: пустое или длинное — 422 (не обрезаем молча)."""
    cleaned = plain(name)
    if not visible(cleaned):
        raise ApiError(ErrorCode.VALIDATION_ERROR, "Проверь поля.", {"fields": {"name": f"пустое {what}"}})
    if len(cleaned) > MAX_NAME:
        raise ApiError(ErrorCode.VALIDATION_ERROR, "Проверь поля.", {"fields": {"name": f"не длиннее {MAX_NAME} знаков"}})
    return cleaned


def create(conn: sqlite3.Connection, *, name: str, email: str | None = None, tg_user_id: int | None = None,
           is_admin: bool = False) -> int:
    email = email.strip().lower() if email else None
    cur = conn.execute("INSERT INTO users (name, email, tg_user_id, is_admin, created_at) VALUES (?,?,?,?,?)",
                       (clean_name(name), email, tg_user_id, int(is_admin), timeutil.now_ts()))
    return cur.lastrowid


def rename(conn: sqlite3.Connection, user_id: int, name: str, channel: str, actor_id: int | None = None) -> None:
    """Единственное место, где меняется имя человека (B7): и «Настройки → Моё имя», и «Доступ → Люди» идут сюда.
    actor_id — кто переименовал (админ в «Доступе»); по умолчанию сам человек (T3-5)."""
    cleaned = check_name(name)
    conn.execute("UPDATE users SET name=? WHERE id=?", (cleaned, user_id))
    core.audit(conn, actor_id or user_id, channel, "user.rename", f"user:{user_id}")


def set_disabled(conn: sqlite3.Connection, actor: User, user_id: int, disabled: bool, channel: str) -> None:
    target = by_id(conn, user_id)
    if target is None:
        raise ApiError(ErrorCode.NOT_FOUND, "Нет такого пользователя.", {"entity": "user", "id": user_id})
    if target.id == actor.id and disabled:
        raise ApiError(ErrorCode.FORBIDDEN, "Себя отключить нельзя.", {"reason": "self"})
    if disabled and target.is_admin and conn.execute(
            "SELECT count(*) FROM users WHERE is_admin=1 AND disabled_at IS NULL AND id<>?", (user_id,)).fetchone()[0] == 0:
        raise ApiError(ErrorCode.FORBIDDEN, "Нельзя отключить последнего админа.", {"reason": "last_admin"})
    conn.execute("UPDATE users SET disabled_at=? WHERE id=?", (timeutil.now_ts() if disabled else None, user_id))
    core.audit(conn, actor.id, channel, "user.disable" if disabled else "user.enable", f"user:{user_id}")


def mask_email(email: str | None) -> str | None:
    """ab***@g***.com — узнать свою почту можно, переписать чужую из журнала/уведомления нельзя."""
    if not email or "@" not in email:
        return None
    name, _, domain = email.partition("@")
    host, dot, zone = domain.rpartition(".")
    host = host or zone
    return f"{name[:2]}***@{host[:1]}***{dot}{zone if dot else ''}"


def mask_tg(tg_user_id: int | None) -> str | None:
    return f"id …{str(tg_user_id)[-4:]}" if tg_user_id else None


def mask(kind: str, value) -> str | None:
    return mask_email(value) if kind == "email" else mask_tg(value)


def link(conn: sqlite3.Connection, user_id: int, *, email: str | None = None, tg_user_id: int | None = None) -> dict:
    """Привязать НЕДОСТАЮЩИЙ способ входа. → {вид: прежнее значение (None)} для изменённых видов.

    Занятый другим пользователем — отказ. Уже есть другой вход того же вида — отказ 409 login_taken_self: ссылка
    «вход с другого устройства» только добавляет (T3-8); заменить вход нельзя никому — прежний отвязывает админ
    (unlink), потом недостающий добавляется ссылкой (FA2, решение владельца 2026-12-06).
    """
    target = by_id(conn, user_id)
    if target is None:
        raise not_invited()
    changed: dict = {}
    if email:
        email = email.strip().lower()
        other = by_email(conn, email)
        if other and other.id != user_id:
            raise ApiError(ErrorCode.IN_USE, "Эта почта уже привязана к другому человеку.", {"reason": "email_taken"})
        if target.email and target.email != email:
            raise login_taken_self("email")
        if target.email != email:
            changed["email"] = target.email
            conn.execute("UPDATE users SET email=? WHERE id=?", (email, user_id))
    if tg_user_id:
        other = by_tg(conn, tg_user_id)
        if other and other.id != user_id:
            raise ApiError(ErrorCode.IN_USE, "Этот Telegram уже привязан к другому человеку.", {"reason": "tg_taken"})
        if target.tg_user_id and target.tg_user_id != tg_user_id:
            raise login_taken_self("tg")
        if target.tg_user_id != tg_user_id:
            changed["tg"] = target.tg_user_id
            conn.execute("UPDATE users SET tg_user_id=? WHERE id=?", (tg_user_id, user_id))
    return changed


def login_taken_self(kind: str) -> ApiError:
    what = "привязана другая почта" if kind == "email" else "привязан другой Telegram"
    return ApiError(ErrorCode.IN_USE, f"К этому аккаунту уже {what}. Ссылка не заменяет вход: "
                    "заменить его может только администратор — напиши ему.",
                    {"reason": "login_taken_self", "login": kind})


def unlink(conn: sqlite3.Connection, admin: User, user_id: int, kind: str, channel: str) -> User:
    """Админ отвязывает вход (почту или Telegram) ДРУГОГО пользователя (FA2): так меняют потерянный или чужой вход —
    дальше человек привязывает недостающий обычной ссылкой «Вход с другого устройства». Нельзя: себе (свой вход
    админ меняет на сервере, 403 self), последний вход (409 last_login — для этого есть «Отключить вход»), вход,
    которого нет (409 not_linked). Живые ссылки человека гасятся. Журнал — user.link с action="unlinked" (действие
    user.unlink в CHECK-списке core_audit нет, а пересборка таблицы ядра ради него не стоит миграции), значение
    маской; плашка оставшемуся входу и сообщение ботом Telegram аккаунта (user_settings.note_login_removed). → пользователь до
    изменения."""
    from budget.access import invites, user_settings

    if not admin.is_admin:
        raise ApiError(ErrorCode.FORBIDDEN, "Это может только админ.", {"reason": "admin_only"})
    if kind not in ("email", "tg"):
        raise ApiError(ErrorCode.VALIDATION_ERROR, "Проверь поля.", {"fields": {"login": "email или tg"}})
    target = by_id(conn, user_id)
    if target is None:
        raise ApiError(ErrorCode.NOT_FOUND, "Нет такого пользователя.", {"entity": "user", "id": user_id})
    if target.id == admin.id:
        raise ApiError(ErrorCode.FORBIDDEN, "Свой вход администратор меняет на сервере, не здесь.", {"reason": "self"})
    old = target.email if kind == "email" else target.tg_user_id
    what = "почты" if kind == "email" else "Telegram"
    if not old:
        raise ApiError(ErrorCode.IN_USE, f"У человека и так нет {what}.", {"reason": "not_linked", "login": kind})
    if len(target.login) < 2:
        raise ApiError(ErrorCode.IN_USE, "Это последний вход человека — без него он не войдёт. Чтобы закрыть доступ, "
                       "отключи вход целиком.", {"reason": "last_login", "login": kind})
    column = "email" if kind == "email" else "tg_user_id"
    conn.execute(f"UPDATE users SET {column}=NULL WHERE id=?", (user_id,))
    gone = invites.revoke_links(conn, user_id)
    core.audit(conn, admin.id, channel, "user.link", f"user:{user_id}",
               {"login": kind, "action": "unlinked", "old": mask(kind, old), "revoked_links": gone})
    user_settings.note_login_removed(conn, target, kind, old)
    return target


def linked_at(conn: sqlite3.Connection) -> dict[int, dict[str, str | None]]:
    """T3-R12: когда привязан каждый ТЕКУЩИЙ вход людей — для админа в «Доступе» (только показ, прав не даёт).
    По журналу ядра user.link: последняя привязка вида (added / replaced; у записей до v62 действия нет — тоже
    привязка), отвязка (unlinked) её сбрасывает. Вход без записи — None («давно»: с создания или до журнала).
    → {user_id: {"email": TS|None, "tg": TS|None}} — только для входов, которые у человека есть сейчас."""
    import json

    seen: dict[tuple[int, str], str | None] = {}
    for r in conn.execute("SELECT ts, target, details FROM core_audit WHERE action='user.link' "
                          "AND target LIKE 'user:%' ORDER BY id"):
        try:
            details = json.loads(r["details"]) if r["details"] else {}
            uid = int(r["target"].split(":", 1)[1])
        except (ValueError, TypeError):
            continue
        kind, action = details.get("login"), details.get("action")
        if kind not in ("email", "tg") or action in ("replace_request",):
            continue
        seen[(uid, kind)] = None if action == "unlinked" else r["ts"]
    return {u.id: {k: seen.get((u.id, k)) for k in u.login} for u in all_users(conn)}
