-- 005: ссылка должнику на его страницу, только просмотр (п. 24).
-- Сам токен в базе не хранится — только sha256: по копии базы ссылку не восстановить.
CREATE TABLE share_links (
    id              INTEGER PRIMARY KEY,
    person_id       INTEGER NOT NULL REFERENCES people(id) ON DELETE CASCADE,
    token_hash      TEXT NOT NULL UNIQUE,
    note            TEXT,                       -- пометка владельца; должнику не показывается
    created_at      TEXT NOT NULL,
    expires_at      TEXT NOT NULL,
    revoked_at      TEXT,
    last_opened_at  TEXT,
    views           INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX ix_share_person ON share_links(person_id);
