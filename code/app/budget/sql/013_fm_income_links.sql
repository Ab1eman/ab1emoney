-- Поток T, волна 3, FM (2026-12-06), T5-R1: только данные, схема не меняется.
-- Ожидаемый доход в статусе «ждём», у которого связанной живой операции нет (связь снята миграцией 012 или
-- операция удалена), а доход под него уже записан руками: бот напоминал «не отмечен», и «Пришло» создавало
-- второй доход. Связать с записанной операцией, если пара однозначна в обе стороны: под ожидание подходит
-- ровно одна операция, и эта операция подходит ровно одному ожиданию. Правило подбора — как
-- plan.recorded_incomes: та же категория (план или источник ожидания), та же валюта (исходная или счёта),
-- сумма ±15%, день — с 1-го числа месяца окна до конца окна + 3 дня, операция не закрыла другое ожидание.
-- Неоднозначные остаются «ждём», в audit_log — запись с кандидатами ("m013_ambiguous").
-- Обратимо: audit_log (actor 'migration', "m013": 1, [было, стало]); откат — findings/f-fm/undo_012.py --m 13.

CREATE TEMP TABLE _m013_exp AS
SELECT e.id, e.amount, e.currency, e.operation_id AS old_op,
       substr(e.window_from, 1, 8) || '01' AS d_from, date(e.window_to, '+3 days') AS d_to,
       COALESCE((SELECT p.category_id FROM income_plans p WHERE p.id = e.plan_id),
                (SELECT c.id FROM categories c
                 WHERE c.code = CASE WHEN instr(e.source, '.') > 0 THEN e.source ELSE 'income.' || e.source END),
                (SELECT c.id FROM categories c WHERE c.code = 'income.other')) AS cat
FROM expected_incomes e
WHERE e.status = 'expected'
  AND (e.operation_id IS NULL
       OR NOT EXISTS (SELECT 1 FROM operations o WHERE o.id = e.operation_id AND o.deleted_at IS NULL));

CREATE TEMP TABLE _m013_cand AS
SELECT x.id AS e, o.id AS op
FROM _m013_exp x JOIN operations o
  ON o.type = 'income' AND o.deleted_at IS NULL AND o.is_fee = 0 AND o.category_id = x.cat
 AND o.day BETWEEN x.d_from AND x.d_to
WHERE NOT EXISTS (SELECT 1 FROM expected_incomes r WHERE r.operation_id = o.id AND r.status = 'received')
  AND ((o.orig_currency = x.currency AND abs(o.orig_amount - x.amount) * 100 <= x.amount * 15)
    OR (COALESCE(o.orig_currency, '') <> x.currency AND o.currency = x.currency
        AND abs(o.amount - x.amount) * 100 <= x.amount * 15));

CREATE TEMP TABLE _m013_link AS
SELECT c.e, c.op FROM _m013_cand c
WHERE (SELECT count(*) FROM _m013_cand k WHERE k.e = c.e) = 1
  AND (SELECT count(*) FROM _m013_cand k WHERE k.op = c.op) = 1;

INSERT INTO audit_log (ts, actor, entity, entity_id, action, diff)
SELECT strftime('%Y-%m-%dT%H:%M:%S+06:00', 'now', '+6 hours'), 'migration', 'expected_incomes', l.e, 'update',
       json_object('status', json_array('expected', 'received'), 'operation_id', json_array(x.old_op, l.op),
                   'm013', 1)
FROM _m013_link l JOIN _m013_exp x ON x.id = l.e;

UPDATE expected_incomes
SET status = 'received', operation_id = (SELECT l.op FROM _m013_link l WHERE l.e = expected_incomes.id),
    version = version + 1, updated_at = strftime('%Y-%m-%dT%H:%M:%S+06:00', 'now', '+6 hours')
WHERE id IN (SELECT e FROM _m013_link);

-- неоднозначные: остаются «ждём», в журнал — кандидаты (человек выберет «отметить пришло» сам)
INSERT INTO audit_log (ts, actor, entity, entity_id, action, diff)
SELECT strftime('%Y-%m-%dT%H:%M:%S+06:00', 'now', '+6 hours'), 'migration', 'expected_incomes', c.e, 'update',
       json_object('m013_ambiguous', json_group_array(c.op), 'm013', 1)
FROM _m013_cand c
WHERE c.e NOT IN (SELECT e FROM _m013_link)
GROUP BY c.e;

DROP TABLE _m013_exp;
DROP TABLE _m013_cand;
DROP TABLE _m013_link;
