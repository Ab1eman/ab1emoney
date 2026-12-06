"""Разбор свободного текста в черновики операций (contract.md §5.6). Ничего не записывает.

Общий для строки ввода в вебе и Телеграм-бота.
"""
from __future__ import annotations

import re
import sqlite3
from datetime import date, datetime, timedelta
from datetime import time as dtime
from decimal import Decimal

from budget import money, personal, timeutil
from budget.importer.accounts import card_tails, in_order
from budget.schemas import QuickDraft
from budget.services import accounts, categories, common, debts, operations, people, rates, settings

NUMBER = r"\d{1,3}(?:[  ]\d{3})+(?:[.,]\d{1,2})?|\d+(?:[.,]\d{1,2})?"
AMOUNT_RE = re.compile(
    rf"(?<![\w.,])(?P<pre>\$\s?)?(?P<num>{NUMBER})(?:\s?(?P<mult>тысяч[аи]?|тыс\.?|к|k))?"
    r"(?:\s?(?P<post>\$|usd|долл(?:ар(?:а|ов)?)?|бакс(?:а|ов)?|сом(?:а|ов)?|руб(?:лей|ля)?\.?|с|р))?(?![\w])", re.IGNORECASE)
USD_MARKS = ("$", "usd", "долл", "бакс")
MAX_UNITS = 10_000_000          # сумма больше (10 млн) — не сумма: телефон, номер счёта, опечатка (T5-15)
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


# ------------------------------------------------------------------ когда: «вчера», «05.12», «3 декабря», «в 12:30»
DAY_WORDS = {"позавчера": -2, "вчера": -1, "сегодня": 0}
MONTHS = (("янв(?:аря)?", 1), ("фев(?:раля)?", 2), ("мар(?:та)?", 3), ("апр(?:еля)?", 4), ("ма[йя]", 5),
          ("июн[ья]?", 6), ("июл[ья]?", 7), ("авг(?:уста)?", 8), ("сен(?:тября)?", 9), ("окт(?:ября)?", 10),
          ("ноя(?:бря)?", 11), ("дек(?:абря)?", 12))
REL_RE = re.compile(r"(?<!\w)(позавчера|вчера|сегодня)(?!\w)")
WORD_DATE_RE = re.compile(r"(?<![\w.,:/])(?P<d>\d{1,2})\s+(?P<mon>" + "|".join(f"(?P<m{n}>{p})" for p, n in MONTHS) +
                          r")\.?(?!\w)(?:\s+(?P<y>20[2-3]\d)(?!\d))?")
NUM_DATE_RE = re.compile(r"(?<![\w.,:/])(?P<d>\d{1,2})[./](?P<m>\d{1,2})(?:[./](?P<y>\d{4}|\d{2}))?(?![\w]|[.,/]\d)")
TIME_RE = re.compile(r"(?<![\w.:])(?:в\s+)?(?P<h>[01]?\d|2[0-3]):(?P<mi>[0-5]\d)(?![\w:])")


def _real_date(day: int, month: int, year: int | None, today: date) -> date | None:
    try:
        if year:
            return date(year, month, day)
        found = date(today.year, month, day)
        # «30.12», написанное в январе, — прошлый год; ближайшая дата вперёд («5.12» первого декабря) — этот
        return found if found - today <= timedelta(days=180) else date(today.year - 1, month, day)
    except ValueError:
        return None


def _when_spans(low: str) -> list[tuple[int, int, str, object]]:
    """Где в тексте сказано «когда». → [(начало, конец, 'day'|'time', значение)] по порядку в тексте.
    'day' — date, 'time' — (час, минута), 'bad' — несуществующая дата («31.02»; «12.50» — это сумма, не дата)."""
    found: list[tuple[int, int, str, object]] = []
    today = timeutil.today()
    for m in REL_RE.finditer(low):
        found.append((m.start(), m.end(), "day", today + timedelta(days=DAY_WORDS[m.group(1)])))
    for m in WORD_DATE_RE.finditer(low):
        month = next(n for _, n in MONTHS if m.group(f"m{n}"))
        day = _real_date(int(m["d"]), month, int(m["y"]) if m["y"] else None, today)
        if day:
            found.append((m.start(), m.end(), "day", day))
    for m in NUM_DATE_RE.finditer(low):
        rest = low[:m.start()] + " " + low[m.end():]
        both_padded = len(m["d"]) == 2 and len(m["m"]) == 2
        if not (m["y"] or both_padded or any(True for _ in AMOUNT_RE.finditer(rest))):
            continue                        # «кофе 5.12» — это сумма, а не 5 декабря
        year = int(m["y"]) + (2000 if len(m["y"]) == 2 else 0) if m["y"] else None
        day = _real_date(int(m["d"]), int(m["m"]), year, today)
        if day:
            found.append((m.start(), m.end(), "day", day))
        elif 1 <= int(m["d"]) <= 31 and 1 <= int(m["m"]) <= 12:
            found.append((m.start(), m.end(), "bad", m.group(0)))       # «31.02»: похоже на дату, но такой нет (T5-R5)
    for m in TIME_RE.finditer(low):
        found.append((m.start(), m.end(), "time", (int(m["h"]), int(m["mi"]))))
    found.sort(key=lambda x: (x[0], x[1]))
    out: list[tuple[int, int, str, object]] = []
    for span in found:                       # пересекающиеся куски — берём первый
        if not out or span[0] >= out[-1][1]:
            out.append(span)
    return out


def extract_when(text: str) -> tuple[str, str | None]:
    """→ (текст без слов про время, 'YYYY-MM-DDTHH:MM:SS+06:00' | None). None — «сейчас».

    Только дата — полдень этого дня (так же делает интерфейс); только время — сегодня. Несуществующая
    дата («31.02») остаётся в тексте как была."""
    low = _low(text)
    today = timeutil.today()
    day: date | None = None
    clock: tuple[int, int] | None = None
    cut: list[tuple[int, int]] = []
    for start, end, kind, value in _when_spans(low):
        if kind == "day" and day is None:
            day = value
        elif kind == "time" and clock is None:
            clock = value
        else:
            continue
        cut.append((start, end))
    if not cut:
        return text, None
    for start, end in reversed(cut):
        text = text[:start] + " " + text[end:]
    text = re.sub(r"\s{2,}", " ", text).strip()
    if day is None:
        day = today
    if clock is None:
        if day == today:
            return text, None
        clock = (12, 0)
    return text, timeutil.to_ts(datetime.combine(day, dtime(*clock)))


def cut_bad_dates(text: str) -> tuple[str, list[str]]:
    """«31.02 300 кофе» → («300 кофе», ['31.02']): несуществующая дата не сумма и не текст записи (T5-R5)."""
    low = _low(text)
    bad = [(a, b) for a, b, kind, _ in _when_spans(low) if kind == "bad"]
    for a, b in reversed(bad):
        text = text[:a] + " " + text[b:]
    return re.sub(r"\s{2,}", " ", text).strip(), [low[a:b] for a, b in bad]


def _mask_when(text: str) -> str:
    """Слова про время заменены пробелами той же длины (позиции остаются прежними)."""
    low = _low(text)
    for start, end, _kind, _value in reversed(_when_spans(low)):
        text = text[:start] + " " * (end - start) + text[end:]
    return text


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


def _units(m: re.Match) -> Decimal:
    """Сумма из совпадения AMOUNT_RE в основных единицах (сом / доллары)."""
    value = Decimal(re.sub(r"[\s\u00a0\u202f]", "", m["num"]).replace(",", "."))
    return value * 1000 if m["mult"] else value


COUNT_AFTER = re.compile(r"\s*(?:чел(?:овек[а]?)?\b|персон\w*|людей\b|гост(?:я|ей|и)\b|друзей\b|двоих|троих|\s[xх×]\b)")
COUNT_BEFORE = re.compile(r"(?:^|\W)[xх×*]\s?$")


def _is_count(text: str, m: re.Match) -> bool:
    """«2 человека», «x2», «× 2»: число-счётчик без валюты — не сумма (T6-R3)."""
    if m["pre"] or m["post"] or m["mult"]:
        return False
    return bool(COUNT_AFTER.match(text, m.end("num")) or COUNT_BEFORE.search(text[:m.start()].lower()))


def _has_rubles(text: str) -> bool:
    return any(_low(m["post"] or "").startswith("руб") for m in AMOUNT_RE.finditer(text))


def _amount(chunk: str, aliases: dict[str, str]) -> tuple[int | None, str | None, str]:
    """→ (сумма в минорных единицах, 'USD'/'KGS'/None, текст без суммы). Номера карт суммой не считаются."""
    matches = list(AMOUNT_RE.finditer(chunk))
    if _has_rubles(chunk):          # «500 руб такси 2 человека»: рубли не сом, и другое число их не заменяет (T5-R3, T6-R3)
        return None, None, chunk
    plain = [m for m in matches
             if not _is_count(chunk, m)
             and not (len(m["num"]) == 4 and m["num"] in aliases and not (m["pre"] or m["post"] or m["mult"]))
             and not chunk[m.end():].lstrip().startswith("%")      # «5%» — процент, а не 5 сом (T5-14)
             and _units(m) <= MAX_UNITS]                           # «99999999999» — не сумма (T5-15)
    if not plain:
        return None, None, chunk
    m = plain[0]
    value = _units(m)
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


def amount_problem(chunk: str) -> str | None:
    """Почему в куске нет суммы, хотя число есть: 'unsupported_currency' («500 руб») или 'too_large' (> 10 млн)."""
    if _has_rubles(_low(chunk)):
        return "unsupported_currency"
    for m in AMOUNT_RE.finditer(_low(chunk)):
        if _units(m) > MAX_UNITS:
            return "too_large"
    return None


def _sums(low: str, aliases: dict[str, str]) -> list[re.Match]:
    """Совпадения-суммы в куске (уже в нижнем регистре). Хвост карты, дата, время, «2 дня», проценты,
    числа меньше 10 без валюты и слишком большие числа — не сумма."""
    out = []
    for m in AMOUNT_RE.finditer(low):
        marked = m["pre"] or m["post"] or m["mult"]
        if _is_count(low, m):
            continue
        if not marked and (m["num"] in aliases or NOT_A_SUM_AFTER.match(low, m.end("num"))
                           or low[:m.start()].endswith((":", "/"))):
            continue
        if low[m.end():].lstrip().startswith("%") or _units(m) > MAX_UNITS or _low(m["post"] or "").startswith("руб"):
            continue
        if marked or _units(m) >= 10:
            out.append(m)
    return out


def _starts_entry(piece: str, aliases: dict[str, str]) -> bool:
    """Есть ли в куске своя сумма."""
    return bool(_sums(_low(_mask_when(piece)), aliases))


VERBISH = re.compile("|".join((LEND_RE.pattern, TAKE_RE.pattern, RETURN_RE.pattern, SAVE_RE.pattern,
                               FOUND_RE.pattern, rf"\b(?:{INCOME_WORDS})\b")))


def split_plain(piece: str, aliases: dict[str, str]) -> list[str]:
    """«350 кофе 17 автобус» и «кофе 350 такси 200» — две записи без запятой (T1-7).

    Делим только в двух ясных видах: каждая запись начинается с суммы («350 кофе 17 автобус») или каждая
    кончается ею («кофе 350 такси 200»), и у каждой есть своё слово. Со словами «дал», «вернул», «зп»… не
    делим: там вторая сумма чаще часть той же записи («дал 3000 вернёт 5000»)."""
    masked = _mask_when(piece)
    low = _low(masked)
    if VERBISH.search(low):
        return [piece]
    sums = _sums(low, aliases)
    if len(sums) < 2:
        return [piece]
    letters = re.compile(r"[^\W\d_]")
    if not letters.search(masked[:sums[0].start()]):
        cuts = [m.start() for m in sums[1:]]
    elif not letters.search(masked[sums[-1].end():]):
        cuts = [m.end() for m in sums[:-1]]
    else:
        return [piece]
    bounds = [0, *cuts, len(piece)]
    parts = [piece[a:b].strip() for a, b in zip(bounds, bounds[1:])]
    for part in parts:
        low_part = _low(_mask_when(part))
        words = [w for w in re.findall(r"[^\W\d_]{3,}", low_part) if w not in aliases and w not in PREPOSITIONS]
        if not words or not _sums(low_part, aliases):
            return [piece]
    return parts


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
                    account_id: int | None, ts: str | None = None) -> list[tuple[int, float]]:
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
            # правила написаны под банковский текст («^Азия»), а в быстром вводе пишут «азия» — пробуем три написания
            if any(rule_matches(rules.to_ref(rule), counterparty=variant, description=chunk, amount=signed or -1,
                                account_id=account_id or 0, ts=ts or timeutil.now_ts())
                   for variant in dict.fromkeys((text, text[:1].upper() + text[1:], text.upper()))):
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


NOT_NAMES = {"займ", "заем", "взаймы", "деньги", "денег", "сом", "сомов", "налом", "наличкой", "наличные", "долг"}


CONSONANTS = "бвгджзклмнпрстфхцчшщ"


def _nominative(name: str, case: str = "dat") -> str:
    """Имя из падежа → именительный, только там, где форма очевидна; иначе — как написано (пользователь поправит).

    case: «dat» — «дал Саше / Нурлану / Марии»; «gen» — «взял у Бакыта / Алины»; «acc» — «за Марину / Нурлана»;
    «nom» — «Саша вернул»: уже именительный, не трогаем."""
    low = _low(name)
    n = len(low)
    if case == "nom" or n < 4:
        return name
    cut = name[:-1]
    if low.endswith("ии"):                                   # Марии → Мария (любой падеж)
        return cut + "я"
    if case == "gen":
        if low.endswith(("ши", "жи", "чи", "щи")):          # Саши → Саша
            return cut + "а"
        if low.endswith("ы") and low[-2] in CONSONANTS:      # Алины → Алина
            return cut + "а"
        if low.endswith("а") and low[-2] in CONSONANTS:      # Бакыта → Бакыт (у такого имени в родительном нет -ы)
            return cut
        if low.endswith("ея") or low.endswith("ия"):         # Андрея → Андрей, Дмитрия → Дмитрий
            return cut + "й"
        return name
    if case == "acc":
        if low.endswith(("шу", "жу", "чу", "щу")):          # Сашу → Саша
            return cut + "а"
        if low.endswith("у") and low[-2] in CONSONANTS:      # за Марину → Марина (мужское «за Нурлана» — ниже)
            return cut + "а"
        if low.endswith("а") and low[-2] in CONSONANTS:      # за Нурлана → Нурлан
            return cut
        if low.endswith(("ею", "ию")):
            return cut + "й"
        return name
    # дательный
    if low.endswith(("ше", "же", "че", "ще")):               # Саше → Саша
        return cut + "а"
    if low.endswith(("шу", "жу", "чу", "щу")):
        return cut + "а"
    if low.endswith("е") and low[-2] in CONSONANTS:          # Марине → Марина, Тамаре → Тамара
        return cut + "а"
    if low.endswith(("ею", "ию")):                           # Андрею → Андрей, Дмитрию → Дмитрий
        return cut + "й"
    if low.endswith("ю") and low[-2] in CONSONANTS:          # Игорю → Игорь
        return cut + "ь"
    if low.endswith("у") and low[-2] in CONSONANTS:          # Нурлану → Нурлан, Арману → Арман
        return cut
    return name


def _new_name(words: list[str]) -> tuple[int, str] | None:
    """Слово, похожее на имя человека, которого ещё нет в людях: с большой буквы или сразу рядом с глаголом
    («дал Саше», «Саша вернул»). → (номер слова, имя) или None."""
    for i, w in enumerate(words):
        bare = re.sub(r"^[^\w]+|[^\w]+$", "", w)
        low = _low(bare)
        if len(low) < 3 or not re.fullmatch(r"[^\W\d_]+(?:-[^\W\d_]+)?", bare):
            continue
        if low in PREPOSITIONS or low in NOT_NAMES or VERB_WORDS.match(low) or low in ("за", "от") \
                or any(re.match(pattern, low) for pattern, _ in KEYWORDS) or re.fullmatch(INCOME_WORDS, low):
            continue
        near_verb = (i > 0 and (bool(VERB_WORDS.match(_bare(words[i - 1]))) or _bare(words[i - 1]) in ("у", "за", "от"))) \
            or (i + 1 < len(words) and bool(VERB_WORDS.match(_bare(words[i + 1]))))
        if bare[:1].isupper() or near_verb:
            before = _bare(words[i - 1]) if i > 0 else ""
            after_verb = i + 1 < len(words) and bool(VERB_WORDS.match(_bare(words[i + 1])))
            before_verb = i > 0 and bool(VERB_WORDS.match(before))
            case = ("nom" if after_verb and not before_verb and before not in ("у", "за", "от") else
                    "gen" if before in ("у", "от") else "acc" if before == "за" else "dat")
            return i, _nominative(bare[:1].upper() + bare[1:], case)
    return None


def _saving_counter_amount(conn: sqlite3.Connection, amount: int, currency: str | None, source: dict, target: dict,
                           day: str) -> int | None:
    """«Отложил»: сколько придёт на накопления, если валюты счетов разные — по курсу дня, как в интерфейсе (T1-5).
    None — валюта одна, пересчёт не нужен."""
    if source["currency"] == target["currency"]:
        return None
    size = abs(amount)                                   # в валюте, в которой написали
    if (currency or source["currency"]) == target["currency"]:
        return size                                      # «отложил $20» — на накопления пришло ровно $20
    if target["currency"] == "USD":
        return money.div_round(size * money.RATE_SCALE, rates.rate_e4(conn, "USD", day))
    return money.to_kgs(size, rates.rate_e4(conn, source["currency"], day))


def _draft(conn: sqlite3.Connection, chunk: str, default_account: int | None, roster: _People,
           aliases: dict[str, str], incomes: _Income) -> dict | None:
    body, ts = extract_when(chunk)            # «вчера», «05.12», «3 декабря», «в 12:30» (T5-2, T5-3, T1-6)
    body, bad_dates = cut_bad_dates(body)     # «31.02» — ошибка с пояснением, а не сумма 31,02 (T5-R5)
    value, currency, rest = _amount(body, aliases)
    words, account_code = _strip_account(_words(rest), aliases)
    low_chunk = _low(body)
    candidates, name_words = roster.find(words)
    person_id = candidates[0] if len(candidates) == 1 else None
    new_name = None if candidates else _new_name(words)      # «дал Саше 3000», а Саши в людях нет (T5-4)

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
    elif words and _bare(words[0]) == "за" and (1 in name_words or (new_name and new_name[0] == 1)):
        op_type, verb = "for_other", "for"
    elif incomes.trigger.search(low_chunk):
        op_type, sign, verb = "income", 1, "income"

    if verb is None and value is None and not candidates and not _stems(rest):
        return None

    if op_type == "income" and person_id and debts.owed(conn, person_id)[0] >= debts.DUST \
            and not any(re.search(p, low_chunk) for p, _ in incomes.by_word):
        op_type, confidence = "loan_back", 0.7

    new_person = None
    if new_name and not candidates and op_type in ("loan_out", "loan_back", "for_other", "my_debt"):
        new_person = new_name[1]
    else:
        new_name = None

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
        if value is None and (reason := amount_problem(body)):
            missing.append(reason)            # 'too_large' / 'unsupported_currency': бот и веб объяснят причину (T5-R6, R3)
    if bad_dates:
        missing.append("bad_date")

    # комментарий — то, что осталось после глагола, имени, счёта и суммы
    strip_name = op_type != "expense" or bool(person_id)
    left = [w for i, w in enumerate(words)
            if not (strip_name and i in name_words) and not (new_name and i == new_name[0])
            and not VERB_WORDS.match(_bare(w))]
    while left and _bare(left[-1]) in (*PREPOSITIONS, "у", "за", "от"):
        left.pop()
    while left and _bare(left[0]) in ("у", "за", "от", "в"):
        left.pop(0)
    comment = " ".join(left).strip(" ,.-") or None

    if op_type == "expense":
        ranked = _categories_for(conn, comment or "", body, amount, account["id"] if account else None, ts)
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
        if not ranked:              # слово не узнали: первым вариантом «Прочее», дальше — что чаще всего пишут (T5-16)
            other = categories.id_by_code(conn, "other.other")
            if other:
                alternatives.append(other)
        for ident in _frequent(conn):
            if len(alternatives) >= (4 if not ranked else 3):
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

    counter_account_id = counter_amount = None
    if op_type == "saving":          # куда откладываем: первый накопительный счёт (T1-5)
        marks = ",".join("?" * len(operations.SAVINGS_KINDS))
        candidates_ = common.rows(conn, f"SELECT * FROM accounts WHERE is_archived=0 AND kind IN ({marks}) "  # noqa: S608
                                        "ORDER BY sort, id", operations.SAVINGS_KINDS)
        # сначала накопительный счёт в той же валюте, что и счёт-источник: тогда пересчёт не нужен (T1-5)
        target = next((a for a in candidates_ if account and a["currency"] == account["currency"]),
                      candidates_[0] if candidates_ else None)
        if target:
            counter_account_id = target["id"]
            if account and amount is not None:
                counter_amount = _saving_counter_amount(conn, amount, currency, account, target,
                                                        (ts or timeutil.now_ts())[:10])
        else:
            missing.append("counter_account_id")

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

    extra = {}
    if "counter_amount" in QuickDraft.model_fields:      # поле в схеме появилось у FM (T1-5): сумма «куда пришло»
        extra["counter_amount"] = counter_amount
    return {**extra, "text": chunk, "type": op_type, "amount": amount, "currency": currency,
            "account_id": account["id"] if account else None, "category_id": category_id, "person_id": person_id,
            "merchant": None, "comment": comment, "fee": fee, "confidence": round(confidence, 2),
            "category_alternatives": alternatives, "person_candidates": candidates if ambiguous else [],
            "missing": missing, "ts": ts, "new_person": new_person, "counter_account_id": counter_account_id}


def parse(conn: sqlite3.Connection, text: str, account_id: int | None = None) -> dict:
    """QuickParseOut: каждый кусок (по «;», переводам строк и запятой перед новой суммой) — отдельный черновик."""
    if account_id is not None:
        common.require_ref(conn, "accounts", account_id, "account_id")
    roster, aliases, incomes = _People(conn), account_words(conn), _Income()
    drafts, unparsed = [], []
    parts = (one for line in SPLIT_RE.split(text) for part in split_by_commas(line, aliases)
             for one in split_plain(part, aliases))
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
