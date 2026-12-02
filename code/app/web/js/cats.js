// Вид категорий и типов: тонкая иконка + цвет группы (волна 4 — иконки вместо эмодзи, отзыв владельца №8).
// Цвета групп — по коду группы (contract.md §4.3: B3 может менять в своём словаре по code), подобраны под
// палитру Obsidian Things (--color-*): читаются и на светлом, и на тёмном фоне.
import { glyph } from "./icons.js";

export const GROUP_COLORS = {
  food: "#E87D3E", transport: "#2E80F2", family: "#3EB47A", subs: "#9E86C8", fun: "#D6A43F",
  shop: "#E8913E", health: "#3EB4BF", comm: "#7F8C9C", gov: "#D9584A", bank: "#7A8699", edu: "#5B8DEF", other: "#8E98A6",
  travel: "#27A7D8", income: "#2FA866",
};

export const CAT_ICON = {
  "food.cafe": "utensils", "food.coffee": "coffee", "food.groceries": "cart", "food.treats": "gift",
  "transport.bus": "bus", "transport.taxi": "car",
  "family.parents": "users",
  "subs.other": "cloud",
  "fun.games": "gamepad", "fun.club": "monitor", "fun.other": "ticket",
  "shop.tech": "laptop", "shop.clothes": "shirt", "shop.other": "bag",
  "health.pharmacy": "pill", "health.care": "scissors", "health.doctors": "stethoscope",
  "comm.mobile": "smartphone",
  "gov.ip_tax": "landmark", "gov.other": "file",
  "bank.fee3": "percent", "bank.service": "bank",
  "edu.courses": "graduation",
  "other.cash": "banknote", "other.other": "box", "other.unsorted": "help", "other.review": "help",
  "travel.trips": "plane", "travel.flights": "plane",
  "income.salary": "briefcase", "income.micro": "puzzle", "income.family": "users", "income.interest": "trend", "income.other": "coins",
};
export const GROUP_ICON = {
  // у подписок — карта (регулярное списание), не стрелки: ⇄ — это «перевод между своими»
  food: "utensils", transport: "bus", family: "users", subs: "card", fun: "gamepad", shop: "bag",
  health: "pill", comm: "smartphone", gov: "landmark", bank: "bank", edu: "graduation", other: "box", travel: "plane", income: "coins",
};

/** Вид операций без категории — по типу (§4.6). icon — имя иконки; emoji — готовая иконка для шаблонов (историческое имя). */
const T = (icon, color, label, short) => ({ icon, color, label, short, get emoji() { return glyph(icon); } });
export const TYPE_VIEW = {
  expense:   T("receipt", "#7F8C9C", "Расход", "Расход"),
  income:    T("arrowDown", "#2FA866", "Доход", "Доход"),
  found:     T("found", "#3EB4BF", "Найдено (корректировка)", "Найдено"),
  transfer:  T("swap", "#7A8699", "Перевод между своими", "Перевод"),
  loan_out:  T("arrowUp", "#E5484D", "Займ выдан", "Дал в долг"),
  loan_back: T("arrowDown", "#2FA866", "Возврат займа", "Вернули"),
  my_debt:   T("handCoins", "#D6A43F", "Мой долг", "Мой долг"),
  for_other: T("user", "#9E86C8", "За другого", "За другого"),
  inflow:    T("inbox", "#3EB4BF", "Поступление от людей", "Поступление"),
  saving:    T("piggy", "#D86BA8", "Отложил", "Отложил"),
};

// Группы и категории не из дерева по умолчанию (свои у каждого пользователя) — вид из данных: эмодзи и цвет группы
// в базе, по названию категории — подходящая иконка. Заполняет store.loadMeta (registerMeta).
const META_GROUP = new Map(), META_CAT = new Map();
const EMOJI_ICON = { "💜": "heart", "❤": "heart", "❤️": "heart", "💞": "heart", "💕": "heart", "💖": "heart", "🏠": "home", "🏡": "home",
  "💰": "coins", "💵": "banknote", "🎁": "gift", "🚗": "car", "✈": "plane", "✈️": "plane", "🎓": "graduation", "💊": "pill", "🛍": "bag", "🛍️": "bag",
  "🍽": "utensils", "🍽️": "utensils", "☕": "coffee", "🐾": "heart", "👶": "heart", "📚": "graduation", "🏋": "heart", "🎮": "gamepad" };
// по общим словам в названии и подсказке категории (никаких названий сервисов и брендов)
const NAME_ICON = [[/квартир|аренд|жиль/, "home"], [/зарплат|оклад/, "briefcase"], [/компенсац|налог/, "receipt"], [/подарк|подарок/, "gift"],
  [/курс|обучен|академ|школ|academy|school|course/, "graduation"], [/подработ|проект|фриланс/, "puzzle"],
  [/(^|[^а-яa-z])(ии|ai)([^а-яa-z]|$)|нейросет|ассистент|чат-?бот/, "bot"], [/диск|облак|хранилищ|бэкап|резервн|хостинг|сервер|домен/, "cloud"],
  [/игр|гейм|game/, "gamepad"], [/кино|фильм|сериал|видео|стрим/, "ticket"], [/связь|интернет|мобильн/, "smartphone"]];
export function registerMeta(groups = [], iconList = null) {
  if (Array.isArray(iconList) && iconList.length) { CHOICES = iconList; CHOICE_SET = new Set(iconList); }
  META_GROUP.clear(); META_CAT.clear();
  groups.forEach(g => { META_GROUP.set(g.code, g); (g.categories || []).forEach(c => META_CAT.set(c.code, { ...c, group: g })); });
}
// Цвет группы: выбранный в приложении (из палитры ниже) или цвет своей группы — из данных; у групп дерева по умолчанию
// в базе лежат цвета начального набора — для них палитра B3 (читается на светлом и тёмном), пока пользователь не выбрал свой.
// B7 (Q: «цвет применялся только из палитры»): работает ЛЮБОЙ выбранный цвет — палитра или свой (#RRGGBB). «По умолчанию»
// узнаётся по цветам начального набора из базы (SEED_COLORS, services/bootstrap.py): у групп дерева по умолчанию они
// заменяются палитрой B3, у своих групп — остаются как есть.
export const PALETTE_SET = new Set(Object.values(GROUP_COLORS).map(c => c.toLowerCase()));
const SEED_COLORS = new Set(["#e07a5f", "#3d85c6", "#6aa84f", "#8e7cc3", "#f1c232", "#e69138", "#45818e", "#999999",
  "#a61c00", "#666666", "#0b5394", "#16a085", "#b7b7b7", "#38761d", "#c27ba0"]);
const HEX6 = /^#[0-9a-f]{6}$/i;
/** выбран ли цвет группы в приложении (иначе — «по умолчанию» = цвета начального набора и пусто) */
export function isChosenColor(c) { return HEX6.test(String(c || "")) && !SEED_COLORS.has(String(c).toLowerCase()); }
export const isPaletteColor = isChosenColor;          // прежнее имя: теперь это «любой выбранный цвет», не только палитра
export function groupColor(code, fallback) {
  const fb = typeof fallback === "string" && fallback.startsWith("#") ? fallback : "";
  const data = (META_GROUP.get(code)?.color || fb).toLowerCase();
  if (isChosenColor(data)) return data;
  if (data && !GROUP_COLORS[code]) return data;
  return GROUP_COLORS[code] || data || fallback || "#8E98A6";
}
/** Код группы категории — из дерева (после переезда категории в другую группу начало кода с группой не совпадает). */
export function catGroupCode(code) { return META_CAT.get(code)?.group?.code || (code || "").split(".")[0]; }
/** Значки, которые можно выбрать категории: список ядра (meta.category_icons — сверен с icons.js тестом ядра);
 *  если ядро старое и списка нет — этот запасной. */
const FALLBACK_CHOICES = ["utensils", "coffee", "cart", "gift", "bus", "car", "plane", "home", "users", "user", "heart", "pill",
  "stethoscope", "scissors", "shirt", "bag", "laptop", "monitor", "smartphone", "phone", "bot", "gamepad",
  "ticket", "cloud", "graduation", "landmark", "bank", "card", "banknote", "coins", "wallet", "wallet2",
  "handCoins", "piggy", "percent", "receipt", "briefcase", "puzzle", "trend", "chart", "target", "zap",
  "star", "sparkle", "shield", "lock", "clock", "calendar", "bell", "bulb", "camera", "file", "folder",
  "archive", "inbox", "send", "repeat", "leaf", "box", "found", "help", "sun", "moon"];
let CHOICES = FALLBACK_CHOICES, CHOICE_SET = new Set(CHOICES);
export function iconChoices() { return CHOICES; }
/** Значок категории: свой (categories.icon, главнее всего) → по умолчанию. */
export function catIconName(code) {
  const own = code && META_CAT.get(code)?.icon;
  return own && CHOICE_SET.has(own) ? own : catDefaultIcon(code);
}
/** Значок «по умолчанию» (когда свой не выбран): по коду дерева, по словам, по группе. */
export function catDefaultIcon(code) {
  if (!code) return "box";
  if (CAT_ICON[code]) return CAT_ICON[code];
  const c = META_CAT.get(code), low = s => (s || "").toLowerCase().replace(/ё/g, "е");
  const pick = text => NAME_ICON.find(([re]) => re.test(text))?.[1];
  // порядок: название категории → значок своей группы из базы → подсказка категории → значок группы по умолчанию
  const gcode = catGroupCode(code);
  return pick(low(c?.name)) || (!GROUP_ICON[gcode] && groupIconName(gcode)) || pick(low(c?.hint)) || GROUP_ICON[gcode] || "box";
}
function groupIconName(gcode) { const e = META_GROUP.get(gcode)?.icon; return e ? EMOJI_ICON[e] || EMOJI_ICON[e.replace(/️/g, "")] || null : null; }
/** Историческое имя: раньше эмодзи, теперь — иконка категории для вставки в шаблон. */
export function catEmoji(code) { return glyph(catIconName(code)); }
export const GROUP_EMOJI = new Proxy({}, { get: (_, code) => { if (typeof code !== "string") return ""; const n = GROUP_ICON[code] || groupIconName(code); return n ? glyph(n) : ""; } });
export const CAT_EMOJI = CAT_ICON;

/** Вид операции: {icon, emoji, color} */
export function opView(op) {
  if (op.category_code) return { icon: catIconName(op.category_code), emoji: catEmoji(op.category_code), color: groupColor(op.group_code) };
  const t = TYPE_VIEW[op.type] || TYPE_VIEW.expense;
  return { icon: t.icon, emoji: t.emoji, color: t.color };
}
