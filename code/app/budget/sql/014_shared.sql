-- 014: раздел общих трат с соседом («Квартира», contract.md §4.27).
-- Деньги — обычные операции: здесь только связь (моя операция + операция соседа) и то, чего в операциях нет.
CREATE TABLE shared_spaces (
    id          INTEGER PRIMARY KEY,
    client_id   TEXT NOT NULL UNIQUE,
    title       TEXT NOT NULL,
    person_id   INTEGER NOT NULL REFERENCES people(id),
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    version     INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX ix_shared_space_person ON shared_spaces(person_id);

CREATE TABLE shared_expenses (
    id           INTEGER PRIMARY KEY,
    client_id    TEXT NOT NULL UNIQUE,
    space_id     INTEGER NOT NULL REFERENCES shared_spaces(id),
    kind         TEXT NOT NULL CHECK (kind IN ('rent','internet','utilities','groceries','household','deposit','other')),
    title        TEXT,
    paid_by      TEXT NOT NULL CHECK (paid_by IN ('me','them')),
    personal     INTEGER NOT NULL DEFAULT 0 CHECK (personal >= 0),  -- часть чека только моя (внутри моей операции)
    other_share  INTEGER,                    -- платил сосед: его собственная доля (в моих деньгах её нет)
    items        TEXT,                       -- позиции чека: JSON [{name, amount, shared}]
    note         TEXT,
    my_op_id     INTEGER REFERENCES operations(id),              -- мой расход (или перевод на счёт депозита)
    their_op_id  INTEGER NOT NULL REFERENCES operations(id),     -- «Займ выдан» (платил я) / «Мой долг» (платил сосед)
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL,
    deleted_at   TEXT,
    version      INTEGER NOT NULL DEFAULT 1,
    CHECK (paid_by = 'me' OR other_share IS NOT NULL)
);
CREATE INDEX ix_shared_expense_space ON shared_expenses(space_id);
CREATE UNIQUE INDEX ux_shared_my_op ON shared_expenses(my_op_id) WHERE deleted_at IS NULL AND my_op_id IS NOT NULL;
CREATE UNIQUE INDEX ux_shared_their_op ON shared_expenses(their_op_id) WHERE deleted_at IS NULL;

-- ссылка соседу — на раздел, а не на страницу должника
ALTER TABLE share_links ADD COLUMN space_id INTEGER REFERENCES shared_spaces(id);

-- С кем есть общий раздел, взаимные долги сворачиваются в одну сумму. У остальных людей всё как было.
DROP VIEW v_person_debt;
CREATE VIEW v_person_debt AS
WITH b AS (
    SELECT p.id AS person_id, p.display_name,
           COALESCE(SUM(CASE d.kind WHEN 'lent' THEN d.amount WHEN 'repaid' THEN -d.amount
                                    WHEN 'forgiven' THEN -d.amount END), 0) AS a,
           COALESCE(SUM(CASE d.kind WHEN 'borrowed' THEN d.amount WHEN 'repaid_by_me' THEN -d.amount END), 0) AS i,
           MAX(CASE WHEN d.kind = 'lent' THEN d.date END)   AS last_lent,
           MAX(CASE WHEN d.kind = 'repaid' THEN d.date END) AS last_repaid,
           EXISTS (SELECT 1 FROM shared_spaces s WHERE s.person_id = p.id) AS shared
    FROM people p
    LEFT JOIN debt_events d ON d.person_id = p.id AND d.deleted_at IS NULL
    GROUP BY p.id
)
SELECT person_id, display_name,
       CASE WHEN shared THEN MAX(a - i, 0) ELSE a END AS owed_to_me,
       CASE WHEN shared THEN MAX(i - a, 0) ELSE i END AS i_owe,
       last_lent, last_repaid
FROM b;
