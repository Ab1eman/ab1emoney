// Форматирование для интерфейса (contract.md §1.1: «12 345 сом», «28.11», «Ноябрь 2026»).
// Деньги в API — целые минорные единицы (тыйыны / центы), §4.1. Никаких float для хранения;
// здесь float только для вывода.

const NB = " ";        // неразрывный пробел между разрядами и перед «сом»
const MINUS = "−";     // типографский минус

/** 1234567 тыйын → "12 345,67"; копейки только если они есть. */
export function fmtNum(minor, { decimals = "auto" } = {}) {
  if (minor === null || minor === undefined || Number.isNaN(minor)) return "–";
  const neg = minor < 0;
  // без копеек — округляем до сома (12 344,93 → 12 345), а не отбрасываем
  const abs = decimals === 0 ? Math.round(Math.abs(minor) / 100) * 100 : Math.abs(Math.round(minor));
  const whole = Math.floor(abs / 100);
  const frac = abs % 100;
  const w = String(whole).replace(/\B(?=(\d{3})+(?!\d))/g, NB);
  let s = w;
  if (decimals === 2 || (decimals === "auto" && frac !== 0)) s += "," + String(frac).padStart(2, "0");
  return (neg ? MINUS : "") + s;
}

/** Округлить до целых сомов (для больших цифр) и отформатировать. */
export function fmtRound(minor) {
  if (minor === null || minor === undefined) return "–";
  return fmtNum(Math.round(minor / 100) * 100, { decimals: 0 });
}

/** Текст суммы: "12 345 сом", "$12,50", "−350 сом"; sign: true → "+5 000 сом". */
export function money(minor, { cur = "KGS", sign = false, round = false } = {}) {
  if (minor === null || minor === undefined) return "–";
  const body = round ? fmtRound(Math.abs(minor)) : fmtNum(Math.abs(minor));
  const pre = minor < 0 ? MINUS : (sign && minor > 0 ? "+" : "");
  if (cur === "USD") return `${pre}$${body}`;
  return `${pre}${body}${NB}сом`;
}

/** Курс rate_e4 (сом × 10 000) → "87,3" */
export function fmtRate(e4) {
  if (!e4) return "–";
  return String(Math.round(e4) / 10000).replace(".", ",");
}

/** Ввод с клавиатуры "1234,5" → тыйыны 123450. */
export function parseAmount(text) {
  if (text === null || text === undefined) return null;
  const t = String(text).replace(/\s| /g, "").replace(",", ".");
  if (!t || t === ".") return null;
  const v = Number(t);
  if (!Number.isFinite(v)) return null;
  return Math.round(v * 100);
}

/** тыйыны → строка для поля ввода "1234,5" (без разрядов). */
export function toInput(minor) {
  if (minor === null || minor === undefined) return "";
  const abs = Math.abs(minor);
  const w = Math.floor(abs / 100), f = abs % 100;
  return f ? `${w},${String(f).padStart(2, "0").replace(/0$/, "")}` : String(w);
}

export const MONTHS = ["Январь", "Февраль", "Март", "Апрель", "Май", "Июнь", "Июль", "Август", "Сентябрь", "Октябрь", "Ноябрь", "Декабрь"];
export const MONTHS_GEN = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября", "ноября", "декабря"];
export const MONTHS_SHORT = ["янв", "фев", "мар", "апр", "май", "июн", "июл", "авг", "сен", "окт", "ноя", "дек"];
export const WD = ["Вс", "Пн", "Вт", "Ср", "Чт", "Пт", "Сб"];
export const WD_LONG = ["воскресенье", "понедельник", "вторник", "среда", "четверг", "пятница", "суббота"];

/** "2026-11" → "Ноябрь 2026" */
export function fmtMonth(ym, { short = false } = {}) {
  if (!ym) return "";
  const [y, m] = ym.split("-").map(Number);
  return short ? `${MONTHS_SHORT[m - 1]} ${String(y).slice(2)}` : `${MONTHS[m - 1]} ${y}`;
}

/** "2026-11-28" → "28.11" (или "28.11.2025", если год не текущий) */
export function fmtDate(d, { year = "auto", today = todayStr() } = {}) {
  if (!d) return "";
  const [y, m, dd] = d.slice(0, 10).split("-");
  const showY = year === true || (year === "auto" && y !== today.slice(0, 4));
  return `${dd}.${m}${showY ? "." + y : ""}`;
}

/** "2026-11-30" → "Пн, 30 ноября" (+ "Сегодня"/"Вчера") */
export function fmtDay(d, { today = todayStr() } = {}) {
  const dt = new Date(d.slice(0, 10) + "T12:00:00");
  const t = new Date(today + "T12:00:00");
  const diff = Math.round((t - dt) / 86400000);
  const base = `${dt.getDate()} ${MONTHS_GEN[dt.getMonth()]}`;
  const yr = dt.getFullYear() !== t.getFullYear() ? ` ${dt.getFullYear()}` : "";
  if (diff === 0) return `Сегодня, ${base}`;
  if (diff === 1) return `Вчера, ${base}`;
  return `${WD[dt.getDay()]}, ${base}${yr}`;
}

/** "2026-12-04".."2026-12-06" → "4–6 дек" */
export function fmtWindow(from, to) {
  if (!from) return "";
  const a = new Date(from + "T12:00:00");
  if (!to || to === from) return `${a.getDate()} ${MONTHS_SHORT[a.getMonth()]}`;
  const b = new Date(to + "T12:00:00");
  if (a.getMonth() === b.getMonth()) {
    if (a.getDate() === 1 && b.getDate() === new Date(b.getFullYear(), b.getMonth() + 1, 0).getDate()) return `в ${MONTHS_SHORT[a.getMonth()]}`;
    return `${a.getDate()}–${b.getDate()} ${MONTHS_SHORT[a.getMonth()]}`;
  }
  return `${a.getDate()} ${MONTHS_SHORT[a.getMonth()]} – ${b.getDate()} ${MONTHS_SHORT[b.getMonth()]}`;
}

/** время "2026-11-30T20:15:19+06:00" → "20:15" */
export function fmtTime(ts) { return ts ? ts.slice(11, 16) : ""; }

/** Сегодня по Бишкеку (UTC+6) — "YYYY-MM-DD". На моках «сегодня» = 2026-12-01 (meta.now). */
let _todayOverride = null;
export function setToday(d) { _todayOverride = d; }
export function todayStr() {
  if (_todayOverride) return _todayOverride;
  const d = new Date(Date.now() + 6 * 3600 * 1000);
  return d.toISOString().slice(0, 10);
}
export function thisMonth() { return todayStr().slice(0, 7); }
/** Месяц, с которого открываются «Месяц» и разбивки без месяца в адресе: настройка «открывать» —
 *  текущий (по умолчанию, по Бишкеку) или последний полный. Выбранный вручную месяц живёт в адресе (Назад вернёт его). */
export function defaultMonth() {
  return localStorage.getItem("month_open") === "last_full" ? addMonths(thisMonth(), -1) : thisMonth();
}

/** Сейчас в +06:00: "2026-12-01T09:05:00+06:00" */
export function nowTs() {
  const t = todayStr();
  const d = new Date(Date.now() + 6 * 3600 * 1000);
  return `${t}T${d.toISOString().slice(11, 19)}+06:00`;
}

export function addMonths(ym, n) {
  const [y, m] = ym.split("-").map(Number);
  const d = new Date(y, m - 1 + n, 1);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`;
}

export function daysBetween(a, b) {
  return Math.round((new Date(b + "T12:00:00") - new Date(a + "T12:00:00")) / 86400000);
}

/** «1 день», «2 дня», «5 дней» */
export function plural(n, one, few, many) {
  const a = Math.abs(n) % 100, b = a % 10;
  if (a > 10 && a < 20) return many;
  if (b > 1 && b < 5) return few;
  if (b === 1) return one;
  return many;
}
export function days(n) { return `${n}${NB}${plural(n, "день", "дня", "дней")}`; }

export function pct(x, { sign = false } = {}) {
  if (x === null || x === undefined || !Number.isFinite(x)) return "–";
  const v = Math.round(x);
  return `${v > 0 && sign ? "+" : v < 0 ? MINUS : ""}${Math.abs(v)}%`;
}

export function initials(name) {
  if (!name) return "?";
  const parts = name.replace(/[^\p{L}\s'-]/gu, "").trim().split(/\s+/).filter(Boolean);
  if (!parts.length) return "?";
  if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
  return (parts[0][0] + parts[1][0]).toUpperCase();
}

/** Короткое имя: «Асанов Бакыт» → «Бакыт» (для подписи в сетке). */
export function shortName(name) {
  if (!name) return "";
  const p = name.trim().split(/\s+/);
  if (p.length === 2 && /^уулу$/i.test(p[1]) === false) {
    // «Фамилия Имя» из листа → имя; «Арман Осмонов» (имя первым) — эвристика по окончанию фамилии
    const surname = /(ов|ев|ова|ева|ин|ина|бек|беков|ский)$/i;
    if (surname.test(p[0]) && !surname.test(p[1])) return p[1];
    return p[0];
  }
  if (p.length >= 3 && /уулу|кызы/i.test(p[1])) return p[2];
  return p[0];
}

export function uuid() {
  if (crypto.randomUUID) return crypto.randomUUID();
  return "10000000-1000-4000-8000-100000000000".replace(/[018]/g, c =>
    (c ^ crypto.getRandomValues(new Uint8Array(1))[0] & 15 >> c / 4).toString(16));
}
