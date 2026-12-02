-- Настройки человека (не бюджета): напоминания бота и прочие уведомления (волна 6, п. 5).
-- Ключ → JSON. Сейчас один ключ 'reminders' (budget.access.user_settings).
CREATE TABLE user_settings (
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    key         TEXT NOT NULL,
    value       TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    PRIMARY KEY (user_id, key)
);
