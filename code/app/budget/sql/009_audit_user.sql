-- Аккаунты (docs/accounts.md §1.5): кто сделал запись. actor остаётся каналом (web/miniapp/bot/…),
-- user_id — человек из core.sqlite (users.id). NULL — система, перенос и записи до аккаунтов.
-- Старый код этот столбец просто не видит — откат возможен обратной заменой файла (§6.4).
ALTER TABLE audit_log ADD COLUMN user_id INTEGER;
