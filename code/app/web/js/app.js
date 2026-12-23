// Точка входа интерфейса — B3 (contract.md §1.1).
// Вкладки: Ввод · Лента · Месяц · На руках · Люди; «Ещё»: План, Календарь, Лимиты, Подсказки, Импорт, Мои долги, Настройки.
// Старт: GET meta (кэш для офлайна) → экран «Ввод». Регистрация sw.js. Внутри Telegram — тема, BackButton, MainButton.
// Десктоп (≥1024): слева меню, в центре экран, справа всегда открытый быстрый ввод (или «Сегодня» на экране ввода).
import { BUILD } from "./version.js";
import { html, raw, render, ico, toast, openSheet, closeTopSheet, closeSheetsThen, sheetCount, on, $, $$, row, badge, empty, confirmSheet } from "./ui.js";
import { tg } from "./tg.js";
import * as api from "./api.js";
import { loadMeta, S, onChange, healTempRefs, reconcileOverlay } from "./store.js";
import { money, fmtTime, toInput, parseAmount } from "./format.js";
import { installHScroll } from "./hscroll.js";
import { installChartFx } from "./chartfx.js";
import { initAccounts, readOnly, sidebarSwitcher, switcherRow, joinToken, renderJoin, renderSetupCode, onMeChange } from "./accounts.js";

const TABS = [
  { r: "quick", label: "Ввод", icon: "plus", add: true },
  { r: "feed", label: "Лента", icon: "list" },
  { r: "month", label: "Месяц", icon: "pie" },
  { r: "onhand", label: "На руках", icon: "wallet" },
  { r: "people", label: "Люди", icon: "users" },
];
const MORE = [
  { r: "plan", label: "План", icon: "calendar", sub: "обязательные, доходы, покупки" },
  { r: "calendar", label: "Календарь", icon: "clock", sub: "зарплаты, подписки, возвраты" },
  { r: "limits", label: "Лимиты", icon: "gauge", sub: "мягкие, только предупреждение" },
  { r: "shared", label: "Квартира", icon: "home", sub: "общие траты с соседом, кто кому должен" },
  { r: "goals", label: "Цели", icon: "target", sub: "накопить к сроку — сколько откладывать" },
  { r: "hints", label: "Подсказки", icon: "bulb", sub: "как сэкономить и что не забыть" },
  { r: "mydebts", label: "Мои долги", icon: "handCoins", sub: "кому должен я" },
  { r: "import", label: "Импорт выписки", icon: "upload", sub: "PDF Симбанка, XLS Мбанка" },
  { r: "settings", label: "Настройки", icon: "settings", sub: "курс, копии, Excel" },
];
// в бюджете «только просмотр» нет подсказок и импорта (ядро ответит 403 — не показываем)
const moreList = () => MORE.filter(m => !(readOnly() && ["hints", "import"].includes(m.r)));
// экраны, которых в режиме просмотра нет совсем: по прямой ссылке — «здесь только просмотр», не форма и не 403 (T3-1, T2-4)
const RO_CLOSED = new Set(["import", "hints", "telegram", "setup"]);
// кнопки записи на экранах (не в листах): в режиме просмотра нажатие гасится, сами кнопки скрыты CSS (screens.css, .ro …)
const RO_WRITE = ['.fc-add', '[data-act="add"]', '[data-act^="add-"]', '.dossier-actions', '.share-btn', '[data-act="photo"]', '[data-act="promise"]',
  '[data-act="kept"]', '[data-act="broken"]', '.icon-btn[data-act="edit"]', '[data-act="notes"]', '[data-act="alias-add"]', '[data-act="alias-del"]',
  '.check-btn[data-act="inc"]', '[data-act="recv"]', '[data-act="pur-amt"]', '[data-act="purchase-amount"]', '[data-act="saved"]', '[data-act="unreceive"]', '[data-act="got"]', '[data-act="sav-inc"]',
  '[data-act="g-up"]', '[data-act="g-down"]', '[data-act="g-edit"]', '[data-act="c-up"]', '[data-act="c-down"]', '[data-act="c-edit"]',
  '[data-act="place-edit"]', '[data-act="place-merge"]', '[data-act="borrow"]', '[data-act="repay-mine"]', '[data-act="lent"]', '[data-act="repaid"]',
  '[data-act="remind"]', '[data-act="share"]', '[data-act="quick"]', '[data-act="gp-edit"]', '[data-act="toggle-done"]'].join(", ");
const SCREENS = {
  quick: () => import("./screens/quick.js"),
  feed: () => import("./screens/feed.js"),
  month: () => import("./screens/month.js"),
  onhand: () => import("./screens/onhand.js"),
  people: () => import("./screens/people.js"),
  person: () => import("./screens/person.js"),
  mydebts: () => import("./screens/people.js").then(m => ({ mount: m.mountMyDebts })),
  plan: () => import("./screens/plan.js"),
  calendar: () => import("./screens/plan.js").then(m => ({ mount: m.mountCalendar })),
  limits: () => import("./screens/plan.js").then(m => ({ mount: m.mountLimits })),
  hints: () => import("./screens/hints.js"),
  import: () => import("./screens/import.js"),
  settings: () => import("./screens/settings.js"),
  stats: () => import("./screens/stats.js"),
  telegram: () => import("./screens/telegram.js"),
  categories: () => import("./screens/categories.js"),
  access: () => import("./screens/access.js"),
  goals: () => import("./screens/goals.js"),
  shared: () => import("./screens/shared.js"),
  setup: () => import("./screens/setup.js"),
  more: () => Promise.resolve({ mount: mountMore }),
};
const ROOT = new Set(TABS.map(t => t.r));
const PARENT = { shared: "more", goals: "more", setup: "quick", telegram: "settings", categories: "settings", access: "settings", stats: "month", person: "people", mydebts: "people", plan: "more", calendar: "more", limits: "more", hints: "more", import: "more", settings: "more" };
const isDesktop = () => window.matchMedia("(min-width: 1280px)").matches; // правая панель — от 1280 (см. screens.css)

let cur = { name: null, cleanup: null, token: 0 };
let asideCleanup = null, asideMode = null;
let status = { online: true, pending: 0, failed: 0, items: [] };

function parseHash() {
  const h = location.hash.replace(/^#\/?/, "");
  const [path, qs] = h.split("?");
  const [name, id] = (path || "quick").split("/");
  const params = Object.fromEntries(new URLSearchParams(qs || ""));
  if (id) params.id = id;
  return { name: SCREENS[name] ? name : "quick", params };
}
export function go(hash) {
  // из открытой шторки: сначала снять её запись истории (Q №22), потом сменить экран
  if (sheetCount()) closeSheetsThen(() => { location.hash = hash; });
  else location.hash = hash;
}

// ------------------------------------------------------------------ «Назад — туда же»
// Состояние экрана (вкладка, фильтр, месяц) — в адресе через replaceState, позиция прокрутки — в history.state.
// «Назад» возвращает ту же запись истории, экран читает её параметры и мы докручиваем до сохранённого места.
function setParams(patch) {
  const { name, params } = parseHash();
  const p = { ...params, ...patch };
  delete p.id;
  const id = parseHash().params.id;
  Object.keys(p).forEach(k => (p[k] === null || p[k] === undefined || p[k] === "" || p[k] === false) && delete p[k]);
  const qs = new URLSearchParams(p).toString();
  const hash = `#/${name}${id ? "/" + id : ""}${qs ? "?" + qs : ""}`;
  if (hash !== location.hash) history.replaceState(history.state, "", location.pathname + location.search + hash);
}
let scrollTmr;
window.addEventListener("scroll", () => {
  clearTimeout(scrollTmr);
  if (restoring) return;
  scrollTmr = setTimeout(() => { if (restoring) return; try { history.replaceState({ ...(history.state || {}), scroll: Math.round(window.scrollY) }, ""); } catch {} }, 120);
}, { passive: true });
let restoring = false;
function restoreScroll(token, y) {
  if (!y) { restoring = false; return; }
  const t0 = Date.now();
  (function tryIt() {
    if (token !== cur.token) return;
    if (document.documentElement.scrollHeight - innerHeight >= y - 4 || Date.now() - t0 > 2500) { window.scrollTo(0, y); setTimeout(() => { restoring = false; }, 200); return; }
    setTimeout(tryIt, 80);
  })();
}

async function route() {
  const { name, params } = parseHash();
  const token = ++cur.token;
  try { cur.cleanup?.(); } catch {}
  cur.cleanup = null;
  while (sheetCount()) closeTopSheet();
  const main = $("#main");
  const savedY = history.state?.scroll || 0; // запомнили до сброса прокрутки
  clearTimeout(scrollTmr); restoring = true;
  main.scrollTop = 0; window.scrollTo(0, 0);
  render(main, html`<div class="route-loading"></div>`);
  const tab = ROOT.has(name) ? name : ["people", "month"].includes(PARENT[name]) ? PARENT[name] : null;
  $$(".tab, .side-link").forEach(a => a.classList.toggle("on", a.dataset.r === name || (a.dataset.r === tab && !$(`.side-link[data-r="${name}"]`))));
  document.body.dataset.route = name;
  tg.syncBack();
  try {
    const mod = readOnly() && RO_CLOSED.has(name) ? { mount: mountRoClosed } : await SCREENS[name]();
    if (token !== cur.token) return;
    const host = document.createElement("div");
    host.className = "route";
    main.replaceChildren(host);
    cur.name = name;
    cur.cleanup = await mod.mount(host, params, { go, back, setParams, panel: false });
    restoreScroll(token, savedY);
    paintStatus();
  } catch (e) {
    console.error(e);
    restoring = false;
    // старые модули в памяти + новый файл экрана с диска («does not provide an export…») — перезагрузиться один раз целиком
    if (SKEW_RE.test(e.message || "") && !sessionStorage.getItem("skew_reload")) {
      sessionStorage.setItem("skew_reload", String(Date.now()));
      location.reload();
      return;
    }
    render(main, html`<div class="screen">${empty({ emoji: "😵", title: "Экран не открылся", text: e.message, action: html`<button class="btn btn-primary" onclick="location.reload()">Обновить</button>` })}</div>`);
  }
  syncAside(name);
}
// Глубина в истории приложения: у каждой записи history.state.depth. «Назад» — шаг по истории (запись с её
// прокруткой и параметрами), если мы внутри приложения; иначе — на родительский экран.
let depth = 0;
function markEntry() {
  const st = history.state || {};
  if (typeof st.depth === "number") depth = st.depth;            // вернулись по истории
  else { depth += 1; history.replaceState({ ...st, depth }, ""); } // новый переход
}
function back() {
  const { name } = parseHash();
  if (depth > 0) history.back();
  else go("#/" + (PARENT[name] || "quick"));
}

// ------------------------------------------------------------------ правая колонка (десктоп)
async function syncAside(name) {
  if (!$("#aside")) return; // страница приглашения / первого запуска — без колонок
  if (!isDesktop()) { asideCleanup?.(); asideCleanup = null; asideMode = null; $("#aside").innerHTML = ""; return; }
  // в бюджете «только просмотр» быстрого ввода нет — справа всегда лента
  const want = name === "quick" || readOnly() ? "feed" : "quick";
  if (asideMode === want) return;
  asideCleanup?.(); asideMode = want;
  const host = document.createElement("div");
  $("#aside").replaceChildren(host);
  const mod = await SCREENS[want]();
  asideCleanup = await mod.mount(host, {}, { go, back, panel: true });
}
window.matchMedia("(min-width: 1280px)").addEventListener("change", () => syncAside(parseHash().name));

// ------------------------------------------------------------------ закрытый в режиме просмотра экран
function mountRoClosed(el) {
  render(el, html`<header class="topbar has-back"><button class="icon-btn" data-nav-back aria-label="Назад">${ico("chevL")}</button><h1>Только просмотр</h1><div class="topbar-actions"><span data-status></span></div></header>
    <div class="screen ro-screen">${empty({ emoji: "🔒", title: "Здесь только просмотр", text: "Этот бюджет открыт тебе для чтения: записывать, импортировать и настраивать в нём нельзя.",
      action: html`<a class="btn btn-primary" href="#/feed">К ленте</a>` })}</div>`);
}

// ------------------------------------------------------------------ «Ещё»
function mountMore(el) {
  const draw = () => render(el, html`<header class="topbar"><h1>Ещё</h1><div class="topbar-actions"><span data-status></span></div></header>
    <div class="screen">
      ${switcherRow() ? html`<div class="card list">${switcherRow()}</div>` : ""}
      <div class="card list">${moreList().map(m => row({ lead: html`<span class="more-ico">${ico(m.icon, { size: 22 })}</span>`, title: m.label, sub: m.sub, act: "nav", attrs: `data-href="#/${m.r}"`, chevron: true }))}</div>
      <p class="muted" style="text-align:center;font-size:13px">Ab1emoney ${S.meta?.app_version || ""} · ${api.isMock() ? "моки" : "ядро"} · ${tg.active ? "Telegram" : "веб"}</p>
    </div>`);
  draw();
  on(el, "click", "[data-href]", b => go(b.dataset.href));
  return onMeChange(draw);                                      // название бюджета поменяли — строка в «Ещё» обновится сама
}

// ------------------------------------------------------------------ статус сети и очереди
function statusHtml() {
  const n = status.pending + status.failed;
  if (!status.online && !n) return html`<button class="status-pill off" data-queue>${ico("cloudOff", { size: 16 })}<span>офлайн</span></button>`;
  if (!n) return "";
  // отклонённые — отдельно и красным: их надо разобрать руками; ждущие уйдут сами
  if (status.failed) return html`<button class="status-pill err" data-queue>${ico("alert", { size: 16 })}<span>отклонено ${status.failed}${status.pending ? ` · ждёт ${status.pending}` : ""}</span></button>`;
  return html`<button class="status-pill ${status.online ? "" : "off"}" data-queue>${ico(status.online ? "clock" : "cloudOff", { size: 16 })}<span>не отправлено ${n}</span></button>`;
}
function paintStatus() {
  $$("[data-status]").forEach(e => render(e, statusHtml()));
  const n = status.pending + status.failed;
  $$(".tab[data-r=feed] .tab-dot, .side-link[data-r=feed] .tab-dot").forEach(d => d.remove());
  if (n) $$(".tab[data-r=feed], .side-link[data-r=feed]").forEach(t => t.insertAdjacentHTML("beforeend", `<span class="tab-dot">${n}</span>`));
}
api.onStatus(s => { status = s; paintStatus(); });
document.addEventListener("click", e => { if (e.target.closest("[data-queue]")) queueSheet(); if (e.target.closest("[data-nav-back]")) back(); });
// ссылки «#/…»: из-за <base href> браузер считает их другим адресом, если в URL есть ?query (Telegram, ?r=…) — и перезагружает
// страницу. Переходим сменой hash: та же вкладка, состояние и очередь на месте.
document.addEventListener("click", e => {
  if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
  const a = e.target.closest?.('a[href^="#/"]');
  if (!a || a.target) return;
  e.preventDefault();
  if (location.hash !== a.getAttribute("href")) go(a.getAttribute("href"));
});
document.addEventListener("budget:queue", () => queueSheet());

// ------------------------------------------------------------------ лист «Не отправлено»
const METHOD_WORD = { POST: "создать", PATCH: "изменить", PUT: "задать", DELETE: "удалить" };
function itemTitle(it) {
  if (it.label && it.label !== "t") return it.label;
  const b = it.body || {};
  if (it.path === "operations" && b.amount) return `${money(b.amount)} · ${S.cat.get(b.category_id)?.name || ({ income: "доход", loan_out: "займ", loan_back: "возврат" })[b.type] || b.type}`;
  return `${METHOD_WORD[it.method] || it.method} · ${it.path.split("?")[0]}`;
}
function itemWhen(it) {
  return new Date(it.created_at).toLocaleString("ru", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
}
async function queueSheet() {
  const healed = JSON.parse(localStorage.getItem("budget_queue_healed") || "null");
  const s = openSheet({ title: "Не отправлено", full: true });
  async function draw() {
    const items = await api.queueItems();
    const bad = items.filter(i => i.state !== "pending"), wait = items.filter(i => i.state === "pending");
    render(s.body, html`${!status.online ? html`<div class="offline-bar">${ico("cloudOff", { size: 20 })} Нет сети — всё сохранено на телефоне и уйдёт само, один раз.</div>` : ""}
      ${healed && (healed.merged || healed.rejected || healed.revived) ? html`<div class="note info">${ico("info", { size: 18 })}<span>Навёл порядок в очереди: склеил дублей — ${healed.merged}${healed.revived ? `, переотправил со свежей версией — ${healed.revived}` : ""}${healed.rejected ? `, отклонённых сервером — ${healed.rejected} (ниже, с причиной)` : ""}.</span></div>` : ""}
      ${bad.length ? html`<div class="sec-title"><span>Сервер не принял · ${bad.length}</span></div>
        <div class="card list">${bad.map(it => html`<div class="row q-item" data-key="${it.key}">
          <div class="row-lead"><span class="more-ico neg">${ico("alert", { size: 20 })}</span></div>
          <div class="row-main"><div class="row-title">${itemTitle(it)}</div>
            <div class="row-sub q-reason">${it.state === "conflict" ? "Изменено на другом устройстве" : api.reasonText(it.error)} · ${itemWhen(it)}</div>
            <div class="btn-row q-btns"><button class="btn btn-sm btn-soft" data-retry="${it.key}">${ico("refresh", { size: 15 })} Повторить</button>
              <button class="btn btn-sm" data-edit="${it.key}">${ico("edit", { size: 15 })} Изменить</button>
              <button class="btn btn-sm btn-danger-soft" data-drop="${it.key}">${ico("trash", { size: 15 })} Удалить</button></div></div></div>`)}</div>` : ""}
      ${wait.length ? html`<div class="sec-title"><span>Ждёт отправки · ${wait.length}</span></div>
        <div class="card list">${wait.map(it => row({
          lead: html`<span class="more-ico">${ico("clock", { size: 20 })}</span>`, title: itemTitle(it),
          sub: `${itemWhen(it)}${it.tries ? ` · попыток ${it.tries}${it.last_error ? ` (${it.last_error})` : ""}` : ""}`,
          side: html`<button class="icon-btn" data-drop="${it.key}" aria-label="Удалить">${ico("trash", { size: 18 })}</button>`,
        }))}</div>
        <button class="btn btn-primary btn-lg btn-block" data-flush>${ico("refresh", { size: 18 })} Отправить сейчас</button>` : ""}
      ${!items.length ? empty({ emoji: "✅", title: "Всё отправлено", text: "Очередь пуста." }) : ""}
      <p class="field-hint">У каждой записи свой ключ — повторная отправка не создаёт дубль. Ничего не пропадает молча: отклонённое ждёт твоего решения.</p>`);
  }
  on(s.body, "click", "[data-flush]", async () => { await api.flushQueue({ force: true }); draw(); });
  on(s.body, "click", "[data-retry]", async b => { await api.retryItem(b.dataset.retry); setTimeout(draw, 900); });
  on(s.body, "click", "[data-drop]", async b => {
    const it = (await api.queueItems()).find(i => i.key === b.dataset.drop);
    if (!it || !(await confirmSheet({ title: "Удалить запись?", text: `«${itemTitle(it)}» не уйдёт на сервер и пропадёт с экранов.`, ok: "Удалить", danger: true }))) return;
    await api.dequeue(it.key); toast("Удалил из очереди"); draw();
  });
  on(s.body, "click", "[data-edit]", async b => {
    const it = (await api.queueItems()).find(i => i.key === b.dataset.edit);
    if (it) editQueued(it, draw);
  });
  draw();
  localStorage.removeItem("budget_queue_healed");
}
/** «Изменить» отклонённую запись: поля тела формой; суммы — в сомах. */
const MONEY_F = new Set(["amount", "saved_amount", "balance", "counter_amount", "fee"]);
function editQueued(it, after) {
  const body = it.body && typeof it.body === "object" ? it.body : {};
  const fields = Object.entries(body).filter(([k, v]) => k !== "client_id" && (v === null || ["string", "number", "boolean"].includes(typeof v)));
  const fieldErr = it.error?.details?.fields || {};
  const toggleField = (k, v) => html`<label class="switch-row"><span class="switch-text"><span>${k}</span></span><span class="switch"><input type="checkbox" name="${k}" ${v ? raw("checked") : ""}><span class="switch-track"><span class="switch-thumb"></span></span></span></label>`;
  const s = openSheet({
    title: "Изменить запись",
    body: html`<div class="note warn">${ico("alert", { size: 18 })}<span>${api.reasonText(it.error)}</span></div>
      ${fields.map(([k, v]) => typeof v === "boolean" ? toggleField(k, v) : html`<label class="field"><span class="field-label">${k}${fieldErr[k] ? html` <span class="neg">— ${fieldErr[k]}</span>` : ""}</span>
        <input class="input" name="${k}" value="${v === null ? "" : MONEY_F.has(k) && typeof v === "number" ? toInput(v) : v}" ${MONEY_F.has(k) ? raw('inputmode="decimal"') : ""}></label>`)}
      <button class="btn btn-primary btn-lg btn-block" data-ok>Сохранить и отправить</button>`,
  });
  on(s.body, "click", "[data-ok]", async () => {
    const nb = { ...body };
    fields.forEach(([k, v]) => {
      const inp = s.body.querySelector(`[name="${k}"]`);
      if (!inp) return;
      if (typeof v === "boolean") nb[k] = inp.checked;
      else if (MONEY_F.has(k)) { const a = parseAmount(inp.value); nb[k] = a === null ? null : (typeof v === "number" && v < 0 ? -Math.abs(a) : a); }
      else if (typeof v === "number") nb[k] = inp.value === "" ? null : Number(inp.value);
      else nb[k] = inp.value === "" ? null : inp.value;
    });
    await api.editItem(it.key, nb); toast("Отправляю заново"); s.close(); setTimeout(after, 900);
  });
}

// ------------------------------------------------------------------ новая версия приложения
// Новый service worker ждёт; показываем баннер «Доступна новая версия — Обновить». По нажатию — skipWaiting,
// затем одна перезагрузка на новых файлах. Проверка обновлений — при запуске, при возврате в приложение и раз в 30 мин.
let swReg = null, reloadOnChange = false;
// Смесь версий модулей: страница открыта на старой сборке, а файлы на диске уже новые. Новое открытие страницы цельное
// (ядро отдаёт js/css/html с Cache-Control: no-cache + ETag), но экраны грузятся лениво — первый же новый экран
// подтянул бы новый файл к старым store.js/ui.js в памяти. Поэтому: (1) все экраны грузим сразу после старта — вся
// вкладка живёт на одной сборке; (2) если смесь всё же случилась — одна перезагрузка; (3) без service worker сверяем
// js/version.js и показываем тот же баннер «Доступна новая версия».
const SKEW_RE = /does not provide an export|dynamically imported module|Importing a module script failed|error loading dynamically/i;
function preloadScreens() {
  const go2 = () => Object.values(SCREENS).forEach(f => { try { f()?.catch?.(() => {}); } catch {} });
  ("requestIdleCallback" in window) ? requestIdleCallback(go2, { timeout: 3000 }) : setTimeout(go2, 1500);
}
async function checkBuild() {
  try {
    const r = await fetch(`js/version.js?check=${Date.now()}`, { cache: "no-store" });
    const m = /BUILD\s*=\s*"([^"]+)"/.exec(await r.text());
    if (m && m[1] !== BUILD) updateBanner(null);
  } catch {}
}
function setupBuildCheck() {
  checkBuild();
  setInterval(checkBuild, 30 * 60000);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) checkBuild(); });
}

function setupUpdates() {
  navigator.serviceWorker.addEventListener("controllerchange", () => { if (reloadOnChange) { reloadOnChange = false; location.reload(); } });
  navigator.serviceWorker.register("sw.js").then(reg => {
    swReg = reg;
    const offer = w => { if (w && navigator.serviceWorker.controller) updateBanner(w); };
    offer(reg.waiting);
    reg.addEventListener("updatefound", () => {
      const w = reg.installing;
      w?.addEventListener("statechange", () => { if (w.state === "installed") offer(w); });
    });
    reg.update().catch(() => {});
    setInterval(() => reg.update().catch(() => {}), 30 * 60000);
    document.addEventListener("visibilitychange", () => { if (!document.hidden) reg.update().catch(() => {}); });
  }).catch(() => {});
}
function updateBanner(worker) {
  if (document.querySelector(".update-banner")) return;
  const b = document.createElement("div");
  b.className = "update-banner";
  render(b, html`<span>${ico("refresh", { size: 18 })} Доступна новая версия</span><button class="btn btn-sm btn-primary" data-upd>Обновить</button><button class="icon-btn" data-later aria-label="Позже">${ico("x", { size: 18 })}</button>`);
  document.body.appendChild(b);
  b.querySelector("[data-upd]").onclick = () => {
    b.querySelector("[data-upd]").disabled = true;
    if (!worker) return location.reload(); // без service worker — просто открыть заново (файлы свежие)
    reloadOnChange = true; worker.postMessage({ type: "SKIP_WAITING" });
  };
  b.querySelector("[data-later]").onclick = () => b.remove();
}
export function swInfo() {
  return new Promise(res => {
    const c = navigator.serviceWorker?.controller;
    if (!c) return res({ active: null, waiting: !!swReg?.waiting });
    const ch = new MessageChannel();
    ch.port1.onmessage = e => res({ active: e.data?.version || "?", waiting: !!swReg?.waiting });
    c.postMessage({ type: "GET_VERSION" }, [ch.port2]);
    setTimeout(() => res({ active: "?", waiting: !!swReg?.waiting }), 1500);
  });
}
export function applyUpdate() { const w = swReg?.waiting; if (w) { reloadOnChange = true; w.postMessage({ type: "SKIP_WAITING" }); return true; } return false; }

// ------------------------------------------------------------------ каркас
function shell() {
  render(document.getElementById("app"), html`
    <aside class="sidebar" id="sidebar">
      <div class="brand"><img src="icons/icon.svg" alt="" width="34" height="34"><b>Ab1emoney</b></div>
      <div id="budget-slot">${sidebarSwitcher()}</div>
      <nav>${TABS.map(t => html`<a class="side-link" href="#/${t.r}" data-r="${t.r}">${ico(t.icon, { size: 20 })}<span>${t.label}</span></a>`)}
        <div class="side-sep"></div>
        ${moreList().map(t => html`<a class="side-link" href="#/${t.r}" data-r="${t.r}">${ico(t.icon, { size: 20 })}<span>${t.label}</span></a>`)}</nav>
      <div class="side-foot"><span data-status></span></div>
    </aside>
    <main class="main" id="main"></main>
    <aside class="aside" id="aside"></aside>
    <nav class="tabbar" id="tabbar">${TABS.map(t => html`<a class="tab ${t.add ? "tab-add" : ""}" href="#/${t.r}" data-r="${t.r}"><span class="tab-pill">${ico(t.icon, { size: t.add ? 24 : 22 })}</span>${t.label}</a>`)}</nav>`);
  $("#tabbar").addEventListener("click", e => { if (e.target.closest(".tab")) tg.haptic("select"); });
}

function applyThemePref() {
  if (tg.active) return;
  const t = localStorage.getItem("budget_theme") || "auto";
  if (t === "auto") delete document.documentElement.dataset.theme; else document.documentElement.dataset.theme = t;
  // полоса статуса (Android/iOS): «системная» — две meta с media; ручная — обе в цвет выбранной темы
  const metas = document.querySelectorAll('meta[name="theme-color"]');
  metas.forEach(m => {
    if (t === "auto") m.setAttribute("content", m.media.includes("dark") ? "#181C20" : "#F6F7F8");
    else m.setAttribute("content", t === "dark" ? "#181C20" : "#F6F7F8");
  });
  document.documentElement.style.background = "";
}
export { applyThemePref };

async function boot() {
  await tg.init();
  // Telegram кладёт данные запуска в hash — после загрузки его скрипта уводим на стартовый экран
  if (location.hash.includes("tgWebAppData")) history.replaceState(null, "", location.pathname + location.search + "#/quick");
  applyThemePref();
  matchMedia("(prefers-color-scheme: dark)").addEventListener("change", applyThemePref);
  // приглашение: {BASE}/join/<токен> — своя страница до входа (человека ещё может не быть в пользователях)
  const inv = joinToken();
  if (inv) { await renderJoin($("#app"), inv); return; }
  // аккаунты (docs/accounts.md): кто я и какой бюджет открыт — до первого запроса данных (заголовок X-Budget-Id)
  try { await initAccounts(); }
  catch (e) {
    if (e?.status === 403 && e.details?.reason === "setup_required") { await renderSetupCode($("#app")); return; }

    if (e?.status === 403 && e.details?.reason === "not_invited") {
      render($("#app"), html`<main class="main"><div class="screen" style="padding-top:40px">${empty({ emoji: "🔒", title: "Тебя ещё не пригласили", text: e.message || "Попроси ссылку у того, кто дал тебе адрес." })}</div></main>`);
      return;
    }
  }
  // пользователь есть, но ни одного бюджета ему сейчас не открыто (просмотр отозвали, своего нет) — не «нет связи»
  if (S.me && !(S.me.budgets || []).length) {
    render($("#app"), html`<main class="main"><div class="screen" style="padding-top:40px">${empty({ emoji: "🔒", title: "Тебе сейчас не открыт ни один бюджет", text: "Доступ к бюджету закрыли. Если это ошибка — напиши тому, кто тебя приглашал." })}</div></main>`);
    return;
  }
  api.setWriteGuard(readOnly);
  // T2-3 = T3-1: в режиме просмотра нажатие на кнопку записи гасится до обработчиков экрана (они висят ниже по дереву);
  // сами кнопки скрыты CSS (.ro … в screens.css — тот же список)
  document.addEventListener("click", e => {
    if (!readOnly()) return;
    const t = e.target.closest?.(RO_WRITE);
    if (!t || t.closest(".sheet-wrap")) return;
    e.preventDefault(); e.stopImmediatePropagation();
  }, true);
  let roToastAt = 0;
  document.addEventListener("budget:readonly", () => { if (Date.now() - roToastAt > 2500) { roToastAt = Date.now(); toast("Это чужой бюджет — тут только просмотр", { kind: "err" }); } });
  shell();
  installHScroll();
  installChartFx();
  tg.configureBack({ needBack: () => sheetCount() > 0 || !ROOT.has(parseHash().name), onBack: () => { if (!closeTopSheet()) back(); } });
  try { await loadMeta(); }
  catch (e) {
    // 401 — не «нет связи»: в Telegram без данных запуска — открыть через кнопку бота; подпись устарела — переоткрыть
    const inTg = tg.launched || location.pathname.includes("/tg/");
    const view = e?.status === 403 && e.details?.reason === "budget_unavailable"
      ? { emoji: "😵", title: "Бюджет сейчас недоступен", text: e.message || "Файл бюджета не открылся на сервере. Попробуй позже или открой другой бюджет." }
      : e?.status === 401
      ? (e.code === "auth_invalid"
        ? { emoji: "🔒", title: "Подпись Telegram устарела", text: "Закройте приложение и откройте его заново кнопкой в чате бота." }
        : inTg
          ? { emoji: "🔒", title: "Откройте через кнопку бота", text: "Telegram не передал данные входа. Закройте это окно и откройте приложение кнопкой «Открыть» в чате бота (или меню бота)." }
          : { emoji: "🔒", title: "Нужен вход", text: "Откройте приложение по своему адресу — вход через Cloudflare Access — или через бота в Telegram." })
      : { emoji: "📡", title: "Нет связи с сервером", text: api.isMock() ? "Моки не загрузились. Запусти сервер моков (contract.md §10.3)." : "И сохранённых данных пока нет. Проверь интернет и попробуйте ещё раз." };
    const d = e?.status === 401 && inTg ? tg.diag() : null;
    const diag = d ? html`<p class="boot-diag">Для поддержки: ${d.platform} · Telegram ${d.version} · скрипт: ${d.sdk} · WebApp: ${d.webApp ? "да" : "нет"} · initData: ${d.initData} · из адреса: ${d.fromLaunch} · hash: ${d.hashData ? "да" : "нет"} · сохранён: ${d.savedHash ? "да" : "нет"} · search: ${d.searchTg ? "да" : "нет"} · proxy: ${d.proxy ? "да" : "нет"} · ${d.path} · ${BUILD}</p>` : "";
    const sw = e?.details?.reason === "budget_unavailable" && (S.me?.budgets || []).length > 1 ? html`<button class="btn" data-budget-switch style="margin-top:8px">Сменить бюджет</button>` : "";
    render($("#main"), html`<div class="screen" style="padding-top:40px">${empty({ ...view, action: html`<button class="btn btn-primary" data-boot-retry>Повторить</button>${sw}${diag}` })}</div>`);
    $("#main").querySelector("[data-boot-retry]")?.addEventListener("click", () => location.reload());
    if (tg.active) tg.haptic?.("error");
    // 401 при живом service worker старой сборки: он мог терять заголовок входа — новый SW заменяет его сразу,
    // как только возьмёт управление, — один раз перезагружаемся сами (без петли: флаг в sessionStorage)
    if (e?.status === 401 && navigator.serviceWorker?.controller && !sessionStorage.getItem("sw_auth_reload")) {
      navigator.serviceWorker.addEventListener("controllerchange", () => { sessionStorage.setItem("sw_auth_reload", "1"); location.reload(); }, { once: true });
      navigator.serviceWorker.getRegistration().then(r => r?.update()).catch(() => {});
    }
    return;
  }
  { const st = history.state || {}; depth = typeof st.depth === "number" ? st.depth : 0; history.replaceState({ ...st, depth }, ""); }
  window.addEventListener("hashchange", () => { markEntry(); route(); });
  // первый запуск (п. 26): пустая база — мастер «счета → бот → курс» вместо пустого «Ввода»
  // T2-4: в чужом бюджете (просмотрщик, админ) мастер не показываем — заполнять его может только владелец
  if (S.meta?.setup?.needed && !readOnly() && (!location.hash || location.hash === "#/" || location.hash.startsWith("#/quick"))) {
    try { const m = await import("./screens/setup.js"); if (m.setupNeeded()) history.replaceState(history.state, "", location.pathname + location.search + "#/setup"); } catch {}
  }
  await reconcileOverlay().catch(() => {}); // наложение, пережившее подтверждение сервера, не должно перекрывать свежие данные
  route();
  preloadScreens();
  setTimeout(() => sessionStorage.removeItem("skew_reload"), 15000); // перезагрузка из-за смеси — не чаще одной за открытие
  onChange(() => paintStatus());
  // самопочинка очереди: дубли от двойных нажатий склеить, «вечные» 5xx/501 — в отклонённые с причиной
  const heal = await api.healQueue().catch(() => ({ merged: 0, rejected: 0 }));
  api.refreshStatus();
  // записи, застрявшие с временным id нового человека («Дал в долг» новому), — найти человека на сервере и переотправить
  const healed = await healTempRefs().catch(() => 0);
  if (healed) toast(`Переотправляю записей: ${healed} — человек уже есть на сервере`, { timeout: 5000 });
  api.flushQueue({ force: true });
  if (heal.merged || heal.rejected || heal.revived) toast(`Очередь: склеил дублей ${heal.merged}${heal.revived ? `, переотправляю ${heal.revived}` : ""}${heal.rejected ? `, отклонено ${heal.rejected}` : ""}`, { action: "Разобрать", timeout: 7000, onAction: () => queueSheet() });
  if ("serviceWorker" in navigator && (location.protocol === "https:" || location.hostname === "127.0.0.1" || location.hostname === "localhost")) {
    // новая версия приложения: когда новый service worker взял управление — один раз перезагрузиться,
    // иначе страница доживает на старых модулях до следующего открытия
    setupUpdates();
  }
  // без service worker (встроенный браузер, http по сети, Telegram на некоторых телефонах) — сверка сборки по js/version.js
  if (!navigator.serviceWorker?.controller) setupBuildCheck();
  // отладка и проверки: состояние доступно из консоли
  window.__budget = { api, S, status: () => status, mockLog: api.mockServerLog };
}
boot();
