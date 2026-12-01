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
  food: "utensils", transport: "bus", family: "users", subs: "repeat", fun: "gamepad", shop: "bag",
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
const NAME_ICON = [[/квартир|аренд|жиль/, "home"], [/зарплат|оклад/, "briefcase"], [/компенсац|налог/, "receipt"], [/подарк|подарок/, "gift"],
  [/курс|обучен|академ/, "graduation"], [/подработ|проект|фриланс/, "puzzle"]];
export function registerMeta(groups = []) {
  META_GROUP.clear(); META_CAT.clear();
  groups.forEach(g => { META_GROUP.set(g.code, g); (g.categories || []).forEach(c => META_CAT.set(c.code, { ...c, group: g })); });
}
export function groupColor(code, fallback) { return GROUP_COLORS[code] || fallback || META_GROUP.get(code)?.color || "#8E98A6"; }
export function catIconName(code) {
  if (!code) return "box";
  if (CAT_ICON[code]) return CAT_ICON[code];
  const c = META_CAT.get(code), name = (c?.name || "").toLowerCase();
  const byName = NAME_ICON.find(([re]) => re.test(name));
  if (byName) return byName[1];
  return GROUP_ICON[code.split(".")[0]] || groupIconName(code.split(".")[0]) || "box";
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
