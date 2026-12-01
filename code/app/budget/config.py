"""Настройки из окружения и code/app/.env (contract.md §2–3).

Переменные окружения главнее .env. Секреты (PIN, ключ, токен бота) никогда не печатаются:
у Config свой repr без них.
"""
from __future__ import annotations

import ipaddress
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

APP_DIR = Path(__file__).resolve().parents[1]          # code/app
PROJECT_ROOT = APP_DIR.parents[1]                      # <проект budget>
WEB_DIR = APP_DIR / "web"
# рабочая копия книги лежит в соседнем проекте personal-misc (только чтение, перенос §7)
DEFAULT_BOOK = PROJECT_ROOT.parent / "personal-misc" / "data" / "Эксельки для души" / "Долговая яма (рабочая копия).xlsx"
DEFAULT_NBKR_URL = "https://www.nbkr.kg/XML/daily.xml"

AUTH_MODES = ("local", "lan_pin", "cf_access")
SECRET_FIELDS = ("lan_pin", "secret_key", "tg_bot_token")


class ConfigError(Exception):
    """Настройки небезопасны или неполны — сервер не стартует."""


def read_env_file(path: Path) -> dict[str, str]:
    """Простой разбор .env: KEY=VALUE, комментарии с # (после значения — только с пробелом перед #)."""
    out: dict[str, str] = {}
    if not path.is_file():
        return out
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip()
        if value[:1] in ("'", '"') and value.find(value[0], 1) > 0:
            value = value[1:value.find(value[0], 1)]
        else:
            if value.startswith("#"):
                value = ""
            elif " #" in value:
                value = value.split(" #", 1)[0].strip()
        out[key.strip()] = value
    return out


def _bool(v: str) -> bool:
    return v.strip().lower() in ("1", "true", "yes", "on")


@dataclass(repr=False)
class Config:
    host: str = "127.0.0.1"
    port: int = 8077
    base_path: str = ""
    data_dir: Path = field(default_factory=lambda: PROJECT_ROOT / "data")
    log_level: str = "info"
    auth_mode: str = "local"
    lan_pin: str = ""
    secret_key: str = ""
    cf_team_domain: str = ""
    cf_aud: str = ""                     # один AUD или несколько через запятую (переключение Access-приложения)
    cf_service_token_ids: frozenset[str] = frozenset()   # сервисные токены Access, которые считаются админом
    admin_email: str = ""                # BUDGET_ADMIN_EMAIL / BUDGET_ADMIN_TG_ID — первый админ без кода (§7)
    admin_tg_id: int | None = None
    tg_bot_token: str = ""
    tg_bot_enabled: bool = False
    tg_bot_forced_off: bool = False      # TG_BOT_ENABLED=0 в окружении: бот не запустится, что бы ни стояло в приложении
    tg_webapp_url: str | None = None     # None — WEBAPP_URL из окружения / .env
    tg_allowed_user_ids: frozenset[int] = frozenset()
    tg_initdata_max_age: int = 86400
    tg_miniapp_prefix: str = "/tg"
    book_path: Path = field(default_factory=lambda: DEFAULT_BOOK)
    nbkr_url: str = DEFAULT_NBKR_URL
    nbkr_auto: bool = True               # авто-обновление курса раз в день (в тестах выключено)
    autobackup: bool = True              # копия при старте, если последней > 24 ч
    web_dir: Path = field(default_factory=lambda: WEB_DIR)
    extra_hosts: tuple[str, ...] = ()    # дополнительные допустимые Host в режиме local (тесты)

    def __repr__(self) -> str:
        shown = {k: ("***" if k in SECRET_FIELDS and v else v) for k, v in self.__dict__.items()}
        return f"Config({shown})"

    @property
    def cf_auds(self) -> tuple[str, ...]:
        return tuple(a.strip() for a in self.cf_aud.split(",") if a.strip())

    @property
    def legacy_db_path(self) -> Path:
        """База до аккаунтов (один файл на сервер). Новый код её не открывает — только `accounts migrate`."""
        return self.data_dir / "budget.sqlite"

    @property
    def core_path(self) -> Path:
        return self.data_dir / "core.sqlite"

    @property
    def backups_dir(self) -> Path:
        """Копии уровня сервера (core.sqlite). Копии бюджета — в его папке (BudgetCtx.folder / backups)."""
        return self.data_dir / "backups"

    def check_safety(self) -> None:
        """Правила §3: иначе процесс не стартует."""
        if self.auth_mode not in AUTH_MODES:
            raise ConfigError(f"BUDGET_AUTH_MODE: {self.auth_mode!r} — нужно local, lan_pin или cf_access")
        if self.auth_mode == "local" and not is_loopback(self.host):
            raise ConfigError("Режим local — без входа и только на 127.0.0.1. Для доступа с телефона включи lan_pin.")
        if self.auth_mode == "lan_pin":
            if not (self.lan_pin.isascii() and self.lan_pin.isdigit() and 6 <= len(self.lan_pin) <= 12):
                raise ConfigError("lan_pin: BUDGET_LAN_PIN — от 6 до 12 цифр")
            if len(self.secret_key) < 32:
                raise ConfigError("lan_pin: BUDGET_SECRET_KEY — случайная строка не короче 32 символов")
        if self.auth_mode == "cf_access" and not (self.cf_team_domain and self.cf_auds):
            raise ConfigError("cf_access: нужны CF_ACCESS_TEAM_DOMAIN и CF_ACCESS_AUD")


def keep_temp_inside(folder: Path) -> Path:
    """Временные файлы процесса — в эту папку внутри проекта, а не в %TEMP%.

    В них бывают личные данные (загружаемая выписка, копии базы). Папка сама себя исключает из git.
    """
    folder.mkdir(parents=True, exist_ok=True)
    ignore = folder / ".gitignore"
    if not ignore.is_file():
        ignore.write_text("*\n", encoding="utf-8")
    for name in ("TMP", "TEMP", "TMPDIR"):
        os.environ[name] = str(folder)
    tempfile.tempdir = str(folder)
    return folder


def is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host.strip("[]")).is_loopback
    except ValueError:
        return False


def _base_path(v: str) -> str:
    v = v.strip().strip("/")
    return f"/{v}" if v else ""


def load_config(env: dict[str, str] | None = None, env_file: Path | None = None) -> Config:
    """Собрать настройки: .env, поверх — переменные окружения. Пустое значение = по умолчанию."""
    merged = read_env_file(env_file if env_file is not None else APP_DIR / ".env")
    merged.update(os.environ if env is None else env)

    def get(name: str, default: str = "") -> str:
        v = merged.get(name, "").strip()
        return v or default

    ids = frozenset(int(x) for x in get("TG_ALLOWED_USER_IDS").replace(";", ",").split(",") if x.strip().isdigit())
    prefix = _base_path(get("TG_MINIAPP_PREFIX", "/tg")) or "/tg"
    return Config(
        host=get("BUDGET_HOST", "127.0.0.1"),
        port=int(get("BUDGET_PORT", "8077")),
        base_path=_base_path(get("BUDGET_BASE_PATH")),
        data_dir=Path(get("BUDGET_DATA_DIR", str(PROJECT_ROOT / "data"))).resolve(),
        log_level=get("BUDGET_LOG_LEVEL", "info").lower(),
        auth_mode=get("BUDGET_AUTH_MODE", "local").lower(),
        lan_pin=get("BUDGET_LAN_PIN"),
        secret_key=get("BUDGET_SECRET_KEY"),
        cf_team_domain=get("CF_ACCESS_TEAM_DOMAIN").removeprefix("https://").strip("/"),
        cf_aud=get("CF_ACCESS_AUD"),
        cf_service_token_ids=frozenset(x.strip() for x in get("CF_SERVICE_TOKEN_IDS").split(",") if x.strip()),
        admin_email=get("BUDGET_ADMIN_EMAIL").lower(),
        admin_tg_id=int(get("BUDGET_ADMIN_TG_ID")) if get("BUDGET_ADMIN_TG_ID").isdigit() else None,
        tg_bot_token=get("TG_BOT_TOKEN"),
        tg_bot_enabled=_bool(get("TG_BOT_ENABLED", "0")),
        tg_bot_forced_off=bool(get("TG_BOT_ENABLED")) and not _bool(get("TG_BOT_ENABLED")),
        tg_webapp_url=get("WEBAPP_URL") or None,
        tg_allowed_user_ids=ids,
        tg_initdata_max_age=int(get("TG_INITDATA_MAX_AGE", "86400")),
        tg_miniapp_prefix=prefix,
        book_path=Path(get("BUDGET_BOOK_PATH", str(DEFAULT_BOOK))),
        nbkr_url=get("NBKR_URL", DEFAULT_NBKR_URL),
    )
