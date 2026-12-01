-- core.sqlite — общий файл сервера: кто есть кто и кто что видит (docs/accounts.md §1.4).
-- Данные бюджетов здесь не хранятся: каждый бюджет — свой файл budgets/<public_id>/budget.sqlite.
-- Открывается только модулем budget/access/* (сервисы бюджета его не импортируют — проверяет тест).
-- Время — ISO-строки с поясом, как в схеме бюджета.

CREATE TABLE schema_migrations (
    version     INTEGER PRIMARY KEY,
    name        TEXT NOT NULL,
    applied_at  TEXT NOT NULL
);

CREATE TABLE budgets (
    id          INTEGER PRIMARY KEY,
    public_id   TEXT NOT NULL UNIQUE CHECK (public_id GLOB 'b[a-z2-7][a-z2-7][a-z2-7][a-z2-7][a-z2-7][a-z2-7][a-z2-7][a-z2-7][a-z2-7][a-z2-7][a-z2-7][a-z2-7]'),
                                            -- 'b' + 12 base32; он же имя папки, он же X-Budget-Id
    name        TEXT NOT NULL,              -- «Мой бюджет», «Бюджет мамы»
    status      TEXT NOT NULL DEFAULT 'ok' CHECK (status IN ('ok','migration_failed','archived')),
    created_by  INTEGER REFERENCES users(id),
    created_at  TEXT NOT NULL
);

CREATE TABLE users (
    id                 INTEGER PRIMARY KEY,
    name               TEXT NOT NULL,
    email              TEXT UNIQUE CHECK (email IS NULL OR email = lower(email)),
    tg_user_id         INTEGER UNIQUE CHECK (tg_user_id IS NULL OR tg_user_id > 0),
    is_admin           INTEGER NOT NULL DEFAULT 0 CHECK (is_admin IN (0,1)),
    default_budget_id  INTEGER REFERENCES budgets(id),
    bot_budget_id      INTEGER REFERENCES budgets(id),   -- активный бюджет в боте (/budget)
    disabled_at        TEXT,
    last_seen_at       TEXT,
    created_at         TEXT NOT NULL,
    CHECK (email IS NOT NULL OR tg_user_id IS NOT NULL OR is_admin = 1)
                                            -- админ режима local может быть без почты и Telegram
);

CREATE TABLE memberships (
    id          INTEGER PRIMARY KEY,
    budget_id   INTEGER NOT NULL REFERENCES budgets(id) ON DELETE CASCADE,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    role        TEXT NOT NULL CHECK (role IN ('owner','viewer')),
    granted_by  INTEGER REFERENCES users(id),
    created_at  TEXT NOT NULL,
    UNIQUE (budget_id, user_id)
);
CREATE UNIQUE INDEX ux_one_owner ON memberships(budget_id) WHERE role = 'owner';   -- v1: один владелец
CREATE INDEX ix_member_user ON memberships(user_id);

CREATE TABLE invites (
    id               INTEGER PRIMARY KEY,
    token_hash       TEXT NOT NULL UNIQUE,          -- sha256(токен); сам токен показывается один раз
    label            TEXT NOT NULL,                 -- «Мама» — пометка пригласившего
    created_by       INTEGER NOT NULL REFERENCES users(id),   -- админ (п. 28а) или сам себе (for_user_id)
    creates_user     INTEGER NOT NULL DEFAULT 0 CHECK (creates_user IN (0,1)),
    creates_budget   INTEGER NOT NULL DEFAULT 0 CHECK (creates_budget IN (0,1)),
    grant_budget_id  INTEGER REFERENCES budgets(id) ON DELETE CASCADE,  -- выдать просмотр этого бюджета
    grant_role       TEXT CHECK (grant_role IS NULL OR grant_role = 'viewer'),
    bind             TEXT NOT NULL DEFAULT 'any' CHECK (bind IN ('any','tg','email')),
    for_user_id      INTEGER REFERENCES users(id),  -- «вход с компьютера»: привязка способа входа к себе
    expires_at       TEXT NOT NULL,
    used_at          TEXT,
    used_by          INTEGER REFERENCES users(id),
    revoked_at       TEXT,
    created_at       TEXT NOT NULL,
    CHECK (creates_budget = 0 OR creates_user = 1),
    CHECK ((grant_budget_id IS NULL) = (grant_role IS NULL)),
    CHECK (creates_user = 1 OR grant_budget_id IS NOT NULL OR for_user_id IS NOT NULL)
);

-- Страница должника: токен → файл бюджета. Источник правды о сроке и отзыве — share_links в бюджете.
CREATE TABLE share_routes (
    token_hash  TEXT PRIMARY KEY,
    budget_id   INTEGER NOT NULL REFERENCES budgets(id) ON DELETE CASCADE
);

-- Настройки сервера (были в settings бюджета: tg_enabled, tg_miniapp_url, tg_bot_username,
-- tg_token_changed_at; плюс backup_keep, setup_code_hash). Сам токен бота — в secrets.json.
CREATE TABLE instance_settings (
    key         TEXT PRIMARY KEY,
    value       TEXT NOT NULL,              -- JSON
    updated_at  TEXT NOT NULL
);

CREATE TABLE core_audit (
    id        INTEGER PRIMARY KEY,
    ts        TEXT NOT NULL,
    user_id   INTEGER REFERENCES users(id),   -- кто сделал; NULL = система / миграция
    channel   TEXT NOT NULL CHECK (channel IN ('web','miniapp','bot','migration','system')),
    action    TEXT NOT NULL CHECK (action IN ('admin.setup','budget.create','budget.rename',
                                              'budget.admin_view',          -- админ открыл чужой бюджет (раз в день)
                                              'invite.create','invite.accept','invite.revoke',
                                              'membership.grant','membership.revoke',
                                              'user.disable','user.enable','user.link','user.rename',
                                              'settings.telegram')),
    target    TEXT,                           -- 'user:5', 'budget:bk3…', 'invite:12'
    details   TEXT                            -- JSON без токенов и без данных бюджетов
);
CREATE INDEX ix_core_audit_ts ON core_audit(ts);
CREATE INDEX ix_core_audit_view ON core_audit(action, user_id, target, ts);

-- Этап 5 (публичная версия без Cloudflare): вход виджетом Telegram → своя кука. Пока не используется.
CREATE TABLE sessions (
    id_hash     TEXT PRIMARY KEY,           -- sha256(значение куки ab_session)
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at  TEXT NOT NULL,
    expires_at  TEXT NOT NULL,
    revoked_at  TEXT
);
