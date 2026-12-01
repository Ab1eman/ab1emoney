# Развёртывание Ab1emoney

Пример: домен `example.com`, приложение по адресу `https://example.com/budget/` (`BUDGET_BASE_PATH=/budget`).
Можно и в корне домена (`BUDGET_BASE_PATH=` пусто).

## 1. Контейнер
```sh
cd deploy
cp ab1emoney.env.example .env && chmod 600 .env    # заполнить
mkdir -p data && sudo chown 10001:10001 data && chmod 700 data   # процесс в контейнере работает под uid 10001
docker compose up -d --build
docker compose ps                                   # healthy через ~30 с
```
Память: в покое ~120–200 МБ (растёт с базой), лимит в compose — 384 МБ. На маленьком VPS полезен swap 1–2 ГБ.

## 2. HTTPS-прокси (один из вариантов)
**Caddy** (сам получит сертификат):
```
example.com {
    reverse_proxy /budget* 127.0.0.1:8077
}
```
**nginx:** `location /budget/ { proxy_pass http://127.0.0.1:8077; proxy_set_header Host $host; proxy_set_header X-Forwarded-Proto https; }`
(и сертификат через certbot). С PIN-входом (`lan_pin`) прокси обязателен — без HTTPS PIN уйдёт открытым текстом.

**Cloudflare Tunnel + Access** (сервер без открытых портов):
1. Туннель `cloudflared`: правило для `example.com`, путь `^/budget(/.*)?$` → `http://ab1emoney:8077` (контейнер
   в одной Docker-сети с cloudflared — см. комментарий в `docker-compose.yml`) или `http://127.0.0.1:8077`.
2. Access-приложение на `example.com/budget` с политикой Allow по вашей почте; `BUDGET_AUTH_MODE=cf_access`,
   `CF_ACCESS_TEAM_DOMAIN`, `CF_ACCESS_AUD` — из этого приложения.
3. Отдельные Access-приложения с политикой **Bypass**: `example.com/budget/tg` (Mini App: вход проверяет подпись
   Telegram) и `example.com/budget/s` (ссылки должникам: токен в ссылке, только чтение одной страницы).
4. Проверка: без входа `https://example.com/budget/` → 302 на Access; `/budget/tg/api/v1/me` → 401;
   `/budget/s/<любой токен>/data` → 404.

## 3. Проверка контейнера
```sh
docker compose exec -T ab1emoney python - http://127.0.0.1:8077 < smoke.py
```

## 4. Резервные копии
```sh
sudo install -m 755 ab1emoney-backup /usr/local/sbin/ab1emoney-backup
sudo install -m 644 ab1emoney-backup.service ab1emoney-backup.timer /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now ab1emoney-backup.timer
sudo systemctl start ab1emoney-backup.service && ls /var/backups/ab1emoney
```
Папку данных задаёт `AB1EMONEY_DATA` (по умолчанию `/opt/ab1emoney/data`). Скрипт делает согласованную копию каждой
базы SQLite (`.backup` + `integrity_check`): `core.sqlite` и `budgets/*/budget.sqlite` (или `budget.sqlite` старой
раскладки), добавляет фото, загруженные выписки и `personal.json` бюджетов, пишет `MANIFEST.txt`, хранит 14 последних.
Если какая-то база не прошла проверку или баз нет — архива нет, код выхода ≠ 0. `secrets.json` (токен бота, введённый
в приложении) в копии не входит — держите токен и в `.env` или введите заново после восстановления.
Копируйте архивы и на другой компьютер.

## 5. Обновление
```sh
git pull
docker compose exec ab1emoney true && sudo /usr/local/sbin/ab1emoney-backup   # копия перед обновлением
docker compose up -d --build                                                  # миграции базы — при старте
```
Откат: `git checkout <прежний коммит>` → `docker compose up -d --build`; база — из копии (контейнер остановлен,
архив распаковать в `data/`, владелец файлов 10001).

## 6. Перед коммитом: нет ли личных данных
```sh
git grep -nIiE "[0-9]{8,10}:[A-Za-z0-9_-]{30,}|ghp_|github_pat_|-----BEGIN" -- .
```
Имена людей, свои телефоны и написания в выписках — только в `personal.json` (вне git).
