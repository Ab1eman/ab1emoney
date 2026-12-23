"""ELQR — ссылка на оплату в банках Кыргызстана: https://pay.payqr.kg#<поля>.

Поля — «номер (2 знака) + длина (2 знака) + значение»; длина считается в символах, а не в байтах.
54 — сумма в тыйынах, 63 — последние 4 знака SHA-256 от всего, что до него.
Реквизиты получателя живут только в базе бюджета: в коде их нет, в ответы владельцу уходит лишь маска.
"""
from __future__ import annotations

import hashlib
import re
from urllib.parse import quote, unquote, urlsplit

ROUTER = "https://pay.payqr.kg/#"            # общая страница: сама открывает банк, который выберет человек
ROUTER_HOST = "pay.payqr.kg"
AMOUNT, NAME, CHECKSUM = "54", "59", "63"
MAX_LINK = 1000


class BadQr(ValueError):
    """Текст ошибки — для владельца."""


def _parse(payload: str) -> list[tuple[str, str]]:
    fields, at = [], 0
    while at < len(payload):
        head = payload[at:at + 4]
        if not re.fullmatch(r"[0-9]{4}", head):
            raise BadQr("не похоже на QR для переводов ELQR")
        end = at + 4 + int(head[2:])
        if end > len(payload):
            raise BadQr("QR прочитан не до конца")
        fields.append((head[:2], payload[at + 4:end]))
        at = end
    return fields


def _build(fields: list[tuple[str, str]]) -> str:
    return "".join(f"{tag}{len(value):02d}{value}" for tag, value in fields)


def _checksum(body: str) -> str:
    return hashlib.sha256(body.encode()).hexdigest()[-4:]


def _split(link: str) -> tuple[str, list[tuple[str, str]]]:
    """→ (начало ссылки до полей, поля). Проверяет строение и контрольную сумму."""
    link = link.strip()
    if not link or len(link) > MAX_LINK:
        raise BadQr("не похоже на QR для переводов ELQR")
    head, mark, raw = link.partition("#")
    if not mark:
        head, raw = "", link                 # одни поля, без адреса
    # чужой адрес не сохраняем: на странице должника кнопка ведёт только на общую страницу оплаты
    url = urlsplit(head)
    ours = url.scheme == "https" and url.netloc == ROUTER_HOST and not url.query
    error = None
    for payload in dict.fromkeys((raw, unquote(raw))):
        try:
            fields = _parse(payload)
        except BadQr as exc:
            error = error or exc
            continue
        tags = [tag for tag, _ in fields]
        if not tags or len(set(tags)) != len(tags) or tags[0] != "00" or tags[-1] != CHECKSUM:
            error = BadQr("не похоже на QR для переводов ELQR")
        elif fields[-1][1].lower() != _checksum(_build(fields[:-1])):
            error = BadQr("контрольная сумма не сошлась — считай QR ещё раз")
        else:
            return (f"{head}#" if ours else ROUTER), fields
    raise error


def check(link: str) -> str:
    """Личный многоразовый QR → ссылка для хранения (без суммы). Иначе BadQr."""
    head, fields = _split(link)
    if dict(fields).get("01") != "11":
        raise BadQr("это одноразовый QR — нужен постоянный, «для получения переводов»")
    return _link(head, [f for f in fields if f[0] not in (AMOUNT, CHECKSUM)])


def with_amount(link: str, amount: int) -> str:
    """Та же ссылка с суммой (тыйыны): банк подставит её сам."""
    if amount <= 0:
        raise ValueError("сумма больше нуля")
    head, fields = _split(link)
    body = [f for f in fields if f[0] not in (AMOUNT, CHECKSUM)]
    at = next((i for i, (tag, _) in enumerate(body) if tag > AMOUNT), len(body))
    return _link(head, [*body[:at], (AMOUNT, str(amount)), *body[at:]])


def _link(head: str, body: list[tuple[str, str]]) -> str:
    text = _build(body)
    payload = f"{text}{CHECKSUM}04{_checksum(text)}"
    return head + quote(payload, safe="!#$&'()*+,/:;=?@[]")


def recipient(link: str) -> dict:
    """Кому придут деньги — для показа владельцу: имя из QR и последние 4 цифры."""
    fields = dict(_split(link)[1])
    digits = ""
    for tag in range(32, 40):
        try:
            inner = dict(_parse(fields.get(str(tag), "")))
        except BadQr:
            continue
        if inner.get("10"):
            digits = re.sub(r"\D", "", inner["10"])[-4:]
            break
    return {"name": fields.get(NAME) or None, "last4": digits or None}
