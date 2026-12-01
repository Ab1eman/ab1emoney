-- Группа расходов «про одного человека»: у прежней установки её код был личным. Теперь он «partner».
-- Меняются только коды: названия, записи и ссылки на категории (они по номерам) остаются как есть.
-- Такую группу узнаём по устройству, а не по имени: в ней есть обе категории «<код>.rent» и «<код>.other»,
-- а в настройке group_people записано, о ком она. В пустой или новой базе ничего не меняется.

CREATE TEMP TABLE legacy_group AS
SELECT g.id AS id, g.code AS code FROM category_groups g
WHERE g.kind = 'expense' AND g.code <> 'partner'
  AND NOT EXISTS (SELECT 1 FROM category_groups x WHERE x.code = 'partner')
  AND EXISTS (SELECT 1 FROM categories c WHERE c.group_id = g.id AND c.code = g.code || '.rent')
  AND EXISTS (SELECT 1 FROM categories c WHERE c.group_id = g.id AND c.code = g.code || '.other')
ORDER BY EXISTS (SELECT 1 FROM settings s, json_each(s.value) j
                 WHERE s.key = 'group_people' AND j.key = g.code) DESC, g.id
LIMIT 1;

UPDATE settings SET value = replace(value, '"' || (SELECT code FROM legacy_group) || '":', '"partner":')
WHERE key = 'group_people' AND EXISTS (SELECT 1 FROM legacy_group);

UPDATE categories
SET code = 'partner' || substr(code, (SELECT length(code) + 1 FROM legacy_group))
WHERE group_id = (SELECT id FROM legacy_group)
  AND instr(code, (SELECT code || '.' FROM legacy_group)) = 1;

UPDATE category_groups SET code = 'partner' WHERE id = (SELECT id FROM legacy_group);

DROP TABLE legacy_group;

DROP VIEW v_real_expenses_month;

-- Реальные расходы по месяцам, тыйыны, положительное число (§6.1).
CREATE VIEW v_real_expenses_month AS
SELECT month, -SUM(amount_kgs) AS real_expenses,
       -SUM(CASE WHEN group_code = 'partner' THEN amount_kgs ELSE 0 END) AS partner_net
FROM v_ops
WHERE type = 'expense'
GROUP BY month;
