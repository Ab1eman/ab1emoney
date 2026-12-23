-- budget — схема базы SQLite, версия 5 (контракт C0 + миграции 002–005, 2026-12-01).
-- Смысл полей и формулы — docs/contract.md, раздел 4 «Модель данных» и раздел 6 «Расчёты».
--
-- Соглашения (действуют для ВСЕХ таблиц):
--   * Деньги — INTEGER в минорных единицах своей валюты: тыйыны для KGS (1 сом = 100),
--     центы для USD. Никаких REAL для денег.
--   * Курс — rate_e4: сколько сом за 1 единицу валюты × 10 000 (87,3 → 873000). Для KGS = 10000.
--   * Время — TEXT ISO 8601 с поясом Бишкека: '2026-11-28T19:00:44+06:00'. Дата — 'YYYY-MM-DD',
--     месяц — 'YYYY-MM'. Всё хранится и считается в UTC+6 (пояс в строке обязателен).
--   * Булевы — INTEGER 0/1.
--   * client_id — ключ идемпотентности создания (UUID с клиента, 'bot:…', 'imp:…', 'mig:…').
--     Повтор создания с тем же client_id не создаёт дубль (UNIQUE).
--   * version — номер версии для оптимистичной блокировки; растёт на 1 при каждом изменении.
--   * deleted_at — мягкое удаление; удалённые строки не участвуют в расчётах.
--   * Коды перечислений — латиница (см. CHECK); русские подписи отдаёт GET /api/v1/meta.
--
-- Применение: B1 копирует этот файл дословно в code/app/budget/sql/001_init.sql (миграция 1).
-- Дальше изменения — только новыми миграциями 002_*.sql с правкой этого файла и contract.md.

PRAGMA foreign_keys = ON;

-- ---------------------------------------------------------------- служебное
CREATE TABLE schema_migrations (
    version     INTEGER PRIMARY KEY,
    name        TEXT    NOT NULL,
    applied_at  TEXT    NOT NULL
);

CREATE TABLE settings (
    key         TEXT PRIMARY KEY,           -- см. contract.md §4.14 (список ключей)
    value       TEXT NOT NULL,              -- JSON
    updated_at  TEXT NOT NULL
);

-- Ответы на повторённые запросы (офлайн-очередь клиента, ретраи бота).
CREATE TABLE idempotency_keys (
    key           TEXT PRIMARY KEY,         -- заголовок Idempotency-Key или client_id тела
    method        TEXT NOT NULL,
    path          TEXT NOT NULL,
    request_hash  TEXT NOT NULL,            -- sha256 канонического JSON тела
    status_code   INTEGER NOT NULL,
    response      TEXT NOT NULL,            -- JSON ответа, который вернули в первый раз
    created_at    TEXT NOT NULL
);

CREATE TABLE audit_log (
    id         INTEGER PRIMARY KEY,
    ts         TEXT NOT NULL,
    actor      TEXT NOT NULL CHECK (actor IN ('web','miniapp','bot','import','migration','system')),
    entity     TEXT NOT NULL,               -- имя таблицы
    entity_id  INTEGER NOT NULL,
    action     TEXT NOT NULL CHECK (action IN ('create','update','delete','restore')),
    diff       TEXT,                        -- JSON {"поле": [было, стало]}
    user_id    INTEGER                      -- кто (core.users.id, миграция 009); NULL — система и записи до аккаунтов
);
CREATE INDEX ix_audit_entity ON audit_log(entity, entity_id);

-- ---------------------------------------------------------------- счета
CREATE TABLE accounts (
    id               INTEGER PRIMARY KEY,
    code             TEXT NOT NULL UNIQUE,  -- код пользователя: 'cash', 'card', …
    name             TEXT NOT NULL,         -- 'Банк А, карта *0000'
    kind             TEXT NOT NULL CHECK (kind IN ('debit_card','credit_card','bank','crypto','cash','savings')),
    currency         TEXT NOT NULL CHECK (currency IN ('KGS','USD')),
    credit_limit     INTEGER,               -- только credit_card: лимит (20000000 = 200 000 сом)
    transfer_fee_bp  INTEGER NOT NULL DEFAULT 0,  -- комиссия за перевод человеку, базисные пункты (300 = 3%)
    statement_label  TEXT,                  -- как счёт назван в выписке / фикстуре: 'Банк А, карта *0000'
    in_forecast      INTEGER NOT NULL DEFAULT 1,  -- учитывать остаток в «На руках»
    is_archived      INTEGER NOT NULL DEFAULT 0,
    sort             INTEGER NOT NULL DEFAULT 0,
    note             TEXT,
    created_at       TEXT NOT NULL,
    updated_at       TEXT NOT NULL,
    version          INTEGER NOT NULL DEFAULT 1,
    text_aliases     TEXT,                  -- JSON: «как называю в тексте» (миграция 007); NULL — не задавались
    CHECK (credit_limit IS NULL OR kind = 'credit_card')
);

-- Фактический остаток на момент времени (ввёл владелец / из выписки).
-- Остаток счёта на момент t = balance последнего снимка с ts <= t
--   + сумма amount операций счёта с снимок.ts < ts <= t (не удалённых).
-- У кредитки остаток отрицательный, когда деньги потрачены: −6502200 = использовано 65 022.
CREATE TABLE account_snapshots (
    id          INTEGER PRIMARY KEY,
    account_id  INTEGER NOT NULL REFERENCES accounts(id),
    ts          TEXT NOT NULL,
    balance     INTEGER NOT NULL,           -- в валюте счёта, минорные единицы, со знаком
    source      TEXT NOT NULL CHECK (source IN ('manual','statement','migration')),
    note        TEXT,
    created_at  TEXT NOT NULL
);
CREATE INDEX ix_snap_account_ts ON account_snapshots(account_id, ts);

-- ---------------------------------------------------------------- категории
CREATE TABLE category_groups (
    id           INTEGER PRIMARY KEY,
    code         TEXT NOT NULL UNIQUE,      -- 'food', 'partner', 'income' …
    name         TEXT NOT NULL,             -- 'Еда'
    kind         TEXT NOT NULL CHECK (kind IN ('expense','income')),
    in_avg       INTEGER NOT NULL DEFAULT 1,-- входит в «средние обычные траты» (§6.5)
    color        TEXT,                      -- '#RRGGBB' для графиков
    icon         TEXT,                      -- эмодзи или имя иконки
    sort         INTEGER NOT NULL DEFAULT 0,
    is_archived  INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE categories (
    id           INTEGER PRIMARY KEY,
    group_id     INTEGER NOT NULL REFERENCES category_groups(id),
    code         TEXT NOT NULL UNIQUE,      -- 'food.coffee'
    name         TEXT NOT NULL,             -- 'Кофе и перекусы'
    hint         TEXT,                      -- что сюда попадает
    in_avg       INTEGER,                   -- NULL = как у группы
    sort         INTEGER NOT NULL DEFAULT 0,
    is_archived  INTEGER NOT NULL DEFAULT 0,
    icon         TEXT                       -- свой значок (миграция 008); NULL/'' — значок группы
);

-- ---------------------------------------------------------------- люди
CREATE TABLE people (
    id            INTEGER PRIMARY KEY,
    client_id     TEXT UNIQUE,
    display_name  TEXT NOT NULL,            -- как владелец зовёт: 'Бакыт'
    full_name     TEXT,                     -- как в листе долгов: 'Асанов Бакыт'
    relation      TEXT NOT NULL DEFAULT 'other'
                  CHECK (relation IN ('friend','family','partner','colleague','other')),
    phone         TEXT,
    telegram      TEXT,                     -- @username, только для заметки; бот никому не пишет
    photo_path    TEXT,                     -- относительно DATA_DIR: 'photos/7-3f2a9c1b.jpg'
    notes         TEXT,
    is_archived   INTEGER NOT NULL DEFAULT 0,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL,
    version       INTEGER NOT NULL DEFAULT 1,
    in_forecast   INTEGER NOT NULL DEFAULT 0   -- 016: учитывать его долг в «На руках»
);

-- Как человек пишется в выписках и журнале: 'Бакыт Асанов', 'Бакыт А.'.
-- Обезличенные имена отправителя (ElQR, 'Иван И.', 'CASH IN …') сюда НЕ пишутся:
-- их список — настройка anonymous_counterparties.
CREATE TABLE person_aliases (
    id          INTEGER PRIMARY KEY,
    person_id   INTEGER NOT NULL REFERENCES people(id) ON DELETE CASCADE,
    alias       TEXT NOT NULL,              -- как в источнике
    alias_norm  TEXT NOT NULL,              -- нормализовано (§4.4): нижний регистр, ё→е, без пунктуации
    source      TEXT NOT NULL CHECK (source IN ('statement','sheet','manual','bot','learned')),
    created_at  TEXT NOT NULL,
    note        TEXT,                       -- пометка к алиасу (миграция 002)
    UNIQUE (alias_norm, person_id)
);
CREATE INDEX ix_alias_norm ON person_aliases(alias_norm);

-- ---------------------------------------------------------------- места (миграция 004)
-- Операции не переписываются: место определяется по правилам при чтении.
CREATE TABLE merchants (
    id           INTEGER PRIMARY KEY,
    name         TEXT NOT NULL,                -- как показывать
    note         TEXT,
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL,
    version      INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE merchant_aliases (
    id            INTEGER PRIMARY KEY,
    merchant_id   INTEGER NOT NULL REFERENCES merchants(id) ON DELETE CASCADE,
    pattern       TEXT NOT NULL,                -- как ввели
    pattern_norm  TEXT NOT NULL,                -- нижний регистр, ё→е, только буквы и цифры
    match         TEXT NOT NULL CHECK (match IN ('exact','word')),  -- всё название | с начала любого слова
    source        TEXT NOT NULL CHECK (source IN ('seed','manual')),
    created_at    TEXT NOT NULL,
    UNIQUE (pattern_norm, match)
);
CREATE INDEX ix_merchant_alias_owner ON merchant_aliases(merchant_id);

-- ---------------------------------------------------------------- ссылки должнику (миграция 005)
-- Сам токен в базе не хранится — только sha256.
CREATE TABLE share_links (
    id              INTEGER PRIMARY KEY,
    person_id       INTEGER NOT NULL REFERENCES people(id) ON DELETE CASCADE,
    token_hash      TEXT NOT NULL UNIQUE,
    note            TEXT,                       -- пометка владельца; должнику не показывается
    created_at      TEXT NOT NULL,
    expires_at      TEXT NOT NULL,
    revoked_at      TEXT,
    last_opened_at  TEXT,
    views           INTEGER NOT NULL DEFAULT 0,
    space_id        INTEGER REFERENCES shared_spaces(id)  -- ссылка соседу на раздел общих трат (миграция 014)
);
CREATE INDEX ix_share_person ON share_links(person_id);

-- ---------------------------------------------------------------- правила авторазметки
CREATE TABLE rules (
    id               INTEGER PRIMARY KEY,
    priority         INTEGER NOT NULL DEFAULT 100,  -- меньше = раньше; learned 10, override 20, classify 100
    field            TEXT NOT NULL CHECK (field IN ('counterparty','description','any')),
    pattern          TEXT NOT NULL,                 -- регулярное выражение Python (re.search, без флагов)
    account_id       INTEGER REFERENCES accounts(id),
    direction        TEXT NOT NULL DEFAULT 'any' CHECK (direction IN ('in','out','any')),
    amount_min       INTEGER,                       -- по модулю, тыйыны
    amount_max       INTEGER,
    ts_from          TEXT,                          -- окно времени (ручные правки из overrides.json)
    ts_to            TEXT,
    set_type         TEXT CHECK (set_type IN ('expense','income','transfer','loan_out','loan_back',
                                              'my_debt','for_other','inflow','saving')),
    set_category_id  INTEGER REFERENCES categories(id),
    set_person_id    INTEGER REFERENCES people(id),
    set_comment      TEXT,
    origin           TEXT NOT NULL CHECK (origin IN ('classify','override','learned','manual')),
    hits             INTEGER NOT NULL DEFAULT 0,
    last_hit_at      TEXT,
    active           INTEGER NOT NULL DEFAULT 1,
    created_at       TEXT NOT NULL,
    updated_at       TEXT NOT NULL
);

-- ---------------------------------------------------------------- импорт выписок
CREATE TABLE imports (
    id               INTEGER PRIMARY KEY,
    file_name        TEXT NOT NULL,
    file_sha256      TEXT NOT NULL,
    stored_path      TEXT,                  -- копия файла: 'imports/2026-12-01_mbank.xls'
    parser           TEXT NOT NULL CHECK (parser IN ('simbank_pdf','mbank_xls')),
    account_id       INTEGER NOT NULL REFERENCES accounts(id),
    period_from      TEXT,                  -- дата первой строки
    period_to        TEXT,
    rows_total       INTEGER NOT NULL DEFAULT 0,
    rows_new         INTEGER NOT NULL DEFAULT 0,
    rows_merged      INTEGER NOT NULL DEFAULT 0,   -- склеены с ручными записями
    rows_duplicate   INTEGER NOT NULL DEFAULT 0,   -- уже были (повторный импорт)
    questions_open   INTEGER NOT NULL DEFAULT 0,
    status           TEXT NOT NULL CHECK (status IN ('parsed','committed','discarded','rolled_back')),
    created_at       TEXT NOT NULL,
    committed_at     TEXT,
    UNIQUE (file_sha256, account_id)
);

CREATE TABLE statement_lines (
    id            INTEGER PRIMARY KEY,
    import_id     INTEGER NOT NULL REFERENCES imports(id),
    account_id    INTEGER NOT NULL REFERENCES accounts(id),
    line_key      TEXT NOT NULL UNIQUE,     -- §8.3: счёт|время|сумма|sha1(описания)[:8]|порядковый
    ts            TEXT NOT NULL,
    amount        INTEGER NOT NULL,         -- со знаком, валюта счёта
    fee           INTEGER NOT NULL DEFAULT 0,  -- комиссия банка из выписки (>= 0)
    counterparty  TEXT,                     -- «Детали»/«Получатель», очищенное (поле name фикстуры)
    description   TEXT,                     -- сырое описание
    raw           TEXT,                     -- JSON сырой строки
    decision      TEXT NOT NULL CHECK (decision IN ('new','merge','duplicate','skip')),
    operation_id  INTEGER REFERENCES operations(id),
    question      TEXT,                     -- JSON вопроса владельцу, если есть (§8.4)
    answered_at   TEXT
);
CREATE INDEX ix_stl_import ON statement_lines(import_id);

-- ---------------------------------------------------------------- операции
CREATE TABLE operations (
    id                 INTEGER PRIMARY KEY,
    client_id          TEXT NOT NULL UNIQUE,
    ts                 TEXT NOT NULL,
    day                TEXT GENERATED ALWAYS AS (substr(ts, 1, 10)) STORED,
    month              TEXT GENERATED ALWAYS AS (substr(ts, 1, 7)) STORED,
    account_id         INTEGER NOT NULL REFERENCES accounts(id),
    amount             INTEGER NOT NULL CHECK (amount <> 0),  -- со знаком: − ушло со счёта, + пришло
    currency           TEXT NOT NULL CHECK (currency IN ('KGS','USD')),  -- = валюта счёта
    rate_e4            INTEGER NOT NULL DEFAULT 10000,        -- курс на дату операции
    amount_kgs         INTEGER NOT NULL,                      -- round(amount * rate_e4 / 10000), со знаком
    type               TEXT NOT NULL CHECK (type IN ('expense','income','transfer','loan_out','loan_back',
                                                     'my_debt','for_other','inflow','saving','found')),
    category_id        INTEGER REFERENCES categories(id),
    person_id          INTEGER REFERENCES people(id),
    merchant           TEXT,                -- кто/где, человеческим языком: 'Куликовский', 'Бакыт Асанов'
    comment            TEXT,
    parent_id          INTEGER REFERENCES operations(id),     -- строка комиссии → основная операция
    is_fee             INTEGER NOT NULL DEFAULT 0,            -- 1 = это строка комиссии 3%
    transfer_group     TEXT,                -- общий ключ двух ног перевода между своими
    one_off            INTEGER NOT NULL DEFAULT 0,            -- разовая трата: не входит в средние (§6.5)
    source             TEXT NOT NULL CHECK (source IN ('manual','import','bot','template','migration')),
    import_id          INTEGER REFERENCES imports(id),
    statement_line_id  INTEGER REFERENCES statement_lines(id),
    rule_id            INTEGER REFERENCES rules(id),          -- каким правилом размечена
    debt_event_id      INTEGER REFERENCES debt_events(id),    -- деньги этой записи долга (займ двумя переводами → 2 операции)
    status             TEXT NOT NULL DEFAULT 'ok' CHECK (status IN ('ok','review')),
    question           TEXT,                -- что непонятно (для status='review')
    created_at         TEXT NOT NULL,
    updated_at         TEXT NOT NULL,
    deleted_at         TEXT,
    version            INTEGER NOT NULL DEFAULT 1,
    -- миграция 003: сумма в той валюте, в какой её ввели, если это не валюта счёта
    orig_amount        INTEGER,
    orig_currency      TEXT CHECK (orig_currency IN ('KGS','USD')),
    orig_rate_e4       INTEGER,             -- курс пересчёта: сом за $ × 10 000
    CHECK (category_id IS NOT NULL OR type NOT IN ('expense','income') OR status = 'review'),
    CHECK (person_id IS NOT NULL OR type NOT IN ('loan_out','loan_back') OR status = 'review'),
    CHECK (type <> 'loan_out' OR amount < 0),
    CHECK (type <> 'loan_back' OR amount > 0),
    CHECK (is_fee = 0 OR (parent_id IS NOT NULL AND type = 'expense'))
);
CREATE INDEX ix_ops_month ON operations(month) WHERE deleted_at IS NULL;
CREATE INDEX ix_ops_account_ts ON operations(account_id, ts);
CREATE INDEX ix_ops_person ON operations(person_id);
CREATE INDEX ix_ops_debt_event ON operations(debt_event_id);
CREATE INDEX ix_ops_category ON operations(category_id);
CREATE INDEX ix_ops_updated ON operations(updated_at);
CREATE UNIQUE INDEX ux_ops_statement_line ON operations(statement_line_id) WHERE statement_line_id IS NOT NULL;

-- ---------------------------------------------------------------- долги
-- Единственный источник правды о долгах. Сальдо = Σ lent − Σ repaid (мне должны),
-- Σ borrowed − Σ repaid_by_me (я должен). Операции — только деньги на счетах; связь через operation_id.
CREATE TABLE debt_events (
    id            INTEGER PRIMARY KEY,
    client_id     TEXT NOT NULL UNIQUE,     -- 'sheet:<sha1>' для строк листа (§7.3)
    person_id     INTEGER NOT NULL REFERENCES people(id),
    kind          TEXT NOT NULL CHECK (kind IN ('lent','repaid','borrowed','repaid_by_me','forgiven')),
    -- 'forgiven' — простил / списал: долг уменьшается, но это не возврат денег
    date          TEXT NOT NULL,            -- 'YYYY-MM-DD' (как в журнале)
    amount        INTEGER NOT NULL CHECK (amount > 0),  -- KGS, тыйыны
    includes_fee  INTEGER NOT NULL DEFAULT 0,  -- 1 = в сумму долга включены 3% кредитки
    -- Деньги события — операции с operations.debt_event_id = id (0, 1 или 2 операции:
    -- наличные / давние записи листа идут без операции).
    comment       TEXT,
    source        TEXT NOT NULL CHECK (source IN ('sheet','manual','bot','import','migration')),
    sheet_row     INTEGER,                  -- строка листа «Долги и возвраты», для сверки
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL,
    deleted_at    TEXT,
    version       INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX ix_debt_person_date ON debt_events(person_id, date);

-- Обещание вернуть: «вернёт с зарплатой ~5-го».
CREATE TABLE promises (
    id                   INTEGER PRIMARY KEY,
    client_id            TEXT UNIQUE,
    person_id            INTEGER NOT NULL REFERENCES people(id),
    amount               INTEGER,           -- NULL = весь текущий долг
    due_from             TEXT,              -- окно ожидания 'YYYY-MM-DD'
    due_to               TEXT,
    trigger              TEXT NOT NULL DEFAULT 'date'
                         CHECK (trigger IN ('date','with_income','own_salary','soon')),
    expected_income_id   INTEGER REFERENCES expected_incomes(id),  -- trigger='with_income'
    text                 TEXT,              -- слова владельца: 'вернёт с зарплатой ~5-го'
    include_in_forecast  INTEGER NOT NULL DEFAULT 1,
    status               TEXT NOT NULL DEFAULT 'open'
                         CHECK (status IN ('open','kept','partial','broken','cancelled')),
    created_at           TEXT NOT NULL,
    closed_at            TEXT,
    version              INTEGER NOT NULL DEFAULT 1
);

-- ---------------------------------------------------------------- план: обязательные, доходы, покупки
CREATE TABLE obligations (
    id              INTEGER PRIMARY KEY,
    title           TEXT NOT NULL,          -- 'Claude Max'
    kind            TEXT NOT NULL CHECK (kind IN ('monthly','yearly','once')),
    amount          INTEGER,                -- NULL = сумма неизвестна (предупреждение в прогнозе)
    currency        TEXT NOT NULL CHECK (currency IN ('KGS','USD')),
    day_of_month    INTEGER CHECK (day_of_month BETWEEN 1 AND 31),
    month_of_year   INTEGER CHECK (month_of_year BETWEEN 1 AND 12),  -- для yearly
    due_date        TEXT,                   -- для once
    category_id     INTEGER REFERENCES categories(id),
    account_id      INTEGER REFERENCES accounts(id),
    match_pattern   TEXT,                   -- regex по merchant для отметки «оплачено»
    mandatory       INTEGER NOT NULL DEFAULT 1,
    active_from     TEXT,
    active_to       TEXT,
    note            TEXT,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL,
    version         INTEGER NOT NULL DEFAULT 1,
    include_in_forecast INTEGER NOT NULL DEFAULT 1  -- учитывать в «На руках» (миграция 002)
);

-- Факт оплаты обязательного платежа за период (ставит ядро по match_pattern или владелец).
CREATE TABLE obligation_payments (
    obligation_id  INTEGER NOT NULL REFERENCES obligations(id),
    period         TEXT NOT NULL,           -- 'YYYY-MM' (для yearly — месяц оплаты)
    status         TEXT NOT NULL CHECK (status IN ('paid','skipped')),
    operation_id   INTEGER REFERENCES operations(id),
    PRIMARY KEY (obligation_id, period)
);

-- Повторяющийся источник дохода: из него ядро создаёт ожидания на каждый месяц.
CREATE TABLE income_plans (
    id           INTEGER PRIMARY KEY,
    source       TEXT NOT NULL,             -- хвост кода категории дохода: 'salary', 'micro', свои
    title        TEXT NOT NULL,             -- 'Работа 1 — зарплата'
    amount       INTEGER,
    currency     TEXT NOT NULL CHECK (currency IN ('KGS','USD')),
    day_from     INTEGER CHECK (day_from BETWEEN 1 AND 31),
    day_to       INTEGER CHECK (day_to BETWEEN 1 AND 31),
    recurrence   TEXT NOT NULL CHECK (recurrence IN ('monthly','once')),
    category_id  INTEGER REFERENCES categories(id),
    account_id   INTEGER REFERENCES accounts(id),  -- куда приходит (например, долларовый счёт)
    active       INTEGER NOT NULL DEFAULT 1,
    note         TEXT
);

CREATE TABLE expected_incomes (
    id                   INTEGER PRIMARY KEY,
    client_id            TEXT UNIQUE,       -- 'plan:<plan_id>:<YYYY-MM>' для созданных из плана
    plan_id              INTEGER REFERENCES income_plans(id),
    source               TEXT NOT NULL,
    title                TEXT NOT NULL,
    amount               INTEGER NOT NULL,
    currency             TEXT NOT NULL CHECK (currency IN ('KGS','USD')),
    window_from          TEXT NOT NULL,     -- 'YYYY-MM-DD'
    window_to            TEXT NOT NULL,
    account_id           INTEGER REFERENCES accounts(id),
    status               TEXT NOT NULL DEFAULT 'expected' CHECK (status IN ('expected','received','cancelled')),
    operation_id         INTEGER REFERENCES operations(id),  -- когда пришло
    include_in_forecast  INTEGER NOT NULL DEFAULT 1,
    note                 TEXT,
    created_at           TEXT NOT NULL,
    updated_at           TEXT NOT NULL,
    version              INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX ix_expinc_window ON expected_incomes(window_from);

CREATE TABLE planned_purchases (
    id                   INTEGER PRIMARY KEY,
    client_id            TEXT UNIQUE,
    title                TEXT NOT NULL,     -- 'Ноутбук в подарок'
    amount               INTEGER,           -- NULL = сумма пока неизвестна
    currency             TEXT NOT NULL DEFAULT 'KGS' CHECK (currency IN ('KGS','USD')),
    target_month         TEXT,              -- 'YYYY-MM' или NULL = когда-нибудь
    category_id          INTEGER REFERENCES categories(id),
    person_id            INTEGER REFERENCES people(id),
    include_in_forecast  INTEGER NOT NULL DEFAULT 1,
    status               TEXT NOT NULL DEFAULT 'planned' CHECK (status IN ('planned','bought','dropped')),
    operation_id         INTEGER REFERENCES operations(id),
    note                 TEXT,
    created_at           TEXT NOT NULL,
    updated_at           TEXT NOT NULL,
    version              INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE limits (
    id           INTEGER PRIMARY KEY,
    group_id     INTEGER REFERENCES category_groups(id),
    category_id  INTEGER REFERENCES categories(id),
    month        TEXT,                      -- NULL = каждый месяц; 'YYYY-MM' = только этот
    amount       INTEGER NOT NULL CHECK (amount > 0),
    warn_pct     INTEGER NOT NULL DEFAULT 80 CHECK (warn_pct BETWEEN 1 AND 100),
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL,
    CHECK ((group_id IS NULL) <> (category_id IS NULL))
);

-- «Отложил» по месяцам: ввод владельца для «можно тратить» (§6.4).
CREATE TABLE month_plans (
    month         TEXT PRIMARY KEY,         -- 'YYYY-MM'
    saved_amount  INTEGER NOT NULL DEFAULT 0,  -- KGS, тыйыны
    note          TEXT,
    updated_at    TEXT NOT NULL
);

-- ---------------------------------------------------------------- быстрый ввод
CREATE TABLE templates (
    id            INTEGER PRIMARY KEY,
    title         TEXT NOT NULL,            -- 'Куликовский 290'
    type          TEXT NOT NULL CHECK (type IN ('expense','income','transfer','loan_out','loan_back',
                                                'my_debt','for_other','inflow','saving')),
    amount        INTEGER,                  -- NULL = спросить сумму
    currency      TEXT NOT NULL DEFAULT 'KGS' CHECK (currency IN ('KGS','USD')),
    account_id    INTEGER REFERENCES accounts(id),   -- NULL = счёт по умолчанию
    category_id   INTEGER REFERENCES categories(id),
    person_id     INTEGER REFERENCES people(id),
    merchant      TEXT,
    comment       TEXT,
    sort          INTEGER NOT NULL DEFAULT 0,
    use_count     INTEGER NOT NULL DEFAULT 0,
    last_used_at  TEXT,
    is_archived   INTEGER NOT NULL DEFAULT 0,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);

-- ---------------------------------------------------------------- курсы
-- Авто (НБКР, daily.xml) и ручной. Действующий курс на дату D — §6.8:
-- активный ручной с date <= D, иначе НБКР с наибольшей date <= D.
CREATE TABLE rates (
    id          INTEGER PRIMARY KEY,
    date        TEXT NOT NULL,
    currency    TEXT NOT NULL CHECK (currency IN ('USD')),
    rate_e4     INTEGER NOT NULL CHECK (rate_e4 > 0),
    source      TEXT NOT NULL CHECK (source IN ('nbkr','manual')),
    active      INTEGER NOT NULL DEFAULT 1,  -- ручной можно выключить, не удаляя
    fetched_at  TEXT NOT NULL,
    UNIQUE (date, currency, source)
);

-- ---------------------------------------------------------------- бот
CREATE TABLE bot_drafts (
    id            INTEGER PRIMARY KEY,
    chat_id       INTEGER NOT NULL,
    message_id    INTEGER,                  -- сообщение бота с кнопками
    text          TEXT NOT NULL,            -- что написал владелец
    parsed        TEXT NOT NULL,            -- JSON QuickDraft (§5.6)
    status        TEXT NOT NULL CHECK (status IN ('pending','confirmed','cancelled','expired')),
    operation_id  INTEGER REFERENCES operations(id),
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);

-- ---------------------------------------------------------------- представления (только чтение)
-- Сальдо долгов по людям (§6.3).
-- С кем есть общий раздел (§4.27), взаимные долги свёрнуты в одну сумму.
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

-- Живые операции с группой и категорией (для отчётов).
CREATE VIEW v_ops AS
SELECT o.*, c.code AS category_code, c.name AS category_name,
       g.code AS group_code, g.name AS group_name, g.kind AS group_kind,
       COALESCE(c.in_avg, g.in_avg, 1) AS cat_in_avg
FROM operations o
LEFT JOIN categories c ON c.id = o.category_id
LEFT JOIN category_groups g ON g.id = c.group_id
WHERE o.deleted_at IS NULL;

-- Реальные расходы по месяцам, тыйыны, положительное число (§6.1).
CREATE VIEW v_real_expenses_month AS
SELECT month, -SUM(amount_kgs) AS real_expenses,
       -SUM(CASE WHEN group_code = 'partner' THEN amount_kgs ELSE 0 END) AS partner_net
FROM v_ops
WHERE type = 'expense'
GROUP BY month;

-- ---------------------------------------------------------------- цели накоплений (миграция 010, волна 6)
CREATE TABLE goals (
    id                   INTEGER PRIMARY KEY,
    client_id            TEXT UNIQUE,
    title                TEXT NOT NULL,
    amount               INTEGER NOT NULL CHECK (amount > 0),
    due_date             TEXT,                      -- 'YYYY-MM-DD' или NULL = без срока
    account_id           INTEGER REFERENCES accounts(id),
    source               TEXT NOT NULL DEFAULT 'savings' CHECK (source IN ('savings','balance')),
    start_date           TEXT NOT NULL,             -- с какого дня считаются «Отложил»
    status               TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','done','dropped')),
    include_in_forecast  INTEGER NOT NULL DEFAULT 0,
    note                 TEXT,
    created_at           TEXT NOT NULL,
    updated_at           TEXT NOT NULL,
    version              INTEGER NOT NULL DEFAULT 1,
    CHECK (source = 'savings' OR account_id IS NOT NULL)
);

-- ---------------------------------------------------------------- план по группам (миграция 011, волна 6)
CREATE TABLE group_plans (
    month       TEXT NOT NULL,                       -- 'YYYY-MM'
    group_id    INTEGER NOT NULL REFERENCES category_groups(id) ON DELETE CASCADE,
    amount      INTEGER NOT NULL CHECK (amount >= 0),
    updated_at  TEXT NOT NULL,
    PRIMARY KEY (month, group_id)
);

-- ---------------------------------------------------------------- общие траты с соседом (миграция 014)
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
