"""Автосверка форм ответов с моками docs/fixtures/api (бриф B1).

Сравниваются имена полей и типы значений, не сами значения. Используется тестом и командой:
    .venv\\Scripts\\python.exe tests\\core\\shapes.py http://127.0.0.1:8077
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from urllib.parse import quote

GOLDEN = Path(__file__).resolve().parents[4] / "docs" / "fixtures" / "api"
# словари с переменными ключами: сравниваются только типы значений
FREE_KEYS = ("by_group", "components")


def _kind(value) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, (int, float)):
        return "number"
    return {str: "string", list: "list", dict: "object"}[type(value)]


def compare(mock, real, path: str = "$", problems: list | None = None) -> list[str]:
    problems = [] if problems is None else problems
    if len(problems) > 15:
        return problems
    a, b = _kind(mock), _kind(real)
    if a == "null" or b == "null":
        return problems
    if a != b:
        problems.append(f"{path}: в моке {a}, в ответе {b}")
    elif a == "object":
        if path.rsplit(".", 1)[-1] in FREE_KEYS:
            return problems
        for key in sorted(set(mock) ^ set(real)):
            problems.append(f"{path}.{key}: {'нет в ответе' if key in mock else 'лишнее в ответе'}")
        for key in set(mock) & set(real):
            compare(mock[key], real[key], f"{path}.{key}", problems)
    elif a == "list" and mock and real:
        for sample_mock, sample_real in zip(mock[:40], real[:40]):
            compare(sample_mock, sample_real, f"{path}[]", problems)
    return problems


def check_all(get) -> tuple[int, list[str]]:
    """get(url) → (статус, тело). → (сколько маршрутов проверено, расхождения)."""
    routes = json.loads((GOLDEN / "routes.json").read_text(encoding="utf-8"))
    failures, checked = [], 0
    for route, info in routes.items():
        url = route.split(" ", 1)[1]
        status, body = get(url)
        checked += 1
        if status != 200:
            failures.append(f"{url}: HTTP {status}")
            continue
        mock = json.loads((GOLDEN / info["file"]).read_text(encoding="utf-8"))
        failures += [f"{url} {p}" for p in compare(mock, body)]
    return checked, failures


def main(base: str) -> int:
    import httpx

    with httpx.Client(base_url=base, timeout=30) as client:
        def get(url: str):
            response = client.get(quote(url, safe="/?=&-_.%"))
            return response.status_code, response.json()

        checked, failures = check_all(get)
    for line in failures:
        print(line)
    print(f"маршрутов проверено: {checked}, расхождений: {len(failures)}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8077"))
