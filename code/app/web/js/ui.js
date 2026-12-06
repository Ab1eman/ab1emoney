// Маленький помощник рендера и общие блоки дизайн-системы: html-шаблоны с экранированием,
// суммы, иконки категорий, аватары, строки списков, тосты, листы снизу, пустые состояния, скелетоны.
import { icon } from "./icons.js";
import { money, fmtNum, initials } from "./format.js";
import { catEmoji, groupColor, catGroupCode } from "./cats.js";
import { tg } from "./tg.js";

// ------------------------------------------------------------------ html
class Raw { constructor(s) { this.s = s; } toString() { return this.s; } }
export const raw = s => new Raw(s ?? "");
const ESC = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
export const esc = s => String(s).replace(/[&<>"']/g, c => ESC[c]);
function str(v) {
  if (v === null || v === undefined || v === false || v === true) return "";
  if (v instanceof Raw) return v.s;
  if (typeof v === "object" && typeof v.__html === "string") return v.__html; // иконка glyph()
  if (Array.isArray(v)) return v.map(str).join("");
  return esc(String(v));
}
/** html`<b>${текст}</b>` — значения экранируются, raw()/вложенные html — нет. */
export function html(strings, ...vals) {
  let out = "";
  strings.forEach((s, i) => { out += s; if (i < vals.length) out += str(vals[i]); });
  return new Raw(out);
}
/** Перерисовать точечно: тот же HTML — ничего не трогаем; иначе меняем только отличающиеся узлы (morph), а не весь
 *  экран — прокрутка, фокус, нажатая кнопка и введённый текст остаются; числа с data-tween меняются плавно. */
export function render(el, view) {
  const s = str(view);
  if (el.__h === s && el.childNodes.length) return el;
  el.__h = s;
  if (!el.childNodes.length) { el.innerHTML = s; return el; }
  const t = document.createElement("template");
  t.innerHTML = s;
  morph(el, t.content);
  return el;
}
const keep = n => n.nodeType === 1 && n.classList.contains("hs-arrow"); // стрелки рядов ставит hscroll.js
// классы и атрибуты, которые ставит сам JS (не шаблон) — morph их не стирает
const KEEP_CLS = new Set(["hs-l", "hs-r", "tweening", "hl", "has-hl", "fx-on"]); // + подсветка графиков (chartfx.js)
const KEEP_ATTR = new Set(["aria-busy"]);
function morph(from, to) {
  const a = [...from.childNodes].filter(n => !keep(n));
  const b = [...to.childNodes];
  const tail = [...from.childNodes].find(n => keep(n) && n.classList.contains("r")) || null;
  for (let i = 0; i < b.length; i++) {
    const na = a[i], nb = b[i];
    if (!na) { from.insertBefore(nb.cloneNode(true), tail); continue; }
    if (na.nodeType !== nb.nodeType || (na.nodeType === 1 && na.tagName !== nb.tagName)) { from.replaceChild(nb.cloneNode(true), na); continue; }
    if (na.nodeType !== 1) { if (na.nodeValue !== nb.nodeValue) na.nodeValue = nb.nodeValue; continue; }
    // SVG тоже точечно: столбики и линии графиков меняют атрибуты на месте — CSS-переходы плавно переводят их к новым
    // значениям (смена месяца/периода), а не рисуются заново; если строение другое — узел заменится выше по типу
    if (na.namespaceURI === "http://www.w3.org/2000/svg" && na.tagName === "svg" && na.childElementCount !== nb.childElementCount) { from.replaceChild(nb.cloneNode(true), na); continue; }
    syncAttrs(na, nb);
    if (na.tagName === "INPUT" || na.tagName === "TEXTAREA") { syncField(na, nb); continue; }
    morph(na, nb);
    if (na.tagName === "SELECT" && document.activeElement !== na) {
      const o = nb.querySelector("option[selected]") || nb.querySelector("option");
      if (o) { const v = o.getAttribute("value") ?? o.textContent; if (na.value !== v) na.value = v; }
    }
  }
  for (let i = b.length; i < a.length; i++) a[i].remove();
}
function syncAttrs(na, nb) {
  const tw = na.hasAttribute("data-tween") ? na.getAttribute("data-val") : null;
  for (const { name } of [...na.attributes]) if (!nb.hasAttribute(name) && !KEEP_ATTR.has(name)) na.removeAttribute(name);
  for (const { name, value } of [...nb.attributes]) {
    if (name === "class") { const live = [...na.classList].filter(c => KEEP_CLS.has(c)); const v = live.length ? `${value} ${live.join(" ")}` : value; if (na.getAttribute("class") !== v) na.setAttribute("class", v); continue; }
    if (na.getAttribute(name) !== value) na.setAttribute(name, value);
  }
  if (tw !== null && nb.getAttribute("data-val") !== tw) queueMicrotask(() => tween(na, Number(tw), Number(nb.getAttribute("data-val"))));
}
function syncField(na, nb) {
  if (na.type === "checkbox" || na.type === "radio") { const c = nb.hasAttribute("checked"); if (na.checked !== c) na.checked = c; return; }
  if (document.activeElement === na) return; // не мешаем печатать
  const v = nb.tagName === "TEXTAREA" ? nb.textContent : (nb.getAttribute("value") ?? "");
  if (na.value !== v) na.value = v;
}
/** Плавная смена числа (тыйыны → «12 345»): первый текстовый узел элемента. */
function tween(el, from, to) {
  if (!Number.isFinite(from) || !Number.isFinite(to) || from === to || matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  const node = [...el.childNodes].find(n => n.nodeType === 3 && n.nodeValue.trim());
  if (!node) return;
  const t0 = performance.now(), dur = 450, id = (el.__tw = (el.__tw || 0) + 1);
  el.classList.add("tweening");
  (function step(now) {
    if (el.__tw !== id) return; // началась новая смена — старая не мешает
    const k = Math.min(1, (now - t0) / dur), e = 1 - Math.pow(1 - k, 3);
    node.nodeValue = fmtNum(Math.round((from + (to - from) * e) / 100) * 100, { decimals: 0 }) + (node.nodeValue.endsWith(" ") ? " " : "");
    if (k < 1) requestAnimationFrame(step); else el.classList.remove("tweening");
  })(t0);
}
export const $ = (sel, root = document) => root.querySelector(sel);
export const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
export const ico = (name, opts) => raw(icon(name, opts));

/** Делегирование: on(root, "click", "[data-act]", (el, e) => …) */
// Одно действие — один раз: пока асинхронный обработчик кнопки работает, повторные нажатия на «ту же» кнопку
// (то же data-act/data-* даже после перерисовки) игнорируются; кнопка помечается aria-busy.
const busy = new Set();
const actKey = t => [t.dataset.act, t.dataset.key, t.dataset.id, t.dataset.val, t.dataset.k, t.dataset.cat, t.dataset.person, (t.getAttribute("class") || "").split(" ")[0]].join("|");
export function on(root, type, sel, fn) {
  const h = e => {
    const t = e.target.closest?.(sel);
    if (!t || !root.contains(t)) return;
    if (type !== "click") return fn(t, e);
    if (t.disabled || t.getAttribute("aria-disabled") === "true") return;
    const k = actKey(t);
    if (busy.has(k)) return;
    const r = fn(t, e);
    if (r && typeof r.then === "function") {
      busy.add(k); t.setAttribute("aria-busy", "true");
      r.finally(() => { busy.delete(k); t.removeAttribute("aria-busy"); }).catch(() => {});
    }
  };
  root.addEventListener(type, h);
  return () => root.removeEventListener(type, h);
}

// ------------------------------------------------------------------ блоки
/** Сумма: <span class="amt neg">−350<small> сом</small></span> */
export function amt(minor, { cur = "KGS", sign = true, cls = "", round = false, color = true } = {}) {
  if (minor === null || minor === undefined) return html`<span class="amt muted ${cls}">–</span>`;
  const tone = !color ? "" : minor > 0 ? "pos" : minor < 0 ? "" : "zero";
  const s = money(minor, { cur, sign, round });
  if (cur === "USD") return html`<span class="amt ${tone} ${cls}">${s}</span>`;
  const [n] = s.split(" сом");
  return html`<span class="amt ${tone} ${cls}">${n}<small>&nbsp;сом</small></span>`;
}

/** Иконка категории: эмодзи в круге цвета группы. */
export function catIco(code, groupCode, { size = 40, emoji, color } = {}) {
  const c = color || groupColor(groupCode || catGroupCode(code));
  const e = emoji || catEmoji(code);
  return html`<span class="cat-ico" style="--c:${c};--s:${size}px">${e}</span>`;
}

const AV_COLORS = ["#F0784F", "#3D85C6", "#C25BA0", "#4FAF5A", "#8E6CE0", "#E9B61C", "#F08C2E", "#2E9AA6", "#2E6BD1", "#B2412A"];
export function avatarColor(name) {
  let h = 0; for (const ch of name || "") h = (h * 31 + ch.charCodeAt(0)) >>> 0;
  return AV_COLORS[h % AV_COLORS.length];
}
export function avatar(name, photo, { size = 44, ring = "" } = {}) {
  if (photo) return html`<span class="avatar ${ring}" style="--s:${size}px"><img src="${photo}" alt="" loading="lazy"></span>`;
  return html`<span class="avatar ${ring}" style="--s:${size}px;--c:${avatarColor(name)}">${initials(name)}</span>`;
}

/** Строка списка. */
export function row({ lead, title, sub, side, sideSub, act, attrs = "", cls = "", chevron = false }) {
  return html`<div class="row ${cls}" ${act ? raw(`data-act="${esc(act)}"`) : ""} ${raw(attrs)} ${act ? raw('role="button" tabindex="0"') : ""}>
    ${lead ? html`<div class="row-lead">${lead}</div>` : ""}
    <div class="row-main"><div class="row-title">${title}</div>${sub ? html`<div class="row-sub">${sub}</div>` : ""}</div>
    ${side !== undefined && side !== null ? html`<div class="row-side">${side}${sideSub ? html`<div class="row-sub">${sideSub}</div>` : ""}</div>` : ""}
    ${chevron ? html`<span class="row-chev">${ico("chevR", { size: 18 })}</span>` : ""}
  </div>`;
}

// пустые состояния: вместо эмодзи — тонкая иконка того же смысла
const EMPTY_ICON = { "🔒": "lock", "😵": "alert", "✅": "checkCircle", "📡": "cloudOff", "🔍": "search", "🗒️": "list", "🌱": "sparkle", "🤝": "handCoins", "🎉": "sparkle",
  "🤷": "help", "📒": "history", "🛍️": "bag", "☕": "coffee", "🎯": "target", "✨": "sparkle", "🗓️": "calendar", "🌤️": "sparkle" };
export function empty({ emoji = "🌤️", title, text, action }) {
  const art = typeof emoji === "string" ? raw(icon(EMPTY_ICON[emoji] || "sparkle", { size: 40, stroke: 1.5 })) : emoji;
  return html`<div class="empty"><div class="empty-art">${art}</div><div class="empty-title">${title}</div>
    ${text ? html`<div class="empty-text">${text}</div>` : ""}${action || ""}</div>`;
}

export function skeletonRows(n = 6) {
  return html`<div class="card list">${Array.from({ length: n }, () => html`<div class="row"><div class="row-lead"><span class="skel skel-circle"></span></div>
    <div class="row-main"><span class="skel skel-line" style="width:${50 + Math.random() * 35}%"></span><span class="skel skel-line sm" style="width:${25 + Math.random() * 25}%"></span></div>
    <div class="row-side"><span class="skel skel-line" style="width:64px"></span></div></div>`)}</div>`;
}
export function skeletonHero() {
  return html`<div class="card hero-skel"><span class="skel skel-line sm" style="width:40%"></span><span class="skel skel-line xl" style="width:70%"></span><span class="skel skel-line" style="width:55%"></span></div>`;
}

export function seg(name, options, value) {
  return html`<div class="seg" role="tablist" data-seg="${name}">${options.map(o => html`<button type="button" class="seg-btn ${o.value === value ? "on" : ""}" data-val="${o.value}" role="tab" aria-selected="${o.value === value}">${o.label}${o.badge ? html`<span class="seg-badge">${o.badge}</span>` : ""}</button>`)}</div>`;
}

export function chip(label, { on = false, act = "", val = "", emoji = "", color = "", cls = "", attrs = "" } = {}) {
  return html`<button type="button" class="chip ${on ? "on" : ""} ${cls}" ${act ? raw(`data-act="${esc(act)}"`) : ""} data-val="${val}" ${color ? raw(`style="--c:${esc(color)}"`) : ""} ${raw(attrs)}>${emoji ? html`<span class="chip-emoji">${emoji}</span>` : ""}<span class="chip-l">${label}</span></button>`;
}

export function toggle(name, checked, { label = "", sub = "" } = {}) {
  return html`<label class="switch-row"><span class="switch-text"><span>${label}</span>${sub ? html`<small>${sub}</small>` : ""}</span>
    <span class="switch"><input type="checkbox" name="${name}" ${checked ? raw("checked") : ""}><span class="switch-track"><span class="switch-thumb"></span></span></span></label>`;
}

export function bar(pctVal, { state = "ok", color = "" } = {}) {
  const w = Math.max(0, Math.min(100, pctVal));
  return html`<div class="bar ${state}"><div class="bar-fill" style="width:${w}%;${color ? `background:${color}` : ""}"></div></div>`;
}

export function badge(text, kind = "") { return html`<span class="badge ${kind}">${text}</span>`; }

export function sectionTitle(text, action) {
  return html`<div class="sec-title"><span>${text}</span>${action || ""}</div>`;
}

// ------------------------------------------------------------------ тосты
let toastHost;
export function toast(text, { action, onAction, timeout = 4000, kind = "" } = {}) {
  if (!toastHost) { toastHost = document.createElement("div"); toastHost.className = "toasts"; document.body.appendChild(toastHost); }
  const el = document.createElement("div");
  el.className = `toast ${kind}`;
  el.setAttribute("role", "status");
  render(el, html`<span class="toast-ico">${ico(kind === "err" ? "alert" : kind === "off" ? "cloudOff" : "checkCircle", { size: 20 })}</span>
    <span class="toast-text">${text}</span>${action ? html`<button type="button" class="toast-act">${action}</button>` : ""}
    ${timeout > 1500 && action ? html`<span class="toast-timer" style="animation-duration:${timeout}ms"></span>` : ""}`);
  toastHost.appendChild(el);
  requestAnimationFrame(() => el.classList.add("in"));
  let done = false;
  const close = () => { if (done) return; done = true; el.classList.remove("in"); setTimeout(() => el.remove(), 250); };
  el.querySelector(".toast-act")?.addEventListener("click", () => { tg.haptic("light"); onAction?.(); close(); });
  setTimeout(close, timeout);
  return close;
}

// ------------------------------------------------------------------ листы снизу
const sheets = [];
// блокировка прокрутки страницы под шторками: body фиксируется на текущей позиции, после закрытия — возврат туда же
let lockedY = null;
function lockScroll() {
  if (lockedY !== null) return;
  lockedY = window.scrollY;
  document.body.style.top = `-${lockedY}px`;
  document.body.classList.add("sheet-lock");
}
function unlockScroll() {
  if (lockedY === null) return;
  const y = lockedY; lockedY = null;
  document.body.classList.remove("sheet-lock");
  document.body.style.top = "";
  window.scrollTo(0, y);
}
// Системная «Назад» (телефон, браузер) при открытой шторке закрывает только шторку: пока открыта хоть одна шторка,
// в истории есть одна служебная запись (state.sheet). «Назад» снимает её → popstate → закрыть верхнюю шторку
// (если остались ещё — запись ставится заново). Закрыли шторку сами (крестик, фон, свайп, Telegram «Назад») —
// служебную запись убираем после этого тика, если за это время не открылась новая шторка и экран не сменился.
let sheetEntry = false, popClosing = false, dropTimer = 0;
function pushSheetEntry() {
  clearTimeout(dropTimer);
  if (sheetEntry) return;
  try { history.pushState({ ...(history.state || {}), sheet: true }, ""); sheetEntry = true; } catch {}
}
function dropSheetEntry() {
  if (!sheetEntry || popClosing) return;
  const hash = location.hash;
  clearTimeout(dropTimer);
  dropTimer = setTimeout(() => {
    if (sheets.length || !sheetEntry) return;
    sheetEntry = false;
    if (location.hash === hash && history.state?.sheet) history.back();
  }, 0);
}
/** Q №22: сменить экран из открытой шторки без лишней записи истории. Служебная запись шторки (того же адреса) при обычном
 *  переходе осталась бы между экранами — «Назад» один раз уходил бы впустую. Закрываем все шторки, снимаем запись
 *  (history.back), и только после popstate выполняем переход. */
export function closeSheetsThen(then) {
  if (!sheets.length) { then(); return; }
  clearTimeout(dropTimer);
  const had = sheetEntry && history.state?.sheet;
  popClosing = true;
  try { while (sheets.length) sheets[sheets.length - 1].close("back"); } finally { popClosing = false; }
  sheetEntry = false;
  if (!had) { then(); return; }
  let done = false;
  const once = () => { if (done) return; done = true; clearTimeout(t); window.removeEventListener("popstate", once); then(); };
  const t = setTimeout(once, 400);                     // popstate не пришёл (бывает в Telegram) — не зависаем
  window.addEventListener("popstate", once);
  history.back();
}
window.addEventListener("popstate", () => {
  if (!sheetEntry || history.state?.sheet) return;   // не наша запись / мы всё ещё на ней
  sheetEntry = false;
  if (!sheets.length) return;
  popClosing = true;
  try { sheets[sheets.length - 1].close("back"); } finally { popClosing = false; }
  if (sheets.length) pushSheetEntry();
});
// ------------------------------------------------------------------ режим «только просмотр» в листах (T2-3 = T3-1)
// В чужом бюджете (класс .ro на <html>, ставит accounts.js) любой лист — карточка: поля только для чтения, кнопки записи
// скрыты (CSS .ro-sheet), нажатия на них не доходят до обработчиков. Листы, которые ничего не пишут в бюджет (фильтры,
// выбор бюджета, свой аккаунт, «Доступ»), открываются с roOk: true. Запрет по умолчанию: новый лист записи без пометки
// в режиме просмотра всё равно ничего не запишет.
const isRo = () => document.documentElement.classList.contains("ro");
// что в листе только для чтения остаётся нажимаемым: закрыть, ноги перевода и строки операций (открывают карточку), ссылки
const RO_PASS = "[data-close], .ro-keep, [data-leg], [data-act=op], [data-act=xfer], [data-act=nav], [data-href], a[href]";
const RO_HIT = "button, [role=button], label.switch-row, .chip, .pick, .key, .seg-btn";
export function roLock(root) {
  root.querySelectorAll("input, select, textarea").forEach(f => {
    if (f.closest(".ro-keep")) return;
    const lock = f.matches("select, input[type=checkbox], input[type=radio], input[type=date], input[type=time], input[type=month], input[type=file], input[type=range]");
    if (lock) { if (!f.disabled) f.disabled = true; }
    else if (!f.readOnly) f.readOnly = true;
  });
}
function roGuard(e) {
  const t = e.target.closest?.(RO_HIT);
  if (!t || t.closest(RO_PASS)) return;
  e.preventDefault(); e.stopImmediatePropagation();
}

export function openSheet({ title, body, cls = "", onMount, onClose, footer, full = false, roOk = false }) {
  const ro = !roOk && isRo();
  const wrap = document.createElement("div");
  wrap.className = `sheet-wrap ${cls} ${ro ? "ro-sheet" : ""}`;
  render(wrap, html`<div class="sheet-backdrop" data-close></div>
    <section class="sheet ${full ? "full" : ""}" role="dialog" aria-modal="true" aria-label="${title || ""}">
      <div class="sheet-handle" data-drag><span></span></div>
      ${title ? html`<header class="sheet-head"><h2>${title}</h2>${ro ? html`<span class="badge ro-badge">${ico("eye", { size: 14 })} просмотр</span>` : ""}<button type="button" class="icon-btn" data-close aria-label="Закрыть">${ico("x")}</button></header>` : ""}
      <div class="sheet-body"></div>
      ${footer ? html`<footer class="sheet-foot">${footer}</footer>` : ""}
    </section>`);
  document.body.appendChild(wrap);
  const bodyEl = wrap.querySelector(".sheet-body");
  if (ro) {
    // раньше всех обработчиков листа (они висят на body/sheet ниже по дереву) — нажатие на запись гасится здесь
    wrap.addEventListener("click", roGuard, true);
    wrap.addEventListener("change", e => { if (e.target.closest?.("input, select, textarea") && !e.target.closest(".ro-keep")) e.stopImmediatePropagation(); }, true);
    // перерисовки листа (morph снимает disabled/readonly, которых нет в шаблоне) — заново запереть поля
    new MutationObserver(() => roLock(wrap)).observe(wrap, { childList: true, subtree: true, attributes: true, attributeFilter: ["disabled", "readonly"] });
  }
  if (body) render(bodyEl, typeof body === "function" ? body() : body);
  if (ro) roLock(wrap);
  const sheet = wrap.querySelector(".sheet");
  const prevFocus = document.activeElement;
  let closed = false;
  const api = {
    el: sheet, body: bodyEl, wrap,
    close(reason) {
      if (closed) return; closed = true;
      wrap.classList.remove("in");
      const i = sheets.indexOf(api); if (i >= 0) sheets.splice(i, 1);
      if (!sheets.length) { unlockScroll(); dropSheetEntry(); }
      tg.syncBack();
      setTimeout(() => wrap.remove(), 260);
      // фокус — туда, откуда открыли (клавиатура на ПК не теряет место)
      if (!sheets.length && prevFocus?.isConnected && wrap.contains(document.activeElement)) { try { prevFocus.focus({ preventScroll: true }); } catch {} }
      onClose?.(reason);
    },
    render(view) { render(bodyEl, view); },
  };
  wrap.addEventListener("click", e => { if (e.target.closest("[data-close]")) api.close("x"); });
  // T6-4: Tab не уходит из листа в страницу под ним — по кругу внутри верхнего листа
  api.trap = e => {
    const f = [...sheet.querySelectorAll('a[href], button, input, select, textarea, [tabindex]:not([tabindex="-1"])')]
      .filter(x => !x.disabled && x.getClientRects().length && getComputedStyle(x).visibility !== "hidden");
    if (!f.length) { e.preventDefault(); return; }
    const first = f[0], last = f[f.length - 1], a = document.activeElement;
    if (e.shiftKey && (a === first || !sheet.contains(a))) { e.preventDefault(); last.focus(); }
    else if (!e.shiftKey && (a === last || !sheet.contains(a))) { e.preventDefault(); first.focus(); }
  };
  // Enter в поле листа = главная кнопка («Сохранить», «Готово»); в многострочном тексте — Ctrl+Enter
  wrap.addEventListener("keydown", e => {
    if (e.key !== "Enter" || e.isComposing || e.defaultPrevented) return;
    const t = e.target;
    if (!t.matches?.("input:not([type=checkbox]):not([type=file]), select, textarea")) return;
    if (t.matches("textarea") && !(e.ctrlKey || e.metaKey)) return;
    const btn = sheet.querySelector("[data-ok], .sheet-foot .btn-primary, .sheet-body .btn-primary");
    if (btn && !btn.disabled) { e.preventDefault(); btn.click(); }
  });
  // свайп вниз: за ручку и заголовок — всегда; за содержимое — когда оно прокручено к началу и тянут вниз
  let y0 = null, t0 = 0, dy = 0, fromBody = false, dragging = false;
  const handleEl = wrap.querySelector("[data-drag]");
  const canDrag = () => handleEl && getComputedStyle(handleEl).display !== "none"; // на компьютере шторка по центру, без ручки — свайпа нет
  const start = (y, inBody) => { if (!canDrag()) return; y0 = y; t0 = performance.now(); dy = 0; fromBody = inBody; dragging = !inBody; };
  const moveTo = y => {
    if (y0 === null) return false;
    const d = y - y0;
    if (!dragging) { if (d > 6 && bodyEl.scrollTop <= 0) { dragging = true; y0 = y; } else { if (d < -6) y0 = null; return false; } }
    dy = Math.max(0, y - y0); sheet.style.transition = "none"; sheet.style.transform = `translateY(${dy}px)`; return true;
  };
  const end = () => {
    if (y0 === null && !dragging) return;
    const fast = dy > 40 && dy / Math.max(1, performance.now() - t0) > 0.6;
    y0 = null; sheet.style.transition = ""; sheet.style.transform = "";
    if (dragging && (dy > Math.min(120, sheet.offsetHeight * 0.25) || fast)) api.close("swipe");
    dragging = false; dy = 0;
  };
  const grip = [handleEl, wrap.querySelector(".sheet-head")].filter(Boolean);
  grip.forEach(g => {
    g.addEventListener("pointerdown", e => { if (e.target.closest("button")) return; start(e.clientY, false); try { g.setPointerCapture?.(e.pointerId); } catch {} });
    g.addEventListener("pointermove", e => moveTo(e.clientY));
    g.addEventListener("pointerup", end); g.addEventListener("pointercancel", end);
  });
  bodyEl.addEventListener("touchstart", e => { if (e.touches.length === 1 && bodyEl.scrollTop <= 0) start(e.touches[0].clientY, true); }, { passive: true });
  bodyEl.addEventListener("touchmove", e => { if (fromBody && moveTo(e.touches[0].clientY) && e.cancelable) e.preventDefault(); }, { passive: false });
  bodyEl.addEventListener("touchend", () => { if (fromBody) end(); }); bodyEl.addEventListener("touchcancel", () => { if (fromBody) end(); });
  // фон под шторкой не прокручивается (iOS и Telegram прокручивают body сквозь фиксированный слой)
  wrap.querySelector(".sheet-backdrop").addEventListener("touchmove", e => { if (e.cancelable) e.preventDefault(); }, { passive: false });
  if (!sheets.length) lockScroll();
  pushSheetEntry();
  sheets.push(api);
  requestAnimationFrame(() => wrap.classList.add("in"));
  tg.syncBack();
  onMount?.(bodyEl, api);
  // фокус в лист (если onMount не поставил его в поле) — Tab и экранный диктор начинают с листа
  if (!sheet.contains(document.activeElement)) { sheet.tabIndex = -1; try { sheet.focus({ preventScroll: true }); } catch {} }
  return api;
}
export function topSheet() { return sheets[sheets.length - 1]; }
export function closeTopSheet() { const s = topSheet(); if (s) { s.close("back"); return true; } return false; }
export function sheetCount() { return sheets.length; }
document.addEventListener("keydown", e => { if (e.key === "Escape") closeTopSheet(); else if (e.key === "Tab") topSheet()?.trap?.(e); });

/** Подтверждение (лист с двумя кнопками). */
export function confirmSheet({ title, text, ok = "Да", danger = false, roOk = false }) {
  return new Promise(res => {
    const s = openSheet({
      title, roOk, body: html`<p class="sheet-text">${text}</p>
        <div class="btn-row"><button class="btn btn-ghost btn-lg" data-no>Отмена</button><button class="btn ${danger ? "btn-danger" : "btn-primary"} btn-lg" data-yes>${ok}</button></div>`,
      onClose: () => res(false),
    });
    s.body.querySelector("[data-no]").onclick = () => { s.close(); res(false); };
    s.body.querySelector("[data-yes]").onclick = () => { res(true); s.close(); };
  });
}

/** Простая форма ввода суммы/текста в листе. */
export function promptSheet({ title, label, value = "", inputmode = "decimal", placeholder = "", ok = "Сохранить", hint = "", maxlength = 1000, roOk = false }) {
  return new Promise(res => {
    let answered = false;
    const s = openSheet({
      title, roOk, body: html`<label class="field"><span class="field-label">${label}</span>
        <input class="input input-lg" inputmode="${inputmode}" value="${value}" placeholder="${placeholder}" autocomplete="off" maxlength="${maxlength}"></label>
        ${hint ? html`<p class="field-hint">${hint}</p>` : ""}
        <button class="btn btn-primary btn-lg btn-block" data-ok>${ok}</button>`,
      onClose: () => { if (!answered) res(null); },
    });
    const inp = s.body.querySelector("input");
    setTimeout(() => inp.focus(), 280);
    const done = () => { answered = true; res(inp.value); s.close(); };
    s.body.querySelector("[data-ok]").onclick = done;
    inp.addEventListener("keydown", e => { if (e.key === "Enter" && !s.wrap.classList.contains("ro-sheet")) { e.preventDefault(); done(); } });
  });
}

export { money, fmtNum };
