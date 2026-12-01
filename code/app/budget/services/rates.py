"""Курс $: авто (НБКР daily.xml) и ручной; ручной перекрывает (contract.md §6.8)."""
from __future__ import annotations

import logging
import sqlite3
import xml.etree.ElementTree as ET
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from budget import timeutil
from budget.errors import ApiError, ErrorCode
from budget.services import common, settings

log = logging.getLogger("budget.rates")
MAX_XML_BYTES = 200_000


def _rate_out(r: dict) -> dict:
    return {"date": r["date"], "currency": r["currency"], "rate_e4": r["rate_e4"], "source": r["source"]}


def _latest(conn: sqlite3.Connection, source: str, on: str, currency: str = "USD") -> dict | None:
    return common.row(conn, "SELECT * FROM rates WHERE source=? AND currency=? AND active=1 AND date<=? "
                            "ORDER BY date DESC LIMIT 1", (source, currency, on))


def effective(conn: sqlite3.Connection, on: date | str | None = None, currency: str = "USD") -> dict:
    """Действующий курс на дату: активный ручной → НБКР → запасной из настроек."""
    on = str(on or timeutil.today())[:10]
    if currency == "KGS":
        return {"date": on, "currency": "KGS", "rate_e4": 10_000, "source": "nbkr"}
    r = _latest(conn, "manual", on) or _latest(conn, "nbkr", on)
    if r:
        return _rate_out(r)
    return {"date": on, "currency": "USD", "rate_e4": settings.get(conn, "fallback_rate_e4"), "source": "fallback"}


def rate_e4(conn: sqlite3.Connection, currency: str, on: date | str | None = None) -> int:
    return effective(conn, on, currency)["rate_e4"]


def rates_out(conn: sqlite3.Connection, on: date | str | None = None) -> dict:
    on = str(on or timeutil.today())[:10]
    nbkr = _latest(conn, "nbkr", on)
    manual = _latest(conn, "manual", on)
    return {"date": on, "effective": effective(conn, on), "nbkr": _rate_out(nbkr) if nbkr else None,
            "manual": _rate_out(manual) if manual else None}


def set_manual(conn: sqlite3.Connection, on: str, value: int, actor: str) -> dict:
    """Ручной курс действует с даты on и дальше, пока не выключен или не задан новый (§6.8).

    Более поздние ручные записи выключаются: «новый ручной» заменяет их, а не прячется за ними.
    """
    conn.execute("UPDATE rates SET active=0 WHERE source='manual' AND date>?", (on,))
    conn.execute("INSERT INTO rates (date, currency, rate_e4, source, active, fetched_at) VALUES (?,'USD',?,'manual',1,?) "
                 "ON CONFLICT(date, currency, source) DO UPDATE SET rate_e4=excluded.rate_e4, active=1, "
                 "fetched_at=excluded.fetched_at", (on, value, timeutil.now_ts()))
    rid = common.scalar(conn, "SELECT id FROM rates WHERE date=? AND currency='USD' AND source='manual'", (on,))
    common.audit(conn, actor, "rates", rid, "update", {"rate_e4": [None, value]})
    return rates_out(conn, max(on, str(timeutil.today())))


def delete_manual(conn: sqlite3.Connection, on: str | None, actor: str) -> dict:
    """Выключить ручной курс, действующий на дату, — вместе с более ранними: дальше действует НБКР."""
    on = on or str(timeutil.today())
    current = _latest(conn, "manual", on)
    if not current:
        raise common.not_found("rate", on)
    conn.execute("UPDATE rates SET active=0 WHERE source='manual' AND date<=?", (on,))
    common.audit(conn, actor, "rates", current["id"], "delete", None)
    return rates_out(conn, on)


# ------------------------------------------------------------------ НБКР
def parse_nbkr_xml(data: bytes) -> tuple[str, int]:
    """daily.xml → (дата 'YYYY-MM-DD', rate_e4 доллара)."""
    root = ET.fromstring(data)  # внешние сущности expat не загружает
    stamp = datetime.strptime(root.attrib["Date"], "%d.%m.%Y").date()
    for cur in root.iter("Currency"):
        if cur.attrib.get("ISOCode") == "USD":
            nominal = Decimal((cur.findtext("Nominal") or "1").strip())
            value = Decimal(cur.findtext("Value", "").strip().replace(",", "."))
            result = int((value / nominal * 10_000).to_integral_value())
            if not 10_000 <= result <= 10_000_000:   # 1 … 1000 сом за $: иначе это не курс
                raise ValueError(f"странный курс {value}")
            return stamp.isoformat(), result
    raise ValueError("в ответе НБКР нет USD")


def fetch_nbkr(url: str, timeout: float = 8.0) -> tuple[str, int]:
    """Сходить в Нацбанк. Любая ошибка сети или формата → ValueError/OSError."""
    import httpx

    try:
        with httpx.Client(timeout=timeout, follow_redirects=True, headers={"User-Agent": "budget-local/0.1"}) as client:
            resp = client.get(url)
            resp.raise_for_status()
    except httpx.HTTPError as exc:
        raise OSError(f"НБКР не ответил: {type(exc).__name__}") from exc
    if len(resp.content) > MAX_XML_BYTES:
        raise ValueError("слишком большой ответ НБКР")
    try:
        return parse_nbkr_xml(resp.content)
    except (ET.ParseError, KeyError, InvalidOperation) as exc:
        raise ValueError(f"не разобрал ответ НБКР: {type(exc).__name__}") from exc


def save_nbkr(conn: sqlite3.Connection, on: str, value: int) -> None:
    conn.execute("INSERT INTO rates (date, currency, rate_e4, source, active, fetched_at) VALUES (?,'USD',?,'nbkr',1,?) "
                 "ON CONFLICT(date, currency, source) DO UPDATE SET rate_e4=excluded.rate_e4, active=1, "
                 "fetched_at=excluded.fetched_at", (on, value, timeutil.now_ts()))


def refresh(db, url: str, fetch=None) -> dict:
    """POST /rates/refresh: сеть — вне транзакции; 503 только если курса нет вообще."""
    error = None
    try:
        on, value = (fetch or fetch_nbkr)(url)
        with db.write() as conn:
            save_nbkr(conn, on, value)
    except (OSError, ValueError) as exc:
        error = str(exc)
        log.warning("курс НБКР не обновлён: %s", error)
    with db.read() as conn:
        out = rates_out(conn)
    if error and out["effective"]["source"] == "fallback" and not out["nbkr"]:
        raise ApiError(ErrorCode.RATE_UNAVAILABLE, "Нацбанк не ответил, а других курсов нет. Задай курс вручную.",
                       {"last": out["effective"]})
    return out
