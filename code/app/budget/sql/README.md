Миграции SQL (B1).

001_init.sql — копия docs/schema.sql дословно. Дальше — 002_*.sql, 003_*.sql …;
каждая новая миграция = правка docs/schema.sql и docs/contract.md (через мозга).

01.12.2026, до первого запуска приложения, в 001 добавлен вид долга `forgiven` (CHECK и v_person_debt):
рабочей базы тогда ещё не было. После запуска 001 не менять — только новые миграции.

016_people_forecast.sql (24.12.2026): people.in_forecast — учитывать долг человека в «На руках».

015_pay_claims.sql (24.12.2026): pay_claims — «Я перевёл» со страницы должника, ждёт ответа владельца.

005_share_links.sql (01.12.2026): share_links — ссылки должнику (в базе только хеш токена).

004_merchants.sql (01.12.2026): merchants, merchant_aliases — объединение написаний мест.

003_usd.sql (01.12.2026): operations.orig_amount, orig_currency, orig_rate_e4 — траты в долларах.

002_wave4.sql (01.12.2026): тип операции `found` (таблица operations пересобрана),
obligations.include_in_forecast, person_aliases.note. docs/schema.sql = итог всех миграций
(проверяет tests/core/test_wave4.py). Строка «-- budget:foreign_keys=off» в миграции, которая
пересобирает таблицу: ключи выключаются на время и проверяются перед COMMIT. Перед сменой схемы
базы с данными приложение само кладёт копию в DATA_DIR/backups/before-schema-v*.sqlite.
