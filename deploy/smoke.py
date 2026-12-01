"""Проверка развёрнутого контейнера (режим входа cf_access). Секреты не печатает.

Запуск внутри контейнера (его настройки уже в окружении):
    docker compose exec -T ab1emoney python - http://127.0.0.1:8077 < smoke.py
Проверяет: health 200; API без JWT — 401/403; поддельный JWT — 401; Mini App: верная подпись initData от
разрешённого id — 200, чужой id — 403, испорченная подпись — 401. Токен бота берётся из окружения.
"""
import hashlib
import hmac
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

BASE = sys.argv[1].rstrip("/") + os.environ.get("BUDGET_BASE_PATH", "")
TG = BASE + os.environ.get("TG_MINIAPP_PREFIX", "/tg")
TOKEN = os.environ.get("TG_BOT_TOKEN", "")
ALLOWED = int(os.environ.get("TG_ALLOWED_USER_IDS", "0").split(",")[0] or 0)


def status(url, headers=None):
    req = urllib.request.Request(url, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


def init_data(user_id, good=True):
    fields = {"auth_date": str(int(time.time())), "query_id": "smoke",
              "user": json.dumps({"id": user_id, "first_name": "smoke"}, separators=(",", ":"))}
    check = "\n".join(f"{k}={v}" for k, v in sorted(fields.items()))
    secret = hmac.new(b"WebAppData", TOKEN.encode(), hashlib.sha256).digest()
    sign = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    fields["hash"] = sign if good else "0" * 64
    return urllib.parse.urlencode(fields)


results = []


def expect(name, got, ok):
    results.append((name, got, got in ok))
    print(f"{'ok ' if got in ok else 'BAD'} {name}: {got}")


expect("health", status(BASE + "/api/v1/health"), {200})
expect("api без JWT", status(BASE + "/api/v1/meta"), {401, 403})
expect("api с поддельным JWT", status(BASE + "/api/v1/meta", {"Cf-Access-Jwt-Assertion": "a.b.c"}), {401, 403})
expect("index без JWT", status(BASE + "/"), {401, 403})
if TOKEN and ALLOWED:
    expect("miniapp: свой id", status(TG + "/api/v1/me", {"X-Telegram-Init-Data": init_data(ALLOWED)}), {200})
    expect("miniapp: чужой id", status(TG + "/api/v1/me", {"X-Telegram-Init-Data": init_data(ALLOWED + 1)}), {403})
    expect("miniapp: плохая подпись", status(TG + "/api/v1/me",
                                             {"X-Telegram-Init-Data": init_data(ALLOWED, good=False)}), {401})
    expect("miniapp: без initData", status(TG + "/api/v1/me"), {401})
    expect("miniapp: оболочка", status(TG + "/"), {200})
else:
    print("skip miniapp: нет TG_BOT_TOKEN или TG_ALLOWED_USER_IDS")
sys.exit(0 if all(ok for *_, ok in results) else 1)
