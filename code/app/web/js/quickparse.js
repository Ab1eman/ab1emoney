// Разбор свободного текста на клиенте (contract.md §5.6) — тот же смысл, что у POST /quick/parse.
// Работает на моках и без сети; при живом ядре строка ввода сначала спрашивает сервер.
import { S, feeFor, catByCode, allPeople } from "./store.js";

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
function startsEntry(piece) {
  const low = lowRu(piece), words = accountWords();
  for (const m of low.matchAll(AMOUNT_G)) {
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
  const text = String(piece || ""), low = lowRu(text), words = accountWords();
  let seen = 0;
  for (const m of low.matchAll(AMOUNT_G)) {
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
  const t = norm(raw);
  // ---- сумма
  let amount = null, currency = "KGS", amtText = "";
  // номер карты из счёта («кк 1234 300») суммой не считается — как в ядре
  const m = [...t.matchAll(/(\$\s*)?(\d{1,3}(?:[ ]\d{3})+(?:[.,]\d{1,2})?|\d+(?:[.,]\d{1,2})?)\s*(к(?![а-я])|k(?![a-z])|тыс\w*)?\s*(\$|usd|долл\w*)?/g)]
    .find(x => !(isCardTail(x[2]) && !x[1] && !x[3] && !x[4])) || null;
  if (m) {
    amtText = m[0];
    let v = Number(m[2].replace(/ /g, "").replace(",", "."));
    if (m[3]) v *= 1000;
    if (m[1] || m[4]) currency = "USD";
    amount = Math.round(v * 100);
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
  if (!account_id) {
    if (type === "loan_back" || type === "income") missing.push("account_id");
    else account_id = accId ?? S.meta.settings.default_account_id;
  }
  if (amount === null) missing.push("amount");
  if ((type === "expense" || type === "income") && !category_id) missing.push("category_id");
  if (needPerson && !person_id) missing.push("person_id");
  const signed = amount === null ? null : sign * amount;
  // ---- комментарий: остаток без служебных слов и имени
  let comment = null;
  if (type === "expense" || type === "income" || type === "for_other") {
    const pn = person_id ? stem(norm(people.find(p => p.id === person_id)?.display_name)) : "";
    const left = words.filter(w => !STOP.has(w) && !accountByWord(w) && !(pn && w.startsWith(pn.slice(0, 3)))).join(" ");
    comment = left || null;
  }
  const fee = signed !== null ? feeFor({ account_id, amount: signed, type, person_id, category_id }) : null;
  return { text: raw, type, amount: signed, currency, account_id, category_id, person_id, merchant: null, comment, fee, confidence, category_alternatives: alternatives, person_candidates, missing };
}
