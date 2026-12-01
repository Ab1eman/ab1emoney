"""Деньги — только целые минорные единицы (тыйыны / центы), contract.md §4.1.

Никаких float для денег: округление — round half even на целых числах.
"""
from __future__ import annotations

RATE_SCALE = 10_000


def div_round(num: int, den: int) -> int:
    """num / den, округление half-even, только целая арифметика."""
    if den == 0:
        raise ZeroDivisionError("div_round")
    if den < 0:
        num, den = -num, -den
    q, r = divmod(num, den)
    twice = 2 * r
    if twice > den or (twice == den and q % 2):
        q += 1
    return q


def to_kgs(amount: int, rate_e4: int) -> int:
    """Сумма в минорных единицах валюты → тыйыны по курсу rate_e4 (§4.1)."""
    return div_round(amount * rate_e4, RATE_SCALE)


def convert(amount: int, currency: str, rate_e4: int) -> int:
    return amount if currency == "KGS" else to_kgs(amount, rate_e4)


def fee(amount: int, bp: int) -> int:
    """Комиссия за перевод (§6.9): round(|amount| × bp / 10000), всегда >= 0."""
    return div_round(abs(amount) * bp, 10_000)


def format_som(x: int) -> str:
    """тыйыны → '29 870' / '1 966,72' (минус — типографский)."""
    whole, cents = divmod(abs(x), 100)
    s = f"{whole:,}".replace(",", " ")
    if cents:
        s += f",{cents:02d}"
    return ("−" if x < 0 else "") + s


def format_rate(rate_e4: int) -> str:
    """873000 → '87,3'."""
    s = f"{rate_e4 / RATE_SCALE:.4f}".rstrip("0").rstrip(".")
    return s.replace(".", ",")
