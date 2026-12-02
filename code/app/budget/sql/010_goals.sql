-- Цели накоплений (волна 6, п. 1). Сумма — сомы (тыйыны). Прогресс считается на лету:
--   source='savings' — сумма операций «Отложил» с start_date (деньги, ушедшие с обычных счетов);
--   source='balance' — остаток счёта account_id в сомах.
-- include_in_forecast — «сколько нужно в месяц» уменьшает «можно тратить» в прогнозе.
CREATE TABLE goals (
    id                   INTEGER PRIMARY KEY,
    client_id            TEXT UNIQUE,
    title                TEXT NOT NULL,
    amount               INTEGER NOT NULL CHECK (amount > 0),
    due_date             TEXT,                      -- 'YYYY-MM-DD' или NULL = без срока
    account_id           INTEGER REFERENCES accounts(id),
    source               TEXT NOT NULL DEFAULT 'savings' CHECK (source IN ('savings','balance')),
    start_date           TEXT NOT NULL,             -- с какого дня считаются «Отложил»
    status               TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','done','dropped')),
    include_in_forecast  INTEGER NOT NULL DEFAULT 0,
    note                 TEXT,
    created_at           TEXT NOT NULL,
    updated_at           TEXT NOT NULL,
    version              INTEGER NOT NULL DEFAULT 1,
    CHECK (source = 'savings' OR account_id IS NOT NULL)
);
