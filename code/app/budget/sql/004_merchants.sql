-- 004: места (п. 20). «Куликовский», «КД Куликовский ФМ…», «KD Kulikovskiy» — одно место.
-- Операции не переписываются: место определяется по правилам при чтении, поэтому правки владельца
-- действуют и на прошлые траты.
CREATE TABLE merchants (
    id           INTEGER PRIMARY KEY,
    name         TEXT NOT NULL,                -- как показывать
    note         TEXT,
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL,
    version      INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE merchant_aliases (
    id            INTEGER PRIMARY KEY,
    merchant_id   INTEGER NOT NULL REFERENCES merchants(id) ON DELETE CASCADE,
    pattern       TEXT NOT NULL,                -- как ввели
    pattern_norm  TEXT NOT NULL,                -- нижний регистр, ё→е, только буквы и цифры
    match         TEXT NOT NULL CHECK (match IN ('exact','word')),  -- всё название | с начала любого слова
    source        TEXT NOT NULL CHECK (source IN ('seed','manual')),
    created_at    TEXT NOT NULL,
    UNIQUE (pattern_norm, match)
);
CREATE INDEX ix_merchant_alias_owner ON merchant_aliases(merchant_id);
