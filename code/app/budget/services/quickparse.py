"""Разбор свободного текста в черновики операций (contract.md §5.6). Ничего не записывает.

Общий для строки ввода в вебе и Телеграм-бота.
"""
from __future__ import annotations

import re
import sqlite3
from decimal import Decimal

from budget import personal, timeutil
from budget.importer.accounts import card_tails, in_order
from budget.services import accounts, categories, common, debts, operations, people, settings

NUMBER = r"\d{1,3}(?:[  ]\d{3})+(?:[.,]\d{1,2})?|\d+(?:[.,]\d{1,2})?"
AMOUNT_RE = re.compile(
    rf"(?<![\w.,])(?P<pre>\$\s?)?(?P<num>{NUMBER})(?:\s?(?P<mult>тысяч[аи]?|тыс\.?|к|k))?(?![\w])"
    r"(?:\s?(?P<post>\$|usd|долл(?:ар(?:а|ов)?)?|бакс(?:а|ов)?|сом(?:а|ов)?|с)(?![\w]))?", re.IGNORECASE)
USD_MARKS = ("$", "usd", "долл", "бакс")
PREPOSITIONS = ("с", "со", "из", "на", "в", "по")

TAKE_RE = re.compile(r"\b(?:взял[аи]?|занял[аи]?)\s+(?:в\s+долг\s+)?у\b|\bвзял[аи]?\s+в\s+долг\b")
LEND_RE = re.compile(r"\b(?:дал[аи]?|одолжил[аи]?|занял[аи]?|скинул[аи]?\s+в\s+долг|перевел[аи]?\s+в\s+долг)\b")
RETURN_RE = re.compile(r"\b(?:вернул[аи]?|отдал[аи]?|скинул[аи]?\s+долг|возврат)\b")
SAVE_RE = re.compile(r"\b(?:отложил[аи]?|отложить|в\s+копилку)\b")
FOUND_RE = re.compile(r"\b(?:нашел|нашла|нашлось|нашлись|найдено|найден[ыа]?|корректировк[аиу])\b")
INCOME_WORDS = r"зп|зарплат[аыу]|аванс|пришл[оаи]|получил[аи]?|доход"
SALARY_RE = r"\bзп\b|зарплат|аванс"
VERB_WORDS = re.compile(r"^(?:взял[аи]?|занял[аи]?|дал[аи]?|одолжил[аи]?|скинул[аи]?|перевел[аи]?|вернул[аи]?|"
                        r"отдал[аи]?|отложил[аи]?|отложить|долг|возврат|получил[аи]?|пришл[оаи]|"
                        r"нашел|нашла|нашлось|нашлись|найдено|найден[ыа]?|корректировк[аиу])$")
INCOME_BY_WORD = (          # общие слова; свои источники дохода — в personal.json, раздел income
    (r"микро", "income.micro"),
    (r"от\s+(?:семьи|родителей|мамы|папы)", "income.family"),
    (r"процент", "income.interest"),
)
# слово (начало слова) → категория расхода
KEYWORDS = (
    (r"кофе|куликов|капучино|латте|перекус|снек|вендинг|capito", "food.coffee"),
    (r"обед|ужин|завтрак|кафе|столов|ресторан|доставк|шаурм|бургер|пицц|суши|вок|еда\b|еду\b|поесть", "food.cafe"),
    (r"продукт|магазин|супермаркет|гипермаркет|глобус|globus|spar|азия\b", "food.groceries"),
    (r"автобус|тулпар|маршрутк|проезд", "transport.bus"),
    (r"такси|яндекс\s*go|yandex|парковк", "transport.taxi"),
    (r"аптек|лекарств|таблетк", "health.pharmacy"),
    (r"врач|клиник|медцентр|анализ|стоматолог|зубн|больниц", "health.doctors"),
    (r"стриж|барбер|парикмах", "health.care"),
    (r"связь|мобильн|баланс|интернет|симк", "comm.mobile"),
    (r"claude|клод|anthropic", "subs.claude"),
    (r"dota|дота", "subs.dota"),
    (r"google|гугл", "subs.google"),
    (r"подписк|домен|хостинг|hetzner|cloudflare", "subs.other"),
    (r"steam|стим|игр[аыу]", "fun.games"),
    (r"клуб|cyber|кибер|esc\b", "fun.club"),
    (r"кино|развлеч|боулинг", "fun.other"),
    (r"одежд|кроссовк|обув|футболк|куртк|парфюм|духи", "shop.clothes"),
    (r"техник|телефон|ноутбук|наушник|заряд", "shop.tech"),
    (r"wildberries|вайлдберриз|taobao|таобао|озон|покупк", "shop.other"),
    (r"квартир|аренд", "partner.rent"),
    (r"родител|домой|дом\b|детям|семь", "family.parents"),
    (r"налог|патент|полис", "gov.ip_tax"),
    (r"госуслуг|штраф|справк", "gov.other"),
    (r"курс[ыа]?\b|обучени|учеб", "edu.courses"),
    (r"билет|авиа|самолет|поездк|отель", "travel.trips"),
    (r"наличк|снял\b|банкомат", "other.cash"),
)
NAME_SKIP = {"уулу", "кызы", "пи"}
RELATIVES = ((r"^(?:пап|отц|отец)", "Отец"), (r"^(?:мам|мать|матер)", "Мать"))
SPLIT_RE = re.compile(r"[;\n]+")
COMMA_RE = re.compile(r"(?<!\d),|,(?!\d)")        # «12,5» — дробь, а не две записи
# число с таким продолжением — не сумма новой записи: «вернёт 5 числа», «на 2 дня», «3 шт»
NOT_A_SUM_AFTER = re.compile(
    r"\s*(?:-?(?:го|ого|е|ое)\b|числа?\b|(?:январ|феврал|апрел|июн|июл|сентябр|октябр|ноябр|декабр)[яьюе]\b|"
    r"(?:марта?|ма[йя]|августа?)\b|час(?:а|ов)?\b|мин(?:ут[аы]?)?\b|шт(?:ук[аи]?)?\b|кг\b|раза?\b|"
    r"(?:день|дня|дней)\b|недел[юиья]\w*|месяц(?:а|ев)?\b|мес\b|года?\b|лет\b|чел(?:овека?)?\b|%|[.:/]\d)")


def _low(text: str) -> str:
    return text.lower().replace("ё", "е")


class _Income:
    """Слова про доходы: общие плюс свои из personal.json (income: trigger, words, salary_category, choices)."""

    def __init__(self) -> None:
        own = personal.section("income")
        self.own = tuple((pattern, code) for pattern, code in own.get("words") or ())
        self.salary_code = own.get("salary_category") or "income.salary"
        self.choices = (*(own.get("choices") or ()), "income.salary", "income.micro", "income.other")
        extra = f"|{own['trigger']}" if own.get("trigger") else ""
        self.trigger = re.compile(rf"\b(?:{INCOME_WORDS}{extra})\b")
        self.by_word = (*self.own, *INCOME_BY_WORD, (SALARY_RE, self.salary_code))

    def names_employer(self, text: str) -> bool:
        """Сказано, чья зарплата: тогда «зп» не требует уточнения."""
        return any(re.search(p, text) for p, code in self.own if code == self.salary_code)


def word_forms(word: str) -> tuple[str, ...]:
    """Падежные формы русского слова по общему правилу: достаточно записать «копилка», «копилкой» узнается само."""
    if len(word) < 3 or not re.fullmatch(r"[а-я]+", word):
        return ()
    if word.endswith("ая"):
        return tuple(word[:-2] + end for end in ("ой", "ую", "ые", "ых", "ыми", "ою"))
    if word.endswith("ые"):
        return tuple(word[:-2] + end for end in ("ых", "ыми", "ым"))
    if word.endswith("а"):
        return tuple(word[:-1] + end for end in ("ы", "и", "у", "ой", "е", "ою"))
    if word[-1] in "бвгджзклмнпрстфхцчшщ":
        return tuple(word + end for end in ("а", "у", "ом", "е"))
    return ()


def account_words(conn: sqlite3.Connection) -> dict[str, str]:
    """слово → код счёта. Всё из счетов пользователя: «как называю в тексте», название из одного слова и
    хвост карты «*1234». Сначала точные слова, потом падежные формы; общее слово достаётся первому счёту."""
    rows = in_order(common.rows(conn, "SELECT * FROM accounts"))
    exact: list[tuple[str, str]] = []
    names: list[tuple[str, str]] = []
    for a in rows:
        exact += [(word, a["code"]) for word in accounts.read_aliases(a)]
    for a in rows:
        name = _low(a["name"]).strip()
        if re.fullmatch(r"[^\W\d_]{3,}", name):        # счёт из одного слова называют по имени
            names.append((name, a["code"]))
        names += [(tail, a["code"]) for tail in card_tails(a)]
    words: dict[str, str] = {}
    for word, code in (*exact, *names):
        words.setdefault(word, code)
    for word, code in (*exact, *names):
        for form in word_forms(word):
            words.setdefault(form, code)
    return words


def _amount(chunk: str, aliases: dict[str, str]) -> tuple[int | None, str | None, str]:
    """→ (сумма в минорных единицах, 'USD'/'KGS'/None, текст без суммы). Номера карт суммой не считаются."""
    matches = list(AMOUNT_RE.finditer(chunk))
    plain = [m for m in matches
             if not (len(m["num"]) == 4 and m["num"] in aliases and not (m["pre"] or m["post"] or m["mult"]))]
    if not plain:
        return None, None, chunk
    m = plain[0]
    value = Decimal(m["num"].replace(" ", "").replace(" ", "").replace(",", "."))
    if m["mult"]:
        value *= 1000
    mark = _low(m["post"] or "")
    currency = None
    if m["pre"] or any(mark.startswith(x) for x in USD_MARKS):
        currency = "USD"
    elif mark:
        currency = "KGS"
    start, end = m.start(), m.end()
    if mark == "с" and aliases and _low(chunk[end:]).lstrip().startswith(tuple(aliases)):
        end = m.end("mult") if m["mult"] else m.end("num")  # «500 с копилки»: «с» — предлог, а не «сом»
        currency = None
    return int(value * 100), currency, (chunk[:start] + " " + chunk[end:]).strip()


def _starts_entry(piece: str, aliases: dict[str, str]) -> bool:
    """Есть ли в куске своя сумма. Хвост карты, дата, время, «2 дня» и числа меньше 10 без валюты — не сумма."""
    low = _low(piece)
    for m in AMOUNT_RE.finditer(low):
        marked = m["pre"] or m["post"] or m["mult"]
        if not marked and (m["num"] in aliases or NOT_A_SUM_AFTER.match(low, m.end("num"))
                           or low[:m.start()].endswith((":", "/"))):
            continue
        if marked or Decimal(re.sub(r"\s", "", m["num"]).replace(",", ".")) >= 10:
            return True
    return False


def split_by_commas(chunk: str, aliases: dict[str, str]) -> list[str]:
    """«350 кофе, 17 автобус» — две записи. Делим только там, где за запятой идёт ещё одна сумма: иначе
    вторая запись молча пропадала бы. Куски без суммы остаются при соседе («дал 3000, вернёт в пятницу»)."""
    pieces = [p.strip() for p in COMMA_RE.split(chunk) if p.strip()]
    entries: list[list[str]] = []
    current: list[str] = []
    waiting: list[str] = []                 # куски без суммы после уже найденной
    counted = False
    for piece in pieces:
        if not _starts_entry(piece, aliases):
            (waiting if counted else current).append(piece)
            continue
        if counted:
            bare = not re.search(r"[^\W\d_]{2,}", _amount(piece, aliases)[2])
            if bare and waiting:            # «кофе 350, такси, 200»: слово относится к следующей сумме
                entries.append(current)
                current = [*waiting, piece]
            else:
                entries.append(current + waiting)
                current = [piece]
            waiting = []
        else:
            current.append(piece)
            counted = True
    entries.append(current + waiting)
    return [", ".join(e) for e in entries] if len(entries) > 1 else [chunk]


def _words(text: str) -> list[str]:
    return [w for w in re.split(r"\s+", text) if w]


def _bare(word: str) -> str:
    return re.sub(r"^[^\w$]+|[^\w$]+$", "", _low(word))


def _strip_account(words: list[str], aliases: dict[str, str]) -> tuple[list[str], str | None]:
    code, drop = None, set()
    for i, w in enumerate(words):
        candidate = aliases.get(_bare(w).lstrip("*"))
        if candidate:
            code = code or candidate
            drop.add(i)
            if i and _bare(words[i - 1]) in PREPOSITIONS:
                drop.add(i - 1)
    return [w for i, w in enumerate(words) if i not in drop], code


class _People:
    def __init__(self, conn: sqlite3.Connection):
        self.rows = {p["id"]: p for p in common.rows(conn, "SELECT * FROM people WHERE is_archived=0 ORDER BY id")}
        self.words: dict[int, set[str]] = {}
        for pid, p in self.rows.items():
            names = [p["display_name"], p["full_name"] or ""]
            names += [r["alias_norm"] for r in conn.execute(
                "SELECT alias_norm FROM person_aliases WHERE person_id=?", (pid,))]
            self.words[pid] = {w for n in names for w in people.norm(n).split()
                               if len(w) >= 3 and w not in NAME_SKIP and not w.isdigit()}

    def match(self, token: str) -> list[int]:
        """Падежи: совпадают первые 4 буквы («Бакыту» → «Бакыт»). Точное слово главнее префикса."""
        if len(token) < 3:
            return []
        for pattern, note in RELATIVES:
            if re.match(pattern, token):
                found = [pid for pid, p in self.rows.items() if (p["notes"] or "").startswith(note)]
                if found:
                    return found
        exact = [pid for pid, words in self.words.items() if token in words]
        if exact:
            return exact
        if len(token) < 4:
            return []
        return [pid for pid, words in self.words.items()
                if any(len(w) >= 4 and w[:4] == token[:4] for w in words)]

    def find(self, words: list[str]) -> tuple[list[int], set[int]]:
        """→ (кандидаты, номера слов, которые оказались именем)."""
        found: list[int] = []
        used: set[int] = set()
        for i, w in enumerate(words):
            token = people.norm(w)
            if " " in token or not token or VERB_WORDS.match(token) or any(re.match(p, token) for p, _ in KEYWORDS):
                continue
            ids = self.match(token)
            if not ids:
                continue
            if not found:
                found, used = ids, {i}
            else:
                both = [x for x in found if x in ids]
                if both:
                    found = both
                    used.add(i)
        return found, used


def _stems(text: str) -> list[str]:
    return [w for w in people.norm(text).split() if len(w) >= 4 and not w.isdigit()]


def _prefix_hit(words: list[str], target: str) -> bool:
    targets = _stems(target)
    return any(w[:5] == t[:5] for w in words for t in targets)


def _categories_for(conn: sqlite3.Connection, remainder: str, chunk: str, signed: int | None,
                    account_id: int | None) -> list[tuple[int, float]]:
    """Категории расхода по убыванию доверия: правила → шаблоны → названия и подсказки → история."""
    from budget.importer import rule_matches
    from budget.services import rules

    cats = {c["id"]: c for c in common.rows(conn, categories.CAT_SQL + " WHERE c.is_archived=0 AND g.is_archived=0 AND g.kind='expense' "
                                                                       "AND c.code<>'bank.fee3'")}
    found: dict[int, float] = {}

    def add(cat_id: int | None, confidence: float) -> None:
        if cat_id in cats and cat_id not in found:
            found[cat_id] = confidence

    text = remainder.strip()
    stems = _stems(text)
    if text:
        for rule in common.rows(conn, "SELECT * FROM rules WHERE active=1 AND field='any' AND "
                                      "set_category_id IS NOT NULL ORDER BY priority, id"):
            if rule_matches(rules.to_ref(rule), counterparty=text, description=chunk, amount=signed or -1,
                            account_id=account_id or 0, ts=timeutil.now_ts()):
                add(rule["set_category_id"], 0.9)
        for t in common.rows(conn, "SELECT * FROM templates WHERE is_archived=0 AND category_id IS NOT NULL "
                                   "AND type='expense' ORDER BY use_count DESC, sort"):
            if _prefix_hit(stems, f"{t['title']} {t['merchant'] or ''}"):
                add(t["category_id"], 0.9)
        low = _low(text)
        by_code = {c["code"]: ident for ident, c in cats.items()}
        for pattern, code in KEYWORDS:
            if re.search(rf"\b(?:{pattern})", low):
                add(by_code.get(code), 0.9)
        for ident, c in cats.items():
            if _prefix_hit(stems, f"{c['name']} {c['hint'] or ''}"):
                add(ident, 0.8)
        for stem in stems[:4]:
            for r in conn.execute(
                    "SELECT category_id, COUNT(*) AS n FROM operations WHERE deleted_at IS NULL AND type='expense' "
                    "AND (lower_u(merchant) LIKE ? OR lower_u(comment) LIKE ?) AND category_id IS NOT NULL "
                    "GROUP BY category_id ORDER BY n DESC LIMIT 2", (f"%{stem}%", f"%{stem}%")):
                add(r["category_id"], 0.7)
    return list(found.items())


def _frequent(conn: sqlite3.Connection) -> list[int]:
    return [r[0] for r in conn.execute(
        "SELECT o.category_id FROM operations o JOIN categories c ON c.id=o.category_id "
        "WHERE o.deleted_at IS NULL AND o.type='expense' AND o.amount<0 AND c.is_archived=0 "
        "AND c.group_id IN (SELECT id FROM category_groups WHERE is_archived=0) "
        "AND c.code NOT IN ('bank.fee3','other.unsorted') GROUP BY o.category_id ORDER BY COUNT(*) DESC, o.category_id "
        "LIMIT 8")]


def _draft(conn: sqlite3.Connection, chunk: str, default_account: int | None, roster: _People,
           aliases: dict[str, str], incomes: _Income) -> dict | None:
    value, currency, rest = _amount(chunk, aliases)
    words, account_code = _strip_account(_words(rest), aliases)
    low_chunk = _low(chunk)
    candidates, name_words = roster.find(words)
    person_id = candidates[0] if len(candidates) == 1 else None

    op_type, sign, confidence, missing, category_id = "expense", -1, 0.9, [], None
    alternatives: list[int] = []
    verb = None
    if FOUND_RE.search(low_chunk):
        op_type, verb = "found", "found"
        sign = -1 if re.search(r"(?<!\w)(?:минус|пропал\w*)(?!\w)|(?<![\w.])-\s?\d", low_chunk) else 1
    elif SAVE_RE.search(low_chunk):
        op_type, verb = "saving", "save"
    elif TAKE_RE.search(low_chunk):
        op_type, sign, verb = "my_debt", 1, "take"
    elif LEND_RE.search(low_chunk):
        op_type, verb, confidence = "loan_out", "lend", 0.95
    elif m := RETURN_RE.search(low_chunk):
        verb = "return"
        before = _words(low_chunk[:m.start()])
        name_first = bool(roster.find(before)[0])
        i_owe = debts.owed(conn, person_id)[1] if person_id else 0
        if name_first:
            op_type, sign = "loan_back", 1
        elif person_id and i_owe >= debts.DUST:
            op_type, sign = "my_debt", -1
        elif candidates:
            op_type, sign, confidence = "loan_back", 1, 0.5
            missing.append("type")
        elif "возврат" in m.group(0):
            op_type, sign = "expense", 1          # возврат от магазина
        else:
            op_type, sign = "loan_back", 1
    elif words and _bare(words[0]) == "за" and 1 in name_words:
        op_type, verb = "for_other", "for"
    elif incomes.trigger.search(low_chunk):
        op_type, sign, verb = "income", 1, "income"

    if verb is None and value is None and not candidates and not _stems(rest):
        return None

    if op_type == "income" and person_id and debts.owed(conn, person_id)[0] >= debts.DUST \
            and not any(re.search(p, low_chunk) for p, _ in incomes.by_word):
        op_type, confidence = "loan_back", 0.7

    # счёт
    account = None
    if account_code:
        account = common.row(conn, "SELECT * FROM accounts WHERE code=?", (account_code,))
    elif op_type == "found":     # «нашёл в кошельке» — это наличные, а не карта по умолчанию
        account = common.row(conn, "SELECT * FROM accounts WHERE kind='cash' ORDER BY is_archived, sort, id LIMIT 1")
    elif default_account:
        account = common.row(conn, "SELECT * FROM accounts WHERE id=?", (default_account,))
    if op_type == "saving":          # откладывают С обычного счёта НА накопления, в любой валюте
        if account and not account_code and account["kind"] in operations.SAVINGS_KINDS:
            account = None
    elif not account and currency == "USD":
        account = common.row(conn, "SELECT * FROM accounts WHERE currency='USD' AND is_archived=0 ORDER BY sort LIMIT 1")
    if not account and op_type not in ("loan_back", "income"):
        account = common.row(conn, "SELECT * FROM accounts WHERE id=?",
                             (settings.get(conn, "default_account_id"),))
    if not account and op_type in ("loan_back", "income"):
        missing.append("account_id")             # деньги могли прийти куда угодно
    currency = currency or (account["currency"] if account else "KGS")
    # валюту, которую написали, не меняем никогда: «$20» и название счёта в сомах — это 20 долларов с него (ядро пересчитает).
    # Счёт подбираем под валюту, только если его не называли
    if account and account["currency"] != currency and not account_code and op_type not in ("saving", "found"):
        match = common.row(conn, "SELECT * FROM accounts WHERE currency=? AND is_archived=0 ORDER BY sort LIMIT 1",
                           (currency,))
        account = match or account

    amount = None if value is None else sign * value
    if value is None or value == 0:
        amount = None
        missing.append("amount")

    # комментарий — то, что осталось после глагола, имени, счёта и суммы
    strip_name = op_type != "expense" or bool(person_id)
    left = [w for i, w in enumerate(words)
            if not (strip_name and i in name_words) and not VERB_WORDS.match(_bare(w))]
    while left and _bare(left[-1]) in (*PREPOSITIONS, "у", "за", "от"):
        left.pop()
    while left and _bare(left[0]) in ("у", "за", "от", "в"):
        left.pop(0)
    comment = " ".join(left).strip(" ,.-") or None

    if op_type == "expense":
        ranked = _categories_for(conn, comment or "", chunk, amount, account["id"] if account else None)
        if candidates and not ranked and not comment:
            ranked = []
        person = roster.rows.get(person_id) if person_id else None
        if person:
            codes = {c: categories.id_by_code(conn, c) for c in
                     ("food.treats", "partner.other", "partner.rent", "family.parents", "other.unsorted")}
            top = ranked[0][0] if ranked else None
            if person["relation"] == "partner":
                preferred = codes["partner.rent"] if top == codes["partner.rent"] else codes["partner.other"]
            elif person["relation"] == "family":
                preferred = codes["family.parents"]
            else:
                preferred = codes["food.treats"]
                if value and value >= 500_000:
                    preferred = codes["other.unsorted"]
            if preferred:       # в дереве категорий такой может не быть (первый запуск, своё дерево)
                ranked = [(preferred, 0.8 if ranked else 0.6)] + [r for r in ranked if r[0] != preferred]
        if ranked:
            category_id, confidence = ranked[0]
        else:
            confidence = 0.3
            missing.append("category_id")
        alternatives = [i for i, _ in ranked[1:]]
        for ident in _frequent(conn):
            if len(alternatives) >= 3:
                break
            if ident != category_id and ident not in alternatives:
                alternatives.append(ident)
        alternatives = alternatives[:5]
    elif op_type == "income":
        code = next((c for p, c in incomes.by_word if re.search(p, low_chunk)), None)
        salary = re.search(SALARY_RE, low_chunk)
        category_id = (categories.id_by_code(conn, code or "income.other")
                       or (salary and categories.id_by_code(conn, "income.salary"))
                       or categories.id_by_code(conn, "income.other"))
        if not code or salary and incomes.own and not incomes.names_employer(low_chunk):
            confidence = 0.6
            alternatives = [i for i in (categories.id_by_code(conn, c) for c in incomes.choices)
                            if i and i != category_id][:4]

    needs_person = op_type in ("loan_out", "loan_back", "for_other", "my_debt")
    ambiguous = len(candidates) > 1
    if ambiguous:
        confidence = min(confidence, 0.6)
        missing.insert(0, "person_id")
    elif needs_person and not person_id and op_type in ("loan_out", "loan_back"):
        confidence = min(confidence, 0.6)
        missing.insert(0, "person_id")
    if op_type in ("saving", "transfer"):
        person_id, candidates = None, []

    fee = None
    if account and amount is not None:
        cat = categories.cat_by_id(conn, category_id) if category_id else None
        has_person = person_id or (candidates[0] if candidates else None)
        fee = operations.auto_fee(account, op_type, amount, has_person, cat["code"] if cat else None) or None

    return {"text": chunk, "type": op_type, "amount": amount, "currency": currency,
            "account_id": account["id"] if account else None, "category_id": category_id, "person_id": person_id,
            "merchant": None, "comment": comment, "fee": fee, "confidence": round(confidence, 2),
            "category_alternatives": alternatives, "person_candidates": candidates if ambiguous else [],
            "missing": missing}


def parse(conn: sqlite3.Connection, text: str, account_id: int | None = None) -> dict:
    """QuickParseOut: каждый кусок (по «;», переводам строк и запятой перед новой суммой) — отдельный черновик."""
    if account_id is not None:
        common.require_ref(conn, "accounts", account_id, "account_id")
    roster, aliases, incomes = _People(conn), account_words(conn), _Income()
    drafts, unparsed = [], []
    parts = (part for line in SPLIT_RE.split(text) for part in split_by_commas(line, aliases))
    for chunk in (c.strip() for c in parts):
        if not chunk:
            continue
        draft = _draft(conn, chunk, account_id, roster, aliases, incomes)
        if draft and not (draft["amount"] is None and draft["type"] == "expense" and not draft["category_id"]
                          and not draft["person_id"]):
            drafts.append(draft)
        else:
            unparsed.append(chunk)
    return {"drafts": drafts, "unparsed": "; ".join(unparsed) or None}
