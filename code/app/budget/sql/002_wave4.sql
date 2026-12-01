-- budget:foreign_keys=off
-- Волна 4 (отзыв владельца 2026-12-01):
--   1) тип операции 'found' — «Найдено / корректировка»: деньги появились (или пропали), откуда —
--      неизвестно. Не доход и не расход, меняет только остаток счёта. CHECK в SQLite не меняется на месте,
--      поэтому таблица operations пересобирается (данные и id сохраняются).
--   2) obligations.include_in_forecast — «учитывать в прогнозе».
--   3) person_aliases.note — пометка к алиасу («хозяйка квартиры: платежи за квартиру»).

DROP VIEW v_real_expenses_month;
DROP VIEW v_ops;

CREATE TABLE operations_new (
    id                 INTEGER PRIMARY KEY,
    client_id          TEXT NOT NULL UNIQUE,
    ts                 TEXT NOT NULL,
    day                TEXT GENERATED ALWAYS AS (substr(ts, 1, 10)) STORED,
    month              TEXT GENERATED ALWAYS AS (substr(ts, 1, 7)) STORED,
    account_id         INTEGER NOT NULL REFERENCES accounts(id),
    amount             INTEGER NOT NULL CHECK (amount <> 0),  -- со знаком: − ушло со счёта, + пришло
    currency           TEXT NOT NULL CHECK (currency IN ('KGS','USD')),  -- = валюта счёта
    rate_e4            INTEGER NOT NULL DEFAULT 10000,        -- курс на дату операции
    amount_kgs         INTEGER NOT NULL,                      -- round(amount * rate_e4 / 10000), со знаком
    type               TEXT NOT NULL CHECK (type IN ('expense','income','transfer','loan_out','loan_back',
                                                     'my_debt','for_other','inflow','saving','found')),
    category_id        INTEGER REFERENCES categories(id),
    person_id          INTEGER REFERENCES people(id),
    merchant           TEXT,                -- кто/где, человеческим языком: 'Куликовский', 'Бакыт Асанов'
    comment            TEXT,
    parent_id          INTEGER REFERENCES operations(id),     -- строка комиссии → основная операция
    is_fee             INTEGER NOT NULL DEFAULT 0,            -- 1 = это строка комиссии 3%
    transfer_group     TEXT,                -- общий ключ двух ног перевода между своими
    one_off            INTEGER NOT NULL DEFAULT 0,            -- разовая трата: не входит в средние (§6.5)
    source             TEXT NOT NULL CHECK (source IN ('manual','import','bot','template','migration')),
    import_id          INTEGER REFERENCES imports(id),
    statement_line_id  INTEGER REFERENCES statement_lines(id),
    rule_id            INTEGER REFERENCES rules(id),          -- каким правилом размечена
    debt_event_id      INTEGER REFERENCES debt_events(id),    -- деньги этой записи долга (займ двумя переводами → 2 операции)
    status             TEXT NOT NULL DEFAULT 'ok' CHECK (status IN ('ok','review')),
    question           TEXT,                -- что непонятно (для status='review')
    created_at         TEXT NOT NULL,
    updated_at         TEXT NOT NULL,
    deleted_at         TEXT,
    version            INTEGER NOT NULL DEFAULT 1,
    CHECK (category_id IS NOT NULL OR type NOT IN ('expense','income') OR status = 'review'),
    CHECK (person_id IS NOT NULL OR type NOT IN ('loan_out','loan_back') OR status = 'review'),
    CHECK (type <> 'loan_out' OR amount < 0),
    CHECK (type <> 'loan_back' OR amount > 0),
    CHECK (is_fee = 0 OR (parent_id IS NOT NULL AND type = 'expense'))
);

INSERT INTO operations_new (id, client_id, ts, account_id, amount, currency, rate_e4, amount_kgs, type,
    category_id, person_id, merchant, comment, parent_id, is_fee, transfer_group, one_off, source, import_id,
    statement_line_id, rule_id, debt_event_id, status, question, created_at, updated_at, deleted_at, version)
SELECT id, client_id, ts, account_id, amount, currency, rate_e4, amount_kgs, type,
    category_id, person_id, merchant, comment, parent_id, is_fee, transfer_group, one_off, source, import_id,
    statement_line_id, rule_id, debt_event_id, status, question, created_at, updated_at, deleted_at, version
FROM operations;

DROP TABLE operations;
ALTER TABLE operations_new RENAME TO operations;

CREATE INDEX ix_ops_month ON operations(month) WHERE deleted_at IS NULL;
CREATE INDEX ix_ops_account_ts ON operations(account_id, ts);
CREATE INDEX ix_ops_person ON operations(person_id);
CREATE INDEX ix_ops_debt_event ON operations(debt_event_id);
CREATE INDEX ix_ops_category ON operations(category_id);
CREATE INDEX ix_ops_updated ON operations(updated_at);
CREATE UNIQUE INDEX ux_ops_statement_line ON operations(statement_line_id) WHERE statement_line_id IS NOT NULL;

-- Живые операции с группой и категорией (для отчётов).
CREATE VIEW v_ops AS
SELECT o.*, c.code AS category_code, c.name AS category_name,
       g.code AS group_code, g.name AS group_name, g.kind AS group_kind,
       COALESCE(c.in_avg, g.in_avg, 1) AS cat_in_avg
FROM operations o
LEFT JOIN categories c ON c.id = o.category_id
LEFT JOIN category_groups g ON g.id = c.group_id
WHERE o.deleted_at IS NULL;

-- Реальные расходы по месяцам, тыйыны, положительное число (§6.1).
CREATE VIEW v_real_expenses_month AS
SELECT month, -SUM(amount_kgs) AS real_expenses,
       -SUM(CASE WHEN group_code = 'partner' THEN amount_kgs ELSE 0 END) AS partner_net
FROM v_ops
WHERE type = 'expense'
GROUP BY month;

ALTER TABLE obligations ADD COLUMN include_in_forecast INTEGER NOT NULL DEFAULT 1;
ALTER TABLE person_aliases ADD COLUMN note TEXT;
