-- Бюджет по группам «план против факта» (волна 6, п. 3): сколько собираюсь потратить в месяц на группу.
-- Сумма — сомы (тыйыны). Факт считается на лету по расходам месяца (v_ops), предупреждения мягкие.
CREATE TABLE group_plans (
    month       TEXT NOT NULL,                       -- 'YYYY-MM'
    group_id    INTEGER NOT NULL REFERENCES category_groups(id) ON DELETE CASCADE,
    amount      INTEGER NOT NULL CHECK (amount >= 0),
    updated_at  TEXT NOT NULL,
    PRIMARY KEY (month, group_id)
);
