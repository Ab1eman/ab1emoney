-- 015: «Я перевёл» со страницы должника (contract.md §4.28).
-- Это только слова должника: долг меняет операция, которую создаёт подтверждение владельца.
CREATE TABLE pay_claims (
    id            INTEGER PRIMARY KEY,
    person_id     INTEGER NOT NULL REFERENCES people(id) ON DELETE CASCADE,
    link_id       INTEGER REFERENCES share_links(id) ON DELETE SET NULL,
    amount        INTEGER NOT NULL CHECK (amount > 0),        -- тыйыны
    status        TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','confirmed','rejected')),
    created_at    TEXT NOT NULL,
    notified_at   TEXT,                       -- когда бот спросил владельца
    decided_at    TEXT,
    operation_id  INTEGER REFERENCES operations(id) ON DELETE SET NULL
);
CREATE INDEX ix_pay_claims_person ON pay_claims(person_id);
