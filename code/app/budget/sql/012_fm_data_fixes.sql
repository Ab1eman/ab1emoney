-- Поток T, волна 2, FM (2026-12-06): только данные, схема не меняется.
-- Обратимо: каждое изменение строки записано в audit_log (actor 'migration', в diff ключ "m012": 1 и [было, стало]);
-- откат — findings/f-fm/undo_012.py (путь к базе параметром). Время записи — сейчас по Бишкеку.

-- ---------------------------------------------------------------- T4-9: пары ног переводов из выписок
-- Перенос из выписок записал перевод между своими двумя отдельными строками (по одной из выписки каждого банка)
-- без transfer_group: удаление одной ноги оставляло вторую, остатки счетов расходились. Пара — сумма в сомах
-- с обратным знаком, разные счета, разница во времени не больше 2 минут, и обе ноги друг для друга
-- ближайшие и единственные. Остальные одиночные ноги не трогаются.
CREATE TEMP TABLE _m012_legs AS
SELECT id, account_id, amount_kgs, julianday(substr(ts, 1, 19)) AS jd FROM operations
WHERE type IN ('transfer', 'saving') AND deleted_at IS NULL AND transfer_group IS NULL AND is_fee = 0;

CREATE TEMP TABLE _m012_cand AS
SELECT a.id AS a, b.id AS b, abs(a.jd - b.jd) * 86400.0 AS gap
FROM _m012_legs a JOIN _m012_legs b
  ON a.amount_kgs < 0 AND b.amount_kgs = -a.amount_kgs AND b.account_id <> a.account_id
 AND abs(a.jd - b.jd) * 86400.0 <= 120;

CREATE TEMP TABLE _m012_pair AS
SELECT c.a, c.b FROM _m012_cand c
WHERE c.gap = (SELECT min(gap) FROM _m012_cand WHERE a = c.a)
  AND c.gap = (SELECT min(gap) FROM _m012_cand WHERE b = c.b)
  AND (SELECT count(*) FROM _m012_cand WHERE a = c.a AND gap = c.gap) = 1
  AND (SELECT count(*) FROM _m012_cand WHERE b = c.b AND gap = c.gap) = 1;

INSERT INTO audit_log (ts, actor, entity, entity_id, action, diff)
SELECT strftime('%Y-%m-%dT%H:%M:%S+06:00', 'now', '+6 hours'), 'migration', 'operations', id, 'update',
       json_object('transfer_group', json_array(NULL, g), 'm012', 1)
FROM (SELECT a AS id, 'pair:' || a AS g FROM _m012_pair
      UNION ALL SELECT b AS id, 'pair:' || a AS g FROM _m012_pair);

UPDATE operations
SET transfer_group = (SELECT 'pair:' || p.a FROM _m012_pair p WHERE p.a = operations.id OR p.b = operations.id),
    version = version + 1, updated_at = strftime('%Y-%m-%dT%H:%M:%S+06:00', 'now', '+6 hours')
WHERE id IN (SELECT a FROM _m012_pair UNION SELECT b FROM _m012_pair);

-- ---------------------------------------------------------------- T1-3: старое имя человека в названии записи
-- Ядро заводит запись с человеком под его именем; переименование раньше не меняло его в записях (и в их строках
-- комиссии). Старые имена — из audit_log правок людей.
CREATE TEMP TABLE _m012_names AS
SELECT entity_id AS person_id, json_extract(diff, '$.display_name[0]') AS old FROM audit_log
WHERE entity = 'people' AND json_extract(diff, '$.display_name[0]') IS NOT NULL;

CREATE TEMP TABLE _m012_merch AS
SELECT o.id, o.merchant AS old, p.display_name AS new FROM operations o JOIN people p ON p.id = o.person_id
WHERE o.merchant <> p.display_name
  AND o.merchant IN (SELECT n.old FROM _m012_names n WHERE n.person_id = o.person_id)
UNION
SELECT f.id, f.merchant, p.display_name FROM operations f
JOIN operations o ON o.id = f.parent_id AND f.is_fee = 1 JOIN people p ON p.id = o.person_id
WHERE f.merchant <> p.display_name
  AND f.merchant IN (SELECT n.old FROM _m012_names n WHERE n.person_id = o.person_id);

INSERT INTO audit_log (ts, actor, entity, entity_id, action, diff)
SELECT strftime('%Y-%m-%dT%H:%M:%S+06:00', 'now', '+6 hours'), 'migration', 'operations', id, 'update',
       json_object('merchant', json_array(old, new), 'm012', 1)
FROM _m012_merch;

UPDATE operations
SET merchant = (SELECT m.new FROM _m012_merch m WHERE m.id = operations.id),
    version = version + 1, updated_at = strftime('%Y-%m-%dT%H:%M:%S+06:00', 'now', '+6 hours')
WHERE id IN (SELECT id FROM _m012_merch);

-- ---------------------------------------------------------------- T4-4: ожидание держит удалённую операцию
-- «Пришло» отменили удалением операции, а связь осталась: ожидание висело на удалённой записи.
-- В audit_log — «unlinked_operation»: восстановление операции вернёт «пришло» (как в operations.delete).
INSERT INTO audit_log (ts, actor, entity, entity_id, action, diff)
SELECT strftime('%Y-%m-%dT%H:%M:%S+06:00', 'now', '+6 hours'), 'migration', 'expected_incomes', e.id, 'update',
       json_object('operation_id', json_array(e.operation_id, NULL), 'unlinked_operation', e.operation_id, 'm012', 1)
FROM expected_incomes e
WHERE e.status IN ('expected', 'cancelled') AND e.operation_id IS NOT NULL
  AND e.operation_id IN (SELECT id FROM operations WHERE deleted_at IS NOT NULL);

UPDATE expected_incomes
SET operation_id = NULL, version = version + 1,
    updated_at = strftime('%Y-%m-%dT%H:%M:%S+06:00', 'now', '+6 hours')
WHERE status IN ('expected', 'cancelled') AND operation_id IS NOT NULL
  AND operation_id IN (SELECT id FROM operations WHERE deleted_at IS NOT NULL);

DROP TABLE _m012_legs;
DROP TABLE _m012_cand;
DROP TABLE _m012_pair;
DROP TABLE _m012_names;
DROP TABLE _m012_merch;
