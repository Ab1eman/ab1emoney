// Разбивки трат (отзыв владельца №20): группа / категория / место / человек за окно месяцев.
// Если ядро объявило features "breakdown" — берём GET /reports/breakdown; иначе считаем здесь из /operations
// (те же правила, что real_expenses ядра: type=expense, сумма = −amount_kgs, возвраты уменьшают).
// Места: ядро с feature "place" отдаёт op.place / op.place_key; до этого — простая нормализация банковских строк ниже.
import { apiGet, isMock } from "./api.js";
import { S, applyOps, hasFeature } from "./store.js";
import { addMonths, thisMonth, todayStr } from "./format.js";
import { catGroupCode } from "./cats.js";

/** Все операции месяца (страницами по 500; раньше лента брала только первые 100). */
export async function opsOfMonth(month) {
  if (isMock()) return (await apiGet("operations", { month })).items;
  let items = [], cursor = null, n = 0;
  do {
    const r = await apiGet("operations", cursor ? { month, limit: 500, cursor } : { month, limit: 500 });
    items = items.concat(r.items || []);
    cursor = r.next_cursor || null;
  } while (cursor && ++n < 20);
  return items;
}

// ------------------------------------------------------------------ места
// Сведение мест делает ядро (features "place": справочник мест, §4.15). Здесь — только запасной путь без правил:
// снимаем банковские приставки, номер филиала/кассы и адрес, чтобы «Кофейня-5 (центр)» и «Кофейня» совпали.
const PLACES = [];
const personLike = s => /^[А-ЯЁA-Z][А-ЯЁA-Zа-яёa-z-]+\s[А-ЯЁA-Z]\.(\s?[А-ЯЁA-Z]\.)?$/.test(s) || /\*{3}/.test(s) || /^\d{4,}\*+\d+$/.test(s);
const transferLike = s => /^(перевод|qr-перевод|cash in|oct \*)/i.test(s); // переводы людям и между счетами — не места
export function placeOf(op) {
  // ядро с features "place" сводит места само (справочник мест, §4.15): ключ непрозрачный m<id> / r<хеш>, none — без названия
  if (hasFeature("place")) {
    // строка без place_key (например, сырой «топ мест» отчёта) — ключа ядра у неё нет, своим ключом не подменяем
    return op.place_key && op.place_key !== "none" ? { key: op.place_key, name: op.place_name || op.merchant || "" } : null;
  }
  const m = (op.merchant || "").trim();
  if (!m || op.is_fee) return null;
  if (op.person_id && (personLike(m) || m === op.person_name)) return null;
  if (personLike(m) || transferLike(m)) return null;
  for (const [re, name] of PLACES) if (re.test(m)) return { key: name.toLowerCase(), name };
  const name = m.replace(/^(VTS|WL|POS|QR-платёж:|QR-платеж:)\s*\*?\s*/i, "").replace(/\s*\(.*$/, "").replace(/-?"\d+"/g, "")
    .replace(/,.*$/, "").replace(/\s+\d{6,}.*$/, "").replace(/\s+\d+[\s\d/.-]*$/, "").trim() || m; // «Электронный полис 2300… - 1729.74 сом» → «Электронный полис»
  return { key: name.toLowerCase(), name };
}

// ------------------------------------------------------------------ окно и фильтр
export const SCOPES = { group: "g", category: "c", place: "p", person: "person" };
export function scopeMatch(scope) {
  if (!scope) return () => true;
  if (scope.kind === "group") return o => o.group_code === scope.key;
  if (scope.kind === "category") return o => o.category_code === scope.key;
  if (scope.kind === "person") return o => o.person_id === Number(scope.key);
  if (scope.kind === "place") return o => placeOf(o)?.key === scope.key;
  return () => true;
}
const isExpense = o => o.type === "expense" && !o.deleted_at;
const spent = o => -o.amount_kgs;
function windowMonths(month, n, firstMonth) {
  const out = [];
  for (let i = n - 1; i >= 0; i--) { const m = addMonths(month, -i); if (!firstMonth || m >= firstMonth) out.push(m); }
  return out;
}
let firstMonthP = null;
export function firstMonth() {
  return (firstMonthP ||= apiGet("reports/months").then(r => r.items.map(x => x.month).sort()[0] || thisMonth()).catch(() => null));
}

/** Операции-расходы окна (с оверлеем — правки видны сразу). */
async function expensesOf(months) {
  const res = await Promise.all(months.map(m => opsOfMonth(m)));
  return res.flatMap((items, i) => applyOps(items, { month: months[i] })).filter(isExpense);
}

function series(ops, months) {
  const idx = new Map(months.map((m, i) => [m, i]));
  const s = months.map(() => 0);
  ops.forEach(o => { const i = idx.get(o.month); if (i !== undefined) s[i] += spent(o); });
  return s;
}
function topBy(ops, keyFn, months, limit = 30) {
  const map = new Map();
  for (const o of ops) {
    const k = keyFn(o); if (!k) continue;
    const e = map.get(k.key) || { ...k, total: 0, count: 0, ops: [] };
    e.total += spent(o); if (spent(o) > 0) e.count++; e.ops.push(o);
    if (!e.last_day || o.day > e.last_day) e.last_day = o.day;
    map.set(k.key, e);
  }
  return [...map.values()].filter(e => e.total !== 0).sort((a, b) => b.total - a.total).slice(0, limit)
    .map(({ ops: list, ...e }) => ({ ...e, avg: e.count ? Math.round(e.total / e.count) : 0, series: series(list, months) }));
}

/**
 * Разбивка. scope: null | {kind: group|category|place|person, key}. month — фокусный месяц, n — длина окна.
 * Форма ответа = GET /reports/breakdown (см. письмо B1).
 */
export async function breakdown(scope, { month = thisMonth(), n = 6 } = {}) {
  if (hasFeature("breakdown") && !isMock()) return fromBreakdown(scope, month, n);
  const fm = await firstMonth();
  const months = windowMonths(month, n, fm);
  if (!months.includes(month)) months.push(month);
  const prev = addMonths(month, -1);
  const needPrev = !months.includes(prev) && (!fm || prev >= fm);
  const all = await expensesOf(needPrev ? [prev, ...months] : months);
  const ops = all.filter(scopeMatch(scope));
  const inWin = ops.filter(o => months.includes(o.month));
  const sum = list => list.reduce((s, o) => s + spent(o), 0);
  const pos = inWin.filter(o => spent(o) > 0);
  const today = todayStr();
  const complete = months.filter(m => m < thisMonth());
  const monthOps = ops.filter(o => o.month === month);
  const daysIn = new Date(Number(month.slice(0, 4)), Number(month.slice(5)), 0).getDate();
  const daysGone = month === thisMonth() ? Number(today.slice(8)) : daysIn;
  const by_month = months.map(m => { const l = ops.filter(o => o.month === m); return { month: m, total: sum(l), count: l.filter(o => spent(o) > 0).length }; });
  const days = Array.from({ length: daysIn }, (_, i) => {
    const day = `${month}-${String(i + 1).padStart(2, "0")}`;
    const l = monthOps.filter(o => o.day === day);
    return { day, total: sum(l), count: l.length };
  });
  const by_weekday = Array.from({ length: 7 }, () => ({ total: 0, count: 0 }));
  const by_hour = Array.from({ length: 24 }, () => ({ total: 0, count: 0 }));
  pos.forEach(o => {
    const wd = (new Date(o.day + "T12:00:00").getDay() + 6) % 7, h = Number((o.ts || "").slice(11, 13));
    by_weekday[wd].total += spent(o); by_weekday[wd].count++;
    if (Number.isFinite(h)) { by_hour[h].total += spent(o); by_hour[h].count++; }
  });
  const total = sum(inWin);
  const month_total = sum(monthOps);
  const prevOps = ops.filter(o => o.month === prev);
  const prev_month_total = prevOps.length ? sum(prevOps) : null;
  const cTotals = complete.map(m => by_month.find(x => x.month === m)?.total || 0);
  const cats = topBy(inWin, o => o.category_code ? { key: o.category_code, code: o.category_code, name: o.category_name, group_code: o.group_code } : null, months, 50);
  cats.forEach(c => (c.share_pct = total ? Math.round((1000 * c.total) / total) / 10 : 0));
  return {
    source: "client", scope, month, months, total, count: pos.length, list_total: total, list_period: "window",
    avg_check: pos.length ? Math.round(sum(pos) / pos.length) : 0,
    avg_month: cTotals.length ? Math.round(cTotals.reduce((a, b) => a + b, 0) / cTotals.length) : null,
    avg_day: daysGone ? Math.round(month_total / daysGone) : 0,
    by_month, month_total, prev_month_total,
    delta_pct: prev_month_total ? Math.round((100 * (month_total - prev_month_total)) / prev_month_total) : null,
    days, by_weekday, by_hour,
    categories: cats,
    places: topBy(inWin, o => { const p = placeOf(o); return p && { ...p, category_code: o.category_code, group_code: o.group_code }; }, months, 300),
    people: topBy(inWin, o => (o.person_id ? { key: String(o.person_id), person_id: o.person_id, name: o.person_name } : null), months, 300),
    first_day: inWin.reduce((a, o) => (!a || o.day < a ? o.day : a), null),
    last_day: inWin.reduce((a, o) => (!a || o.day > a ? o.day : a), null),
    ops: inWin.sort((a, b) => (a.ts < b.ts ? 1 : -1)),
  };
}

// ------------------------------------------------------------------ ядро: общее
const monthEnd = m => `${m}-${String(new Date(Number(m.slice(0, 4)), Number(m.slice(5)), 0).getDate()).padStart(2, "0")}`;
function filterQuery(scope) {
  if (!scope) return {};
  return { [scope.kind]: scope.key };
}
/** История трат окна с теми же фильтрами (лента ядра, все страницы). */
async function historyOps(scope, from, to) {
  const q = { from: `${from}-01`, to: monthEnd(to), type: "expense", limit: 500, ...filterQuery(scope) };
  let items = [], cursor = null, n = 0;
  do {
    const r = await apiGet("operations", cursor ? { ...q, cursor } : q);
    items = items.concat(r.items || []); cursor = r.next_cursor || null;
  } while (cursor && ++n < 8);
  return applyOps(items).filter(isExpense).sort((a, b) => (a.ts < b.ts ? 1 : -1));
}
let merchantsP = null;
export function merchants({ fresh = false } = {}) {
  if (fresh) merchantsP = null;
  return (merchantsP ||= apiGet("merchants", { limit: 500 }, { fresh }).then(r => r.items || []).catch(() => []));
}
// ------------------------------------------------------------------ ядро: GET /reports/breakdown (contract.md §6.12; форма — как у клиентского счёта)
async function fromBreakdown(scope, month, n) {
  const fm = await firstMonth();
  const months = windowMonths(month, n, fm);
  if (!months.includes(month)) months.push(month);
  const [r, ops] = await Promise.all([
    apiGet("reports/breakdown", { month, from: months[0], to: month, ...filterQuery(scope) }),
    historyOps(scope, months[0], month).catch(() => null),
  ]);
  const places = (r.places || []).map(p => ({ ...p, key: p.place_key || p.key, name: p.place ?? p.name, category_code: p.category_code || null,
    group_code: p.group_code || (scope?.kind === "group" ? scope.key : null) }));
  return {
    ...r, source: "core", scope, months: (r.by_month || []).map(x => x.month),
    prev_to_date: r.prev_to_date_total != null,
    prev_month_total: r.prev_to_date_total ?? r.prev_month_total,
    delta_pct: r.prev_to_date_total != null && r.prev_to_date_total ? Math.round((100 * (r.month_total - r.prev_to_date_total)) / r.prev_to_date_total) : r.delta_pct,
    list_total: r.total, list_period: "window",
    categories: (r.categories || []).map(c => ({ ...c, key: c.code, group_code: c.group_code || S.catGroup.get(c.category_id)?.code || catGroupCode(c.code) })),
    places, places_count: r.places_count ?? places.length,
    people: (r.people || []).map(p => ({ ...p, key: String(p.person_id ?? p.key) })),
    ops,
  };
}
