-- 003: траты в долларах (отзыв владельца, п. 17).
-- Если сумму ввели не в валюте счёта ($20 с карты в сомах или 500 сом с долларового счёта), счёт получает пересчитанную
-- сумму в своей валюте, а здесь остаётся то, что ввели, и курс пересчёта (сом за $, × 10 000).
ALTER TABLE operations ADD COLUMN orig_amount INTEGER;
ALTER TABLE operations ADD COLUMN orig_currency TEXT CHECK (orig_currency IN ('KGS','USD'));
ALTER TABLE operations ADD COLUMN orig_rate_e4 INTEGER;
