// Разбор свободного текста на клиенте (contract.md §5.6) — тот же смысл, что у POST /quick/parse.
// Работает на моках и без сети; при живом ядре строка ввода сначала спрашивает сервер.
import { S, feeFor, catByCode, allPeople, savingsAccount, freeAccount } from "./store.js";
import { todayStr } from "./format.js";

const norm = s => (s || "").toLowerCase().replace(/ё/g, "е").replace(/[^\p{L}\p{N}\s$.,]/gu, " ").replace(/\s+/g, " ").trim();
const stem = w => w.slice(0, 4);
// Всё личное — из базы, не из кода (репозиторий публичный): счета — по их названиям и видам, доходы — по названиям
// категорий, «группа по имени человека» (расходы на близкого) — группа, чьё название совпадает с именем человека.
const first = s => norm(s).split(" ")[0] || "";
/** [{group, person, word}] — расходные группы, названные по имени человека из базы. */
export function personGroups() {
  const people = allPeople();
  return (S.meta?.groups || []).filter(g => g.kind === "expense").map(g => {
    const w = first(g.name);
    const person = w.length >= 3 && people.find(p => first(p.display_name) === w);
    return person ? { group: g, person, word: w } : null;
  }).filter(Boolean);
}
const catsOf = g => [...S.cat.values()].filter(c => S.catGroup.get(c.id)?.id === g.id);
/** категория группы человека: «квартира/аренда» → категория с таким словом, иначе — первая прочая */
function personGroupCat(pg, words) {
  const cats = catsOf(pg.group);
  const rent = words.some(w => /^(квартир|аренд)/.test(w)) && cats.find(c => /квартир|аренд/.test(norm(c.name)));
  return (rent || cats.find(c => /проч/.test(norm(c.name))) || cats[0])?.id ?? null;
}

// слово → код категории дерева по умолчанию (первое совпадение по началу слова); конкретные места — из шаблонов
// и правил мест ядра, не из кода
const KW = [
  ["food.coffee", "кофе капучин латте американо чай перекус вендинг кондитер булк пирож самса"],
  ["food.cafe", "обед ужин завтрак столов кафе ресторан лагман плов шаурм бургер пицц суши фастфуд"],
  ["food.groceries", "продукт магазин супермаркет фрукт овощ"],
  ["food.treats", "угост угощ"],
  ["transport.bus", "автобус маршрут проезд"],
  ["transport.taxi", "такси taxi парковк"],
  ["family.parents", "родител маме мама папе папа дом семь брат сестр"],
  ["subs.other", "подписк домен сервер vpn"],
  ["fun.games", "игр"],
  ["fun.club", "клуб компклуб"],
  ["fun.other", "кино концерт боулинг развлеч"],
  ["shop.tech", "техник наушник ноут зарядк кабель мышк клавиат"],
  ["shop.clothes", "одежд кроссов футболк парфюм духи куртк обув джинс"],
  ["shop.other", "покупк подарок"],
  ["health.pharmacy", "аптек лекарств таблет витамин"],
  ["health.care", "стрижк барбер парикмах уход"],
  ["health.doctors", "врач медцентр анализ стоматолог"],
  ["comm.mobile", "связь баланс мобильн"],
  ["gov.ip_tax", "налог полис"],
  ["gov.other", "госуслуг штраф пошлин"],
  ["bank.fee3", "комисс"],
  ["edu.courses", "курс обучен книг учеб"],
  ["other.cash", "налич снял банкомат"],
];
// доходы: синонимы → слово, которое ищем в названии категории дохода из базы («зп» → категория со словом «зарплата»)
const INCOME_SYN = [[/^(зп|зарплат|аванс|оклад|получк)/, "зарплат"], [/^(проект|фриланс|заказ|подработ|микро)/, "проект|подработ|микро|фриланс"],
  [/^(родител|семь|мама|папа)/, "семь"], [/^(процент|кэшбэк|кешбек)/, "процент"]];
const incomeCats = () => [...S.cat.values()].filter(c => S.catGroup.get(c.id)?.kind === "income");
const incomeNameWords = () => new Set(incomeCats().flatMap(c => norm(c.name).split(" ").filter(w => w.length > 3)));
// счета — как в ядре (services/quickparse.account_words): слова счёта = «как называю в тексте» (text_aliases)
// + название из одного слова + «*1234» из названия; плюс падежные формы русских слов от 3 букв.
// Точные слова главнее форм; других слов для счетов нет (никаких догадок по виду счёта).
const RU = /^[а-я]{3,}$/;
function wordForms(w) {
  if (!RU.test(w)) return [];
  if (w.endsWith("ая")) return ["ой", "ую", "ые", "ых", "ыми", "ою"].map(e => w.slice(0, -2) + e);
  if (w.endsWith("ые")) return ["ых", "ыми", "ым"].map(e => w.slice(0, -2) + e);
  if (w.endsWith("а")) return ["ы", "и", "у", "ой", "е", "ою"].map(e => w.slice(0, -1) + e);
  if (/[бвгджзклмнпрстфхцчшщ]$/.test(w)) return ["а", "у", "ом", "е"].map(e => w + e);
  return [];
}
let accWordsKey = null, accWordsMap = null;
function accountWords() {
  // порядок как у ядра (in_order): действующие раньше архивных, дальше — как расставил пользователь
  const accs = [...(S.meta?.accounts || [])].sort((a, b) => (!!a.is_archived - !!b.is_archived) || ((a.sort || 0) - (b.sort || 0)) || ((a.id || 0) - (b.id || 0)));
  const key = JSON.stringify(accs.map(a => [a.id, a.name, a.statement_label, a.text_aliases, a.is_archived, a.sort]));
  if (key === accWordsKey) return accWordsMap;
  const low = s => String(s || "").toLowerCase().replace(/ё/g, "е");
  // сначала слова пользователя всех счетов, потом названия из одного слова и хвосты карт «*1234»
  const exact = [];
  for (const a of accs) for (const t of a.text_aliases || []) exact.push([low(t), a]);
  for (const a of accs) {
    const name = low(a.name).trim();
    if (/^[\p{L}]{3,}$/u.test(name)) exact.push([name, a]);
    for (const m of `${a.name || ""} ${a.statement_label || ""}`.matchAll(/[*•…]\s?(\d{4})(?!\d)/g)) exact.push([m[1], a]);
  }
  const words = new Map();
  for (const [w, a] of exact) if (!words.has(w)) words.set(w, a);
  for (const [w, a] of exact) for (const f of wordForms(w)) if (!words.has(f)) words.set(f, a);
  accWordsKey = key; accWordsMap = words;
  return words;
}
/** хвосты карт «*1234» из счетов — такой номер в строке не сумма */
export function isCardTail(num) { return /^\d{4}$/.test(num) && accountWords().has(num); }
function accountByWord(w) { return accountWords().get(w) || null; }
const STOP = new Set(["дал", "дала", "одолжил", "занял", "скинул", "долг", "вернул", "вернула", "отдал", "взял", "за", "на", "в", "у", "с", "и", "сом", "с.", "отложил", "пришло", "получил", "мне", "ему", "ей", "тыс", "долл", "usd"]);

export function localParse(text, { account_id = null } = {}) {
  const parts = String(text).split(/[;\n]+/).map(s => s.trim()).filter(Boolean).flatMap(splitByCommas);
  return { drafts: parts.map(p => parseOne(p, account_id)), unparsed: null };
}

// ---- «350 кофе, 17 автобус» — две записи (как split_by_commas ядра, services/quickparse.py).
// Делим по запятой (не между двумя цифрами), но новая запись начинается, только если в куске своя сумма:
// с валютой / «к» / «тыс» — любая; без них — от 10, не хвост карты, не дата/время, не «2 дня», «5 числа», «3 шт».
// Куски без суммы остаются при предыдущей записи; но если следом голая сумма — уходят к ней («кофе 350, такси, 200»).
const L = "[\\p{L}\\p{N}_]";                       // «буква слова» (\w и \b в JS не знают кириллицу)
const NB = `(?!${L})`;                              // конец слова
const NUMBER = "\\d{1,3}(?:[  ]\\d{3})+(?:[.,]\\d{1,2})?|\\d+(?:[.,]\\d{1,2})?";
const AMOUNT_G = new RegExp(`(?<![\\p{L}\\p{N}_.,])(?<pre>\\$\\s?)?(?<num>${NUMBER})(?:\\s?(?<mult>тысяч[аи]?|тыс\\.?|к|k))?${NB}` +
  `(?:\\s?(?<post>\\$|usd|долл(?:ар(?:а|ов)?)?|бакс(?:а|ов)?|сом(?:а|ов)?|с)${NB})?`, "giud");
const NOT_A_SUM_AFTER = new RegExp(`\\s*(?:-?(?:го|ого|е|ое)${NB}|числа?${NB}|(?:январ|феврал|апрел|июн|июл|сентябр|октябр|ноябр|декабр)[яьюе]${NB}|` +
  `(?:марта?|ма[йя]|августа?)${NB}|час(?:а|ов)?${NB}|мин(?:ут[аы]?)?${NB}|шт(?:ук[аи]?)?${NB}|кг${NB}|раза?${NB}|` +
  `(?:день|дня|дней)${NB}|недел[юиья]\\p{L}*|месяц(?:а|ев)?${NB}|мес${NB}|года?${NB}|лет${NB}|чел(?:овека?)?${NB}|%|[.:/]\\d)`, "iuy");
const COMMA_RE = /(?<!\d),|,(?!\d)/;
const lowRu = s => s.toLowerCase().replace(/ё/g, "е");
const numVal = s => Number(s.replace(/[\s  ]/g, "").replace(",", "."));
// Как в ядре (services/quickparse.py, T5-R3/R5/R6): «500 руб» — не сомы (сумма не берётся, причина unsupported_currency;
// «350р» — по-прежнему сомы); сумма больше 10 млн — не сумма (too_large); «31.02» — несуществующая дата, не сумма 31,02
// и не «сегодня» молча (bad_date).
export const MAX_UNITS = 10_000_000;
const RUB_AFTER = /^\s?руб/;
const NUM_DATE = new RegExp(`(?<![\\p{L}\\p{N}_.,:/])(\\d{1,2})[./](\\d{1,2})(?:[./](\\d{4}|\\d{2}))?(?!${L}|[.,/]\\d)`, "gu");
function realDate(d, m, y) {
  const today = new Date(), year = y || today.getFullYear();
  const dt = new Date(year, m - 1, d);
  if (dt.getFullYear() !== year || dt.getMonth() !== m - 1 || dt.getDate() !== d) return null;
  return dt;
}
/** Числовые даты в тексте: [{start, end, text, bad}] — правило ядра (_when_spans): «5.12» без второй суммы, года
 *  и двух цифр в обоих числах — это сумма, а не дата. */
function numDates(low) {
  const out = [];
  for (const m of low.matchAll(NUM_DATE)) {
    const rest = low.slice(0, m.index) + " " + low.slice(m.index + m[0].length);
    const bothPadded = m[1].length === 2 && m[2].length === 2;
    if (!(m[3] || bothPadded || /\d/.test(rest))) continue;   // как any(AMOUNT_RE.finditer(rest)) в ядре
    const y = m[3] ? Number(m[3]) + (m[3].length === 2 ? 2000 : 0) : null;
    const ok = realDate(Number(m[1]), Number(m[2]), y);
    if (ok || (Number(m[1]) >= 1 && Number(m[1]) <= 31 && Number(m[2]) >= 1 && Number(m[2]) <= 12)) {
      out.push({ start: m.index, end: m.index + m[0].length, text: m[0], bad: !ok });
    }
  }
  return out;
}
// ---- «когда» — как _when_spans ядра: [{start, end, kind: 'day'|'time'|'bad', value}] по порядку, без пересечений
const DAY_WORDS = { позавчера: -2, вчера: -1, сегодня: 0 };
const MONTHS = [["янв(?:аря)?", 1], ["фев(?:раля)?", 2], ["мар(?:та)?", 3], ["апр(?:еля)?", 4], ["ма[йя]", 5], ["июн[ья]?", 6],
  ["июл[ья]?", 7], ["авг(?:уста)?", 8], ["сен(?:тября)?", 9], ["окт(?:ября)?", 10], ["ноя(?:бря)?", 11], ["дек(?:абря)?", 12]];
const REL_RE = new RegExp(`(?<!${L})(позавчера|вчера|сегодня)(?!${L})`, "gu");
const WORD_DATE_RE = new RegExp(`(?<![\\p{L}\\p{N}_.,:/])(\\d{1,2})\\s+(${MONTHS.map(([p]) => `(?:${p})`).join("|")})\\.?(?!${L})(?:\\s+(20[2-3]\\d)(?!\\d))?`, "gu");
const TIME_RE = new RegExp(`(?<![\\p{L}\\p{N}_.:])(?:в\\s+)?([01]?\\d|2[0-3]):([0-5]\\d)(?![\\p{L}\\p{N}_:])`, "gu");
const ymd = dt => `${dt.getFullYear()}-${String(dt.getMonth() + 1).padStart(2, "0")}-${String(dt.getDate()).padStart(2, "0")}`;
const todayDate = () => { const [y, m, d] = todayStr().split("-").map(Number); return new Date(y, m - 1, d); };
/** как _real_date ядра: без года — ближайшая дата не дальше 180 дней вперёд, иначе прошлый год */
function coreDate(d, m, y) {
  const today = todayDate();
  if (y) return realDate(d, m, y);
  const found = realDate(d, m, today.getFullYear());
  if (!found) return null;
  return found - today <= 180 * 864e5 ? found : realDate(d, m, today.getFullYear() - 1);
}
function whenSpans(low) {
  const found = [], today = todayDate();
  for (const m of low.matchAll(REL_RE)) {
    const dt = new Date(today); dt.setDate(dt.getDate() + DAY_WORDS[m[1]]);
    found.push({ start: m.index, end: m.index + m[0].length, kind: "day", value: ymd(dt) });
  }
  for (const m of low.matchAll(WORD_DATE_RE)) {
    const mon = MONTHS.find(([p]) => new RegExp(`^(?:${p})$`, "u").test(m[2]))?.[1];
    const dt = mon && coreDate(Number(m[1]), mon, m[3] ? Number(m[3]) : null);
    if (dt) found.push({ start: m.index, end: m.index + m[0].length, kind: "day", value: ymd(dt) });
  }
  for (const x of numDates(low)) {
    const [d, mo, y] = x.text.split(/[./]/).map(Number);
    const dt = x.bad ? null : coreDate(d, mo, y ? y + (y < 100 ? 2000 : 0) : null);
    found.push({ start: x.start, end: x.end, kind: dt ? "day" : "bad", value: dt ? ymd(dt) : x.text });
  }
  for (const m of low.matchAll(TIME_RE)) {
    found.push({ start: m.index, end: m.index + m[0].length, kind: "time", value: `${m[1].padStart(2, "0")}:${m[2]}` });
  }
  found.sort((a, b) => a.start - b.start || a.end - b.end);
  const out = [];
  for (const s of found) if (!out.length || s.start >= out[out.length - 1].end) out.push(s);
  return out;
}
/** Несуществующие даты в тексте («31.02») — для пояснения в черновике. */
export function badDates(text) { return numDates(lowRu(String(text || ""))).filter(x => x.bad).map(x => x.text); }
// Число-счётчик без валюты — не сумма (ядро, T6-R3): «2 человека», «3 чел», «персоны», «людей», «гостей», «друзей»,
// «на двоих», «x2», «× 2», «*2» (COUNT_AFTER / COUNT_BEFORE ядра)
const COUNT_AFTER = new RegExp(`\\s*(?:чел(?:овек[а]?)?(?!${L})|персон\\p{L}*|людей(?!${L})|гост(?:я|ей|и)(?!${L})|друзей(?!${L})|двоих|троих|\\s[xх×](?!${L}))`, "uy");
const COUNT_BEFORE = /(?:^|[^\p{L}\p{N}_])[xх×*]\s?$/u;
function isCount(low, start, end, marked) {
  if (marked) return false;
  COUNT_AFTER.lastIndex = end;
  return COUNT_AFTER.test(low) || COUNT_BEFORE.test(low.slice(0, start));
}
/** Совпадение «суммы» — на самом деле рубли, счётчик или слишком большое число: не сумма (как _sums в ядре). */
function notASum(low, m) {
  const g = m.groups;
  return RUB_AFTER.test(low.slice(m.index + m[0].length)) || numVal(g.num) * (g.mult ? 1000 : 1) > MAX_UNITS
    || isCount(low, m.index, m.indices.groups.num[1], g.pre || g.post || g.mult);
}
const inDate = (dates, m) => dates.some(x => m.index >= x.start && m.index < x.end);
function startsEntry(piece) {
  const low = lowRu(piece), words = accountWords(), dates = numDates(low);
  for (const m of low.matchAll(AMOUNT_G)) {
    if (notASum(low, m) || inDate(dates, m)) continue;
    const g = m.groups, marked = g.pre || g.post || g.mult;
    if (!marked) {
      const endNum = m.indices.groups.num[1];
      NOT_A_SUM_AFTER.lastIndex = endNum;
      if (words.has(g.num) || NOT_A_SUM_AFTER.test(low) || /[:/]$/.test(low.slice(0, m.index))) continue;
    }
    if (marked || numVal(g.num) >= 10) return true;
  }
  return false;
}
/** Q №17 и идея 2: в одной записи вторая сумма («350 кофе 17 автобус») — это неразобранная часть. Возвращает текст
 *  от второй суммы до конца куска или null. Правила «что считать суммой» — те же, что при делении по запятым. */
export function extraPart(piece) {
  const text = String(piece || ""), low = lowRu(text), words = accountWords(), dates = numDates(low);
  let seen = 0;
  for (const m of low.matchAll(AMOUNT_G)) {
    if (notASum(low, m) || inDate(dates, m)) continue;     // «500 руб», > 10 млн, «31.02» — не вторая сумма
    const g = m.groups, marked = g.pre || g.post || g.mult;
    if (!marked) {
      NOT_A_SUM_AFTER.lastIndex = m.indices.groups.num[1];
      if (words.has(g.num) || NOT_A_SUM_AFTER.test(low) || /[:/]$/.test(low.slice(0, m.index))) continue;
    }
    if (!(marked || numVal(g.num) >= 10)) continue;
    if (++seen === 2) return text.slice(m.index).trim() || null;
  }
  return null;
}
/** текст куска без первой суммы (хвост карты суммой не считается) */
function withoutAmount(piece) {
  const words = accountWords();
  for (const m of piece.matchAll(AMOUNT_G)) {
    const g = m.groups;
    if (g.num.length === 4 && words.has(g.num) && !(g.pre || g.post || g.mult)) continue;
    return (piece.slice(0, m.index) + " " + piece.slice(m.index + m[0].length)).trim();
  }
  return piece;
}
export function splitByCommas(chunk) {
  const pieces = chunk.split(COMMA_RE).map(p => p.trim()).filter(Boolean);
  const entries = [];
  let current = [], waiting = [], counted = false;
  for (const piece of pieces) {
    if (!startsEntry(piece)) { (counted ? waiting : current).push(piece); continue; }
    if (counted) {
      const bare = !/[^\P{L}]{2,}/u.test(withoutAmount(piece).replace(/[\d_]/g, " "));
      if (bare && waiting.length) { entries.push(current); current = [...waiting, piece]; }
      else { entries.push([...current, ...waiting]); current = [piece]; }
      waiting = [];
    } else { current.push(piece); counted = true; }
  }
  entries.push([...current, ...waiting]);
  return entries.length > 1 ? entries.map(e => e.join(", ")) : [chunk];
}

function parseOne(raw, accId) {
  // ---- когда (как extract_when + cut_bad_dates ядра): «вчера», «позавчера», «3 декабря», «05.12», «в 12:30» — вырезаются
  // из текста до поиска суммы; «31.02» — несуществующая дата: bad_date, не сумма 31,02 и не «сегодня» молча.
  // Только дата — полдень этого дня; только время — сегодня; сегодня без времени — «сейчас» (ts нет).
  let src = String(raw), ts = null, badDate = false;
  {
    const spans = whenSpans(lowRu(src));
    let day = null, clock = null;
    const cut = [];
    for (const s of spans) {
      if (s.kind === "bad") { badDate = true; cut.push(s); }
      else if (s.kind === "day" && day === null) { day = s.value; cut.push(s); }
      else if (s.kind === "time" && clock === null) { clock = s.value; cut.push(s); }
    }
    for (const s of cut.sort((a, b) => b.start - a.start)) src = src.slice(0, s.start) + " " + src.slice(s.end);
    if (day || clock) {
      const today = todayStr(), ds = day || today;
      if (clock || ds !== today) ts = `${ds}T${clock || "12:00"}:00+06:00`;
    }
  }
  let t = norm(src.replace(/[×*]/g, " x "));   // «× 2», «*2» — знак счётчика (norm иначе выбросил бы его)
  // ---- сумма (как AMOUNT_RE ядра): число не внутри слова («T6all», «2gis» — не сумма); номер карты из счёта
  // («кк 1234 300») — не сумма; «500 руб» и > 10 млн — не сумма (причина — в missing); ноль — «нет суммы»
  let amount = null, currency = null, amtText = "", amountProblem = null;
  const all = [...t.matchAll(new RegExp(`(?<![\\p{L}\\p{N}_.,])(\\$\\s?)?(${NUMBER})(?:\\s?(тысяч[аи]?|тыс\\.?|к|k)(?!${L}))?` +
    `(?:\\s?(\\$|usd|долл(?:ар(?:а|ов)?)?|бакс(?:а|ов)?|сом(?:а|ов)?|руб(?:лей|ля)?\\.?|с|р)(?!${L}))?(?!${L})`, "gu"))]
    .filter(x => !(isCardTail(x[2]) && !x[1] && !x[3] && !x[4]));
  const units = x => numVal(x[2]) * (x[3] ? 1000 : 1);
  const rub = x => /^руб/.test(x[4] || "");
  const count = x => { const s0 = x.index + x[0].indexOf(x[2]); return isCount(t, s0, s0 + x[2].length, x[1] || x[3] || x[4]); };
  // рубли в куске — суммы нет совсем: другое число («2 человека») их не заменяет (ядро, T5-R3, T6-R3)
  const hasRub = all.some(rub);
  const m = hasRub ? null : all.find(x => !count(x) && units(x) <= MAX_UNITS && !t.slice(x.index + x[0].length).trimStart().startsWith("%")) || null;
  if (!m && all.length) amountProblem = hasRub ? "unsupported_currency" : all.some(x => units(x) > MAX_UNITS) ? "too_large" : null;
  if (m) {
    amtText = m[0];
    const mark = m[4] || "";
    // написанную валюту не меняем; без неё — валюта счёта (ниже), как в ядре. «500 с кредитки»: «с» — предлог
    if (m[1] || /^(\$|usd|долл|бакс)/.test(mark)) currency = "USD";
    else if (mark && mark !== "с") currency = "KGS";
    const v = units(m);
    amount = v ? Math.round(v * 100) : null;
  }
  const rest = (m ? t.replace(m[0], " ") : t).replace(/\s+/g, " ").trim();
  const words = rest.split(" ").filter(Boolean);
  // ---- тип
  const has = re => re.test(" " + rest + " ");
  let type = "expense", sign = -1, personPos = "after";
  if (has(/\s(взял|занял у)\s/)) { type = "my_debt"; sign = 1; }
  else if (has(/\s(дал|дала|одолжил|занял|скинул в долг)\s/)) { type = "loan_out"; sign = -1; }
  else if (has(/\s(вернул|вернула|отдал|скинул долг)\s/)) {
    const vi = words.findIndex(w => /^(вернул|вернула|отдал|скинул)$/.test(w));
    if (vi > 0) { type = "loan_back"; sign = 1; personPos = "before"; }
    else { type = "my_debt"; sign = -1; }
  }
  else if (has(/\sза\s/) && !has(/\sза\s(квартир|интернет|связ|проезд|обед)/)) { type = "for_other"; sign = -1; }
  else if (has(/\s(отложил|отложила|в копилку)\s/)) { type = "saving"; sign = -1; }
  else if (has(/\s(нашел|нашла|найдено|нашлось|корректировка)\s/)) { type = "found"; sign = 1; }
  else if (has(/\s(зп|зарплат\w*|аванс|пришло|получил|получила)\s/) || words.some(w => w.length > 3 && incomeNameWords().has(w))) { type = "income"; sign = 1; }
  // ---- человек
  const people = allPeople();
  const cands = new Map();
  words.forEach((w, i) => {
    if (w.length < 3 || STOP.has(w) || /^\d/.test(w)) return;
    const st = stem(w);
    for (const p of people) {
      const names = norm(`${p.display_name} ${p.full_name || ""} ${(p.aliases || []).map(a => a.alias || a).join(" ")}`).split(" ");
      if (names.some(n => n.length >= 3 && !/^(уулу|кызы|пи)$/.test(n) && stem(n) === st)) cands.set(p.id, (cands.get(p.id) || 0) + 1);
    }
  });
  let person_id = null, person_candidates = [];
  const needPerson = ["loan_out", "loan_back", "my_debt", "for_other"].includes(type);
  if (cands.size === 1) person_id = [...cands.keys()][0];
  else if (cands.size > 1) {
    // при «вернул» предпочтём тех, кто реально должен
    let ids = [...cands.keys()];
    if (type === "loan_back") { const owing = ids.filter(id => (people.find(p => p.id === id)?.owed_to_me || 0) > 0); if (owing.length) ids = owing; }
    if (ids.length === 1) person_id = ids[0]; else person_candidates = ids;
  }
  if (type === "my_debt" && sign === -1 && person_id && !(people.find(p => p.id === person_id)?.i_owe > 0)) {
    // «вернул Бакыту 500», а я ему не должен — скорее он вернул мне
    type = "loan_back"; sign = 1;
  }
  // ---- категория
  let category_id = null, alternatives = [], confidence = 0.5;
  if (type === "expense" || type === "income") {
    const scores = [];
    if (type === "income") {
      for (const [re, look] of INCOME_SYN) {
        if (!words.some(w => re.test(w))) continue;
        const c = incomeCats().find(x => new RegExp(look).test(norm(x.name)));
        if (c && !scores.includes(c.id)) scores.push(c.id);
      }
    } else {
      for (const [code, kws] of KW) {
        const ks = kws.split(" ").filter(Boolean);
        const hit = words.some(w => ks.some(k => w.startsWith(k) || (k.length > 4 && w.includes(k))));
        if (hit) { const c = catByCode(code); if (c) scores.push(c.id); }
      }
      // группа по имени человека: «квартира Айгуль», «Айгуль подарок»
      for (const pg of personGroups()) {
        if (words.some(w => stem(w) === stem(pg.word))) { const id = personGroupCat(pg, words); if (id && !scores.includes(id)) scores.unshift(id); }
      }
    }
    // шаблоны
    for (const tpl of S.meta?.templates || []) {
      const tw = norm(tpl.merchant || tpl.title).split(" ")[0];
      if (tw && words.some(w => stem(w) === stem(tw)) && tpl.category_id && !scores.includes(tpl.category_id)) scores.unshift(tpl.category_id);
    }
    // имена категорий
    for (const c of S.cat.values()) {
      if (scores.includes(c.id)) continue;
      const g = S.catGroup.get(c.id);
      if ((type === "income") !== (g?.kind === "income")) continue;
      const nw = norm(c.name).split(" ").filter(x => x.length > 3);
      if (nw.some(n => words.some(w => stem(w) === stem(n)))) scores.push(c.id);
    }
    if (person_id && type === "expense" && !scores.length) {
      const p = people.find(x => x.id === person_id);
      const pg = personGroups().find(x => x.person.id === p?.id);
      if (pg) scores.push(personGroupCat(pg, words));
      else if (p?.relation === "family") scores.push(catByCode("family.parents")?.id);
      else scores.push(catByCode("food.treats")?.id);
    }
    if (type === "income" && !scores.length) scores.push((catByCode("income.other") || incomeCats().find(c => /проч/.test(norm(c.name))) || incomeCats()[0])?.id);
    category_id = scores[0] ?? null;
    alternatives = scores.slice(1, 5);
    confidence = category_id ? (scores.length === 1 ? 0.9 : 0.75) : 0.3;
  } else confidence = person_id ? 0.9 : 0.6;
  // ---- счёт
  let account_id = null;
  for (const w of words) { const a = accountByWord(w); if (a) { account_id = a.id; break; } }
  if (!account_id && currency === "USD") account_id = S.meta.accounts.find(a => a.currency === "USD")?.id ?? null;
  const missing = [];
  // «отложил 1000» (T1-5): куда — копилка (счёт накоплений), откуда — счёт без комиссии, а не кредитка по умолчанию;
  // «отложил 1000 на биржу» — названный счёт и есть «куда»
  let counter_account_id = null;
  if (type === "saving") {
    const sav = savingsAccount();
    if (account_id && sav && account_id === sav.id) account_id = null;
    counter_account_id = sav?.id ?? null;
    if (!account_id) account_id = (freeAccount() && freeAccount().id !== counter_account_id ? freeAccount().id : null) ?? (accId !== counter_account_id ? accId : null) ?? S.meta.settings.default_account_id;
    if (!counter_account_id || counter_account_id === account_id) missing.push("counter_account_id");
  }
  if (!account_id) {
    if (type === "loan_back" || type === "income") missing.push("account_id");
    else account_id = accId ?? S.meta.settings.default_account_id;
  }
  if (amount === null) { missing.push("amount"); if (amountProblem) missing.push(amountProblem); }
  if (badDate) missing.push("bad_date");
  if ((type === "expense" || type === "income") && !category_id) missing.push("category_id");
  if (needPerson && !person_id) missing.push("person_id");
  if (!currency) currency = S.acc.get(account_id)?.currency || "KGS";   // «кофе 300 <счёт в $>» — в валюте счёта, как в ядре
  const signed = amount === null ? null : sign * amount;
  // ---- комментарий: остаток без служебных слов и имени
  let comment = null;
  if (type === "expense" || type === "income" || type === "for_other") {
    const pn = person_id ? stem(norm(people.find(p => p.id === person_id)?.display_name)) : "";
    const left = words.filter(w => !STOP.has(w) && !accountByWord(w) && !(pn && w.startsWith(pn.slice(0, 3)))).join(" ");
    comment = left || null;
  }
  const fee = signed !== null ? feeFor({ account_id, amount: signed, type, person_id, category_id }) : null;
  return { text: raw, type, amount: signed, currency, account_id, ...(ts ? { ts } : {}), ...(type === "saving" ? { counter_account_id } : {}), category_id, person_id, merchant: null, comment, fee, confidence, category_alternatives: alternatives, person_candidates, missing };
}
