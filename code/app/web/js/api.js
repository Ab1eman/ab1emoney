// Единственная точка доступа к API — B3 (contract.md §5, §5.5, §10.4).
//
// Режимы:
//   * обычный  — fetch(`api/v1/${path}`) относительно <base href> (localhost:8077/, hub…/budget/);
//   * моки     — ?mock=1 (запоминается в localStorage, выключить ?mock=0):
//       GET  → docs/fixtures/api/routes.json: точный ключ → без query → ближайший месяц;
//       POST/PATCH/PUT/DELETE → docs/examples/index.json по endpoint → *.response.json;
//       «сервер моков» помнит ключи идемпотентности (localStorage) — повтор = replay, не дубль;
//   * Mini App — заголовок X-Telegram-Init-Data на каждый запрос (§3.3).
//
// Офлайн (§5.5): все изменения идут через очередь в IndexedDB {key, method, path, body, created_at, tries}.
// Создание: key = body.client_id (UUID в момент «Сохранить»); прочее — заголовок Idempotency-Key: key.
// Отправка строго по порядку, по одному; 2xx — удалить; 409 version_conflict — «изменено на другом
// устройстве»; прочие 4xx — ошибка; 5xx и нет сети — повтор через 2, 4, 8 … до 300 с.
// GET: сеть, при сбое — последний ответ из IndexedDB (лента 2 месяцев, meta и т.п. доступны офлайн).
import { tg } from "./tg.js";
import { uuid, fmtNum } from "./format.js";
import { createMockAccounts } from "./mockaccounts.js";

export const MOCK_PARAM = "mock";
const MOCK_KEY = "budget_mock";
{
  const v = new URLSearchParams(location.search).get(MOCK_PARAM);
  if (v === "1") localStorage.setItem(MOCK_KEY, "1");
  else if (v === "0") localStorage.removeItem(MOCK_KEY);
}
export const isMock = () => localStorage.getItem(MOCK_KEY) === "1";
const FIX = "../../../docs/fixtures/api/";
const EX = "../../../docs/examples/";

// ------------------------------------------------------------------ ошибки
const MESSAGES = {
  network: "Нет связи с сервером", validation_error: "Проверь поля", auth_required: "Нужно войти",
  auth_invalid: "Вход не прошёл", forbidden: "Нет доступа", not_found: "Не найдено",
  version_conflict: "Изменено на другом устройстве", idempotency_conflict: "Такая запись уже была с другими данными",
  duplicate_file: "Эту выписку уже загружали", import_state: "Действие сейчас недоступно",
  in_use: "Нельзя удалить — есть связанные записи", unsupported_file: "Это не выписка Симбанка или Мбанка",
  file_too_large: "Файл слишком большой", rate_unavailable: "Курс НБКР недоступен",
  not_implemented: "Будет в следующей версии", internal: "Ошибка сервера",
};
// Временные отказы сервера (выкатка, перезапуск, Cloudflare без ядра, перегрузка): запись не «отклонена», а ждёт и
// повторяется сама с растущей паузой, сколько угодно раз (T6-3). Остальные 5xx — до 3 попыток, потом «Сервер не принял».
const TRANSIENT = new Set([408, 425, 429, 502, 503, 504, 520, 521, 522, 523, 524, 530]);
export class ApiError extends Error {
  constructor(status, err = {}) {
    super(err.message || MESSAGES[err.code] || `Ошибка ${status}`);
    this.status = status; this.code = err.code || (status === 0 ? "network" : "error"); this.details = err.details || null;
  }
}

// ------------------------------------------------------------------ IndexedDB
let dbp;
function db() {
  return dbp ||= new Promise((res, rej) => {
    const r = indexedDB.open("budget", 1);
    r.onupgradeneeded = () => {
      const d = r.result;
      if (!d.objectStoreNames.contains("queue")) d.createObjectStore("queue", { keyPath: "key" });
      if (!d.objectStoreNames.contains("cache")) d.createObjectStore("cache", { keyPath: "k" });
    };
    r.onsuccess = () => res(r.result);
    r.onerror = () => rej(r.error);
  });
}
async function idb(store, mode, fn) {
  const d = await db();
  return new Promise((res, rej) => {
    const tx = d.transaction(store, mode);
    const req = fn(tx.objectStore(store));
    tx.oncomplete = () => res(req && "result" in req ? req.result : undefined);
    tx.onerror = () => rej(tx.error);
  });
}
const qAll = () => idb("queue", "readonly", s => s.getAll());
const qPut = it => idb("queue", "readwrite", s => s.put(it));
const qDel = k => idb("queue", "readwrite", s => s.delete(k));

// ------------------------------------------------------------------ бюджет (docs/accounts.md §2.5, §3.6)
// Какой бюджет смотрим: public_id из GET /me, выбор хранится на устройстве. null — ядро без аккаунтов (или ещё не
// выбрано): заголовка нет, ключи кэша — как раньше. Id объектов в разных бюджетах совпадают, поэтому всё, что
// кэшируется (память, IndexedDB, очередь), помечается бюджетом.
const BUDGET_KEY = "budget_current";
let budgetId = localStorage.getItem(BUDGET_KEY) || null;
export const currentBudget = () => budgetId;
const bk = k => (budgetId ? `b:${budgetId}|` : "") + k;          // ключ кэша с бюджетом
export function setBudget(id) {
  const next = id || null;
  if (next === budgetId) return false;
  budgetId = next;
  if (next) localStorage.setItem(BUDGET_KEY, next); else localStorage.removeItem(BUDGET_KEY);
  mem.clear(); emit();
  return true;
}
/** Стереть с устройства всё про бюджет (доступ закрыт): кэш ответов и неотправленные записи этого бюджета. */
export async function purgeBudget(id) {
  if (!id) return;
  const pre = `b:${id}|`;
  for (const k of [...mem.keys()]) if (k.startsWith(pre)) mem.delete(k);
  await idb("cache", "readwrite", s => { const r = s.openCursor(); r.onsuccess = () => { const c = r.result; if (!c) return; if (String(c.key).includes(pre)) c.delete(); c.continue(); }; }).catch(() => {});
  for (const it of await qAll().catch(() => [])) if (it.budget === id) await qDel(it.key).catch(() => {});
  emit();
}
// бюджет «только просмотр»: записи данных не ставятся в очередь и не уходят (сервер всё равно ответит 403 read_only)
let writeGuard = null;
export function setWriteGuard(fn) { writeGuard = fn; }
const NOT_BUDGET = /^(me|join|access|setup)(\/|$)/;              // вход и «Доступ» — не данные бюджета
function guardWrite(path) {
  if (writeGuard?.() && !NOT_BUDGET.test(path)) {
    document.dispatchEvent(new CustomEvent("budget:readonly"));
    throw new ApiError(403, { code: "forbidden", message: "Это чужой бюджет — тут только просмотр.", details: { reason: "read_only" } });
  }
}
// доступ к бюджету закрыт (404 entity=budget) или человек не приглашён (403 not_invited) — экран решает, что делать
const accessLostHandlers = new Set();
export function onAccessLost(fn) { accessLostHandlers.add(fn); return () => accessLostHandlers.delete(fn); }
function checkAccessLost(e, bid) {
  const lost = (e.status === 404 && e.details?.entity === "budget") || (e.status === 403 && e.details?.reason === "not_invited");
  if (lost) accessLostHandlers.forEach(f => { try { f(e, bid); } catch {} });
}

// ------------------------------------------------------------------ сеть
function headers(extra = {}, json = true) {
  const h = { Accept: "application/json", ...extra };
  if (json) h["Content-Type"] = "application/json";
  const init = tg.initData();
  if (init) h["X-Telegram-Init-Data"] = init;
  // бюджет: у записи из очереди — свой (с каким её сделали), у остальных — текущий
  const bid = "X-Budget-Id" in extra ? extra["X-Budget-Id"] : budgetId;
  if (bid) h["X-Budget-Id"] = bid; else delete h["X-Budget-Id"];
  return h;
}
// Таймаут запроса (T6-9): «повисший» запрос (полумёртвый туннель, смена Wi-Fi ↔ 4G) раньше держал очередь вечно.
// Теперь через NET_TIMEOUT_MS он обрывается как «нет связи» и уходит в повтор с тем же ключом (сервер узнает повтор).
export const NET_TIMEOUT_MS = 20000;
const UPLOAD_TIMEOUT_MS = 180000;
async function net(method, url, { body, hdr = {}, form = null, timeout } = {}) {
  let r;
  const ms = timeout ?? (form ? UPLOAD_TIMEOUT_MS : NET_TIMEOUT_MS);
  const ctl = typeof AbortController === "function" ? new AbortController() : null;
  let timedOut = false;
  const tmr = ctl ? setTimeout(() => { timedOut = true; ctl.abort(); }, ms) : null;
  try {
    r = await fetch(url, {
      method, credentials: "same-origin", cache: "no-store",
      headers: headers(hdr, !form && body !== undefined),
      body: form || (body !== undefined ? JSON.stringify(body) : undefined),
      signal: ctl?.signal,
    });
  } catch {
    clearTimeout(tmr);
    throw timedOut ? new ApiError(0, { code: "timeout", message: `Сервер не ответил за ${Math.round(ms / 1000)} с` }) : new ApiError(0, { code: "network" });
  }
  const ct = r.headers.get("content-type") || "";
  let data = null;
  try {
    if (r.status !== 204) data = ct.includes("json") ? await r.json().catch(() => null) : null;
  } finally { clearTimeout(tmr); }
  if (!r.ok) { const e = new ApiError(r.status, data?.error || {}); checkAccessLost(e, "X-Budget-Id" in hdr ? hdr["X-Budget-Id"] : budgetId); throw e; }
  // чужой бюджет (просмотр): сервер просит не хранить ответ на устройстве (контракт §3.6)
  return { status: r.status, data, replay: r.headers.get("Idempotent-Replay") === "true", noCache: r.headers.get("X-Budget-Cache") === "no" };
}
const jsonCache = new Map();
async function loadJson(url) {
  if (!jsonCache.has(url)) jsonCache.set(url, fetch(url).then(r => { if (!r.ok) throw new ApiError(404, { code: "not_found" }); return r.json(); }).catch(e => { jsonCache.delete(url); throw e instanceof ApiError ? e : new ApiError(0, { code: "network" }); }));
  return jsonCache.get(url);
}
// моки аккаунтов: имя человека и название бюджета — в одном месте, /me и /access собираются из него (B7)
const mockAcc = createMockAccounts({ loadJson: u => loadJson(u).then(structuredClone), ApiError, examples: EX + "accounts/" });
function toQs(q) {
  const p = new URLSearchParams();
  Object.entries(q || {}).forEach(([k, v]) => { if (v !== undefined && v !== null && v !== "") p.set(k, v); });
  return p.toString();
}

// ------------------------------------------------------------------ состояние связи
let online = navigator.onLine;
let lastServeStale = false;
const listeners = new Set();
export function onStatus(fn) { listeners.add(fn); return () => listeners.delete(fn); }
async function emit() {
  const items = await qAll().catch(() => []);
  // сервер недоступен/не отвечает, а записи ждут (T6-3, T6-9): экран может сказать это словами, а не только «не отправлено»
  const tr = items.find(i => i.state === "pending" && i.tries > 0 && (i.last_status === 0 || TRANSIENT.has(i.last_status)) && i.last_code !== "network");
  const st = {
    online, stale: lastServeStale, mock: isMock(),
    pending: items.filter(i => i.state === "pending").length,
    failed: items.filter(i => i.state !== "pending").length, items,
    trouble: tr ? { status: tr.last_status, message: tr.last_error, next_at: tr.next_at || 0 } : null,
  };
  listeners.forEach(f => f(st));
}
export function getOnline() { return online; }
function setOnline(v) { if (online !== v) { online = v; emit(); } }
window.addEventListener("online", () => { online = true; emit(); flushQueue({ force: true }); });
window.addEventListener("offline", () => { online = false; emit(); });

// ------------------------------------------------------------------ GET
const mem = new Map();
let cacheGen = 0; // растёт при каждом сбросе: ответ, запрошенный до сброса, мог не застать правку — в кэш его не кладём
/** @returns {Promise<any>} ответ JSON или бросает ApiError */
export async function apiGet(path, query = {}, { fresh = false, ttl = 60000 } = {}) {
  const q = toQs(query);
  const url = path + (q ? "?" + q : "");
  const k = bk(url);                       // ключ кэша — с бюджетом (§3.6)
  const m = mem.get(k);
  if (!fresh && m && Date.now() - m.t < ttl) return m.data;
  const gen = cacheGen;
  try {
    const r = isMock() ? { data: await mockGet(path, q), noCache: false } : await net("GET", `api/v1/${url}`);
    const data = r.data;
    if (gen === cacheGen) mem.set(k, { t: Date.now(), data });
    if (!r.noCache) idb("cache", "readwrite", s => s.put({ k: (isMock() ? "mock:" : "") + k, data, t: Date.now() })).catch(() => {});
    if (!isMock()) setOnline(true);
    lastServeStale = false;
    return data;
  } catch (e) {
    if (e.status && e.status < 500) throw e;
    if (e.status === 0 && e.code === "network" && !isMock()) setOnline(false); // таймаут — сеть есть, сервер медленный
    const c = await idb("cache", "readonly", s => s.get((isMock() ? "mock:" : "") + k)).catch(() => null);
    if (c) { lastServeStale = true; emit(); return c.data; }
    throw e;
  }
}
export function invalidate(...prefixes) {
  cacheGen++;
  for (const k of [...mem.keys()]) if (!prefixes.length || prefixes.some(p => k.startsWith(bk(p)) || k.startsWith(p))) mem.delete(k);
}

// ------------------------------------------------------------------ моки GET
async function mockGet(path, q) {
  await new Promise(r => setTimeout(r, 90)); // чтобы были видны скелетоны
  const acc = await mockAcc.get(path);       // me / access — из общего состояния моков аккаунтов
  if (acc !== undefined) return acc;
  const routes = await loadJson(FIX + "routes.json");
  const base = `GET /api/v1/${path}`;
  let key = q && routes[`${base}?${q}`] ? `${base}?${q}` : null;
  if (!key && q) {
    // параметр месяца есть в мок-ключах? → ближайший месяц; иначе — без query
    const params = new URLSearchParams(q);
    const want = (params.get("month") || params.get("from") || params.get("date") || "").slice(0, 7);
    const cands = Object.keys(routes).filter(k => k.startsWith(base + "?"));
    if (want && cands.length) {
      const exactMonth = cands.find(k => k.includes(want));
      if (exactMonth) key = exactMonth;
      else if (path === "operations") return { items: [], next_cursor: null, total: 0 };
      else {
        const dist = k => { const mm = k.match(/(\d{4}-\d{2})/); return mm ? Math.abs(monthIdx(mm[1]) - monthIdx(want)) : 999; };
        key = cands.sort((a, b) => dist(a) - dist(b))[0];
      }
    }
  }
  if (!key && routes[base]) key = base;
  if (!key) throw new ApiError(404, { code: "not_found", message: `Нет мока для ${path}` });
  const data = structuredClone(await loadJson(FIX + routes[key].file));
  // фильтры ленты (в моках — на клиенте)
  return data;
}
const monthIdx = ym => Number(ym.slice(0, 4)) * 12 + Number(ym.slice(5, 7));

// ------------------------------------------------------------------ моки записи
const SEEN = "mock_server_seen", LOG = "mock_server_log";
async function mockWrite(it) {
  if (!navigator.onLine) throw new ApiError(0, { code: "network" });
  await new Promise(r => setTimeout(r, 120));
  const seen = new Set(JSON.parse(localStorage.getItem(SEEN) || "[]"));
  const replay = seen.has(it.key);
  if (!replay) {
    seen.add(it.key);
    localStorage.setItem(SEEN, JSON.stringify([...seen].slice(-2000)));
    const log = JSON.parse(localStorage.getItem(LOG) || "[]");
    log.push({ key: it.key, method: it.method, path: it.path, at: new Date().toISOString() });
    localStorage.setItem(LOG, JSON.stringify(log.slice(-500)));
  }
  const data = await mockExample(it.method, it.path).catch(() => null);
  return { status: replay ? 200 : it.method === "POST" ? 201 : 200, data, replay };
}
async function mockExample(method, path) {
  const idx = await loadJson(EX + "index.json");
  const want = path.split("?")[0].split("/");
  const hits = idx.filter(e => {
    const [m, p] = e.endpoint.split(" ");
    if (m !== method || !p || !p.startsWith("/api/v1/")) return false;
    const segs = p.slice(8).split("?")[0].split("/");
    return segs.length === want.length && segs.every((s, i) => s === want[i] || /^\{.+\}$/.test(s) || (/^\d+$/.test(s) && /^-?\d+$/.test(want[i])));
  }).filter(e => e.file.includes(".response") && !/replay|conflict|error/.test(e.file));
  if (!hits.length) return null;
  return structuredClone(await loadJson(EX + hits[0].file));
}
/** Журнал «сервера моков» — для проверки «ушли один раз». */
export function mockServerLog() { return JSON.parse(localStorage.getItem(LOG) || "[]"); }

// ------------------------------------------------------------------ очередь
let seq = 0;
const waiters = new Map();
const sentHandlers = new Set(), failHandlers = new Set();
export function onSent(fn) { sentHandlers.add(fn); return () => sentHandlers.delete(fn); }
export function onFailed(fn) { failHandlers.add(fn); return () => failHandlers.delete(fn); }

// Склейки «одинаковых записей за 4 с» больше нет (T6-1, решение 2026-12-06): два «Автобус 17» подряд — две поездки.
// От двойного нажатия защищает сам экран (одно нажатие = один client_id), а очередь — от повторной постановки того же
// ключа: запись с ключом, который уже ждёт в очереди, второй раз не ставится.
// ------------------------------------------------------------------ временные id (id < 0) → настоящие
// Новый человек/счёт/категория, созданные прямо в форме, получают на клиенте временный отрицательный id. Запись, которая
// на него ссылается («Дал в долг» новому человеку), уходит в очередь с этим id. Когда ядро создало сущность, запоминаем
// «временный → настоящий» (localStorage, переживает перезагрузку) и подменяем id в ещё не отправленных записях
// непосредственно перед отправкой: и в теле (`*_id`, в т.ч. вложенные), и в адресе (`people/-517/…`).
const IDMAP = "budget_idmap";
const readIdMap = () => { try { return JSON.parse(localStorage.getItem(IDMAP) || "{}"); } catch { return {}; } };
export function rememberId(tmp, real, bid = budgetId) {
  if (!(tmp < 0) || !(real > 0)) return;
  const m = readIdMap();
  m[`${bid || ""}:${tmp}`] = real;
  const keys = Object.keys(m);
  for (const k of keys.slice(0, Math.max(0, keys.length - 500))) delete m[k]; // храним последние 500
  try { localStorage.setItem(IDMAP, JSON.stringify(m)); } catch {}
}
const REF_WHAT = { person_id: "человека", account_id: "счёт", counter_account_id: "счёт", to_account_id: "счёт", category_id: "категорию" };
const REF_COLL = { people: "person_id", accounts: "account_id", categories: "category_id", operations: "operation_id" };
/** Временные id, которые создаёт запись очереди: сущность (temp) и операции (temps: основная, комиссия, вторая нога). */
const tempsOf = it => [it.temp, ...(it.temps ? Object.values(it.temps) : [])].filter(v => Number.isInteger(v) && v < 0);
function remapIds(x, bid, map, found) {
  if (Array.isArray(x)) return x.map(v => remapIds(v, bid, map, found));
  if (!x || typeof x !== "object") return x;
  const o = {};
  for (const [k, v] of Object.entries(x)) {
    if (k in REF_WHAT && Number.isInteger(v) && v < 0) {
      const r = map[`${bid}:${v}`];
      if (r != null) o[k] = r; else { o[k] = v; found.push({ field: k, tmp: v }); }
    } else o[k] = remapIds(v, bid, map, found);
  }
  return o;
}
/** Подменить временные id в записи очереди; вернуть {changed, unresolved:[{field,tmp}]}. */
export function resolveRefs(it) {
  const map = readIdMap(), bid = it.budget || "", found = [];
  const body = remapIds(it.body, bid, map, found);
  // справочники, которые можно создать на месте (люди/счета/категории), и записи, созданные офлайн (operations/-5):
  // карточка, открытая до отправки, правит/удаляет по временному id — после отправки он станет настоящим (T1-14)
  const path = String(it.path).replace(/(^|\/)(people|accounts|categories|operations)\/(-\d+)(?=\/|\?|$)/g, (m, pre, coll, n) => {
    const r = map[`${bid}:${n}`];
    if (r != null) return `${pre}${coll}/${r}`;
    found.push({ field: REF_COLL[coll], tmp: Number(n) });
    return m;
  });
  const changed = JSON.stringify(body) !== JSON.stringify(it.body) || path !== it.path;
  if (changed) { it.body = body; it.path = path; }
  return { changed, unresolved: found };
}
/** Операция создана: временные id её строк (основная, комиссия, вторая нога перевода) → настоящие (OperationCreated). */
function rememberOps(temps, data, bid) {
  const main = data?.operation || (Number.isInteger(data?.id) ? data : null);
  if (!main) return;
  const extra = Array.isArray(data?.extra) ? data.extra : [];
  if (temps.op != null) rememberId(temps.op, main.id, bid);
  const fee = extra.find(o => o?.is_fee) || (main.fee_operation_id ? { id: main.fee_operation_id } : null);
  if (temps.fee != null && fee) rememberId(temps.fee, fee.id, bid);
  const leg = extra.find(o => o && !o.is_fee && o.id !== main.id);
  if (temps.to != null && leg) rememberId(temps.to, leg.id, bid);
}
/** Какие временные id ещё висят в записи (без изменений в очереди). */
export function tempRefs(it) { return resolveRefs({ ...it }).unresolved; }
/** Изменить запись очереди «на месте» (самопочинка). */
export async function patchItem(key, mutate) {
  const it = (await qAll()).find(i => i.key === key);
  if (!it) return false;
  mutate(it); await qPut(it); emit(); return true;
}
const ENT_WHAT = { person: "человек", account: "счёт", category: "категория", template: "шаблон", obligation: "обязательный платёж" };

/** Запись через очередь. Возвращает {key, done}: key — ключ идемпотентности, done — промис ответа сервера.
 *  temp — временный id сущности, которую создаёт запись; temps — временные id операций ({op, fee, to}). */
export async function apiSend(method, path, body, { idempotencyKey, label = "", temp, temps } = {}) {
  guardWrite(path);
  const key = idempotencyKey || body?.client_id || uuid();
  // тот же ключ уже ждёт в очереди (повторная постановка того же нажатия) — второй раз не ставим, ждём ответ первой
  const twin = (await qAll()).find(i => i.key === key);
  if (twin) {
    const w = waiters.get(key);
    const done = new Promise((res, rej) => { if (w) waiters.set(key, { res: r => { w.res(r); res(r); }, rej: e => { w.rej(e); rej(e); } }); });
    done.catch(() => {});
    return { key, done, duplicate: true };
  }
  const it = {
    key, method, path, body: body ?? null, label, idem: !body?.client_id, budget: budgetId || undefined, temp: temp ?? undefined, temps: temps ?? undefined,
    created_at: new Date().toISOString(), seq: Date.now() * 1000 + (seq++ % 1000), tries: 0, state: "pending",
  };
  await qPut(it);
  const done = new Promise((res, rej) => waiters.set(key, { res, rej }));
  done.catch(() => {});
  emit();
  flushQueue();
  return { key, done };
}

/** Убрать ещё не отправленную запись из очереди (кнопка «Отменить» до отправки). */
export async function dequeue(key) {
  const items = await qAll();
  const it = items.find(i => i.key === key);
  if (!it) return false;
  if (flushingKey === key) return false; // уже уходит
  await qDel(key);
  waiters.get(key)?.rej(new ApiError(0, { code: "cancelled", message: "Отменено" }));
  waiters.delete(key);
  dropHandlers.forEach(f => f(key));
  // правки/удаление этой же неотправленной операции (operations/-N) теперь не к чему применять — убираем и их
  const tmps = tempsOf(it);
  if (tmps.length) {
    for (const x of items) {
      if (x.key === key || x.key === flushingKey || (x.budget || "") !== (it.budget || "")) continue;
      const refs = [...String(x.path).matchAll(/(?:^|\/)operations\/(-\d+)(?=\/|\?|$)/g)].map(m => Number(m[1]));
      if (refs.some(r => tmps.includes(r))) {
        await qDel(x.key);
        waiters.get(x.key)?.rej(new ApiError(0, { code: "cancelled", message: "Отменено" })); waiters.delete(x.key);
        dropHandlers.forEach(f => f(x.key));
      }
    }
  }
  emit();
  return it;
}
export async function retryItem(key) {
  const items = await qAll();
  const it = items.find(i => i.key === key);
  if (!it) return;
  it.state = "pending"; it.next_at = 0; it.error = null; it.tries = 0;
  await qPut(it); emit(); flushQueue({ force: true });
}
/** «Изменить» отклонённую запись: новое тело, ключ тот же, снова в отправку. */
export async function editItem(key, body) {
  const it = (await qAll()).find(i => i.key === key);
  if (!it) return;
  it.body = body; it.state = "pending"; it.next_at = 0; it.error = null; it.tries = 0;
  await qPut(it); emit(); flushQueue({ force: true });
}
const dupHandlers = new Set(), dropHandlers = new Set();
/** Оставлено для совместимости: склейки по времени больше нет, событие не приходит. */
export function onDuplicate(fn) { dupHandlers.add(fn); }
export function onDropped(fn) { dropHandlers.add(fn); }

/** Человеческая причина отказа: «Сумма: должна быть не 0» и т.п. */
const FIELD = { client_id: "ключ записи", amount: "сумма", category_id: "категория", person_id: "человек", account_id: "счёт", type: "тип", ts: "время", date: "дата", counter_account_id: "второй счёт", version: "версия", saved_amount: "отложил", title: "название", display_name: "имя", alias: "написание" };
// частые сообщения pydantic — по-русски
const PYD = [
  [/^Field required$/i, "обязательно"], [/^String should have at least (\d+) characters?$/i, "минимум $1 символов"],
  [/^String should have at most (\d+) characters?$/i, "не больше $1 символов"], [/^Input should be greater than (\S+)$/i, "должно быть больше $1"],
  [/^Extra inputs are not permitted$/i, "лишнее поле"], [/^Input should be a valid integer.*$/i, "нужно целое число"],
  [/^Input should be a valid date.*$/i, "нужна дата"], [/^Input should be '(.+)'$/i, "допустимо: $1"],
];
const ruMsg = m => { for (const [re, t] of PYD) if (re.test(String(m))) return String(m).replace(re, t); return m; };
export function reasonText(err) {
  if (!err) return "";
  const f = err.details?.fields;
  if (f && typeof f === "object") return Object.entries(f).map(([k, v]) => `${FIELD[k.split(".").pop()] || k}: ${ruMsg(v)}`).join("; ");
  return err.message || MESSAGES[err.code] || `ошибка ${err.status}`;
}

/** Самопочинка очереди при запуске: вечные повторы 500 — в «отклонено»; временные отказы (502/503/504) — снова в отправку.
 *  Одинаковые записи больше не склеиваются (T6-1): у каждой свой ключ, это разные покупки. */
export async function healQueue() {
  const items = (await qAll()).sort((a, b) => a.seq - b.seq);
  let merged = 0, rejected = 0, revived = 0;
  for (const it of items) {
    // отклонённые прошлой версией как «Сервер не смог сохранить (ошибка 502/503/504)» — это был временный отказ: в отправку
    if (it.state === "error" && TRANSIENT.has(it.error?.status) && !it.error?.details) {
      it.state = "pending"; it.error = null; it.tries = 0; it.next_at = 0; await qPut(it); revived++; continue;
    }
    // старые «конфликты версий» (экран слал устаревшую version) — снова в отправку: при 409 очередь сама возьмёт
    // актуальную версию из details.current; ядро к тому же больше не считает конфликтом уже применённое
    if (it.state === "conflict" || (it.state === "error" && it.error?.code === "version_conflict")) {
      it.state = "pending"; it.error = null; it.tries = 0; it.next_at = 0; it.rebases = 0; await qPut(it); revived++; continue;
    }
    if (it.state === "pending" && !TRANSIENT.has(it.last_status) && it.last_status !== 0 && (it.last_status >= 500 || /ошибка 50[01]|Ошибка сервера|не реализовано|Будет в следующей/i.test(it.last_error || "")) && it.tries >= 3) {
      it.state = "error";
      it.error = { status: it.last_status || 500, code: it.last_status === 501 ? "not_implemented" : "internal", message: it.last_status === 501 ? "Сервер пока не умеет это сохранять" : "Сервер не смог сохранить" };
      await qPut(it); rejected++;
    } else if (it.state === "pending" && it.next_at) { it.next_at = 0; await qPut(it); }
  }
  if (merged || rejected || revived) localStorage.setItem("budget_queue_healed", JSON.stringify({ merged, rejected, revived, at: new Date().toISOString() }));
  emit();
  return { merged, rejected, revived };
}
export async function queueItems() { return (await qAll()).sort((a, b) => a.seq - b.seq); }

let flushing = false, again = false, flushingKey = null, retryTimer = null, forceNext = false;
/** Отправить очередь по порядку (по событию online и раз в 30 с). */
export async function flushQueue({ force = false } = {}) {
  if (force) forceNext = true;
  if (flushing) { again = true; return; }
  flushing = true;
  let sentAny = false;
  try {
    do {
      again = false;
      const items = (await qAll()).sort((a, b) => a.seq - b.seq);
      const f = forceNext; forceNext = false;
      for (const it of items) {
        if (it.state !== "pending") continue;
        // пауза повтора; сеть вернулась или «Отправить сейчас» — не ждём
        if (!f && it.next_at && it.next_at > Date.now()) { schedule(it.next_at); if (offlineErr(it)) break; continue; }
        flushingKey = it.key;
        try {
          if (!isMock()) {
            // временные id → настоящие; если сущность ещё не создана — ждём её (она раньше в очереди) или объясняем, почему нельзя
            const { changed, unresolved } = resolveRefs(it);
            if (changed) await qPut(it);
            if (unresolved.length) {
              const tmps = unresolved.map(u => u.tmp);
              const all = await qAll();
              const creator = all.find(x => x.key !== it.key && tempsOf(x).some(t => tmps.includes(t)) && (x.budget || "") === (it.budget || ""));
              // сущность/операция ещё ждёт отправки — эта запись идёт после неё; операцию, которую сервер пока не принял
              // (её разбирают в «Не отправлено»), правка тоже ждёт: применится, когда она сохранится
              if (creator && (creator.state === "pending" || unresolved.every(u => u.field === "operation_id"))) { flushingKey = null; continue; }
              if (unresolved.every(u => u.field === "operation_id")) {
                throw new ApiError(422, { code: "unknown_ref", message: "Эта запись ещё не сохранилась на сервере, поэтому изменение применить не к чему. Удалите его здесь и поправьте запись в ленте." });
              }
              const what = REF_WHAT[unresolved.find(u => u.field !== "operation_id")?.field] || "запись";
              throw new ApiError(422, { code: "unknown_ref", message: `Не нашёл на сервере ${what}, которого вы только что добавили: он не сохранился. Нажмите «Изменить» и выберите ${what === "человека" ? "человека" : what === "счёт" ? "счёт" : "категорию"} заново, либо удалите запись.` });
            }
          }
          const send = () => (isMock() ? mockWrite(it)
            : net(it.method, `api/v1/${it.path}`, { body: it.body ?? undefined, hdr: { ...(it.idem ? { "Idempotency-Key": it.key } : {}), ...(it.budget ? { "X-Budget-Id": it.budget } : {}) } }));
          let resp;
          for (;;) {
            try { resp = await send(); break; }
            catch (e) {
              // 409 version_conflict: экран прислал версию, снятую при открытии. Намерение пользователя — его последнее
              // нажатие, поэтому берём актуальную версию из details.current и отправляем ещё раз (не крутим то же тело)
              const cur = e.details?.current;
              if (e.code === "version_conflict" && it.body && typeof it.body === "object" && "version" in it.body && cur?.version != null && (it.rebases || 0) < 2) {
                it.body = { ...it.body, version: cur.version }; it.rebases = (it.rebases || 0) + 1;
                await qPut(it); continue;
              }
              // удалить то, чего уже нет, — цель достигнута
              if (e.status === 404 && it.method === "DELETE") { resp = { status: 204, data: null, gone: true }; break; }
              throw e;
            }
          }
          await qDel(it.key);
          if (!isMock()) {
            setOnline(true);
            if (it.temp != null && Number.isInteger(resp?.data?.id)) rememberId(it.temp, resp.data.id, it.budget);
            if (it.temps) rememberOps(it.temps, resp?.data, it.budget);
          }
          waiters.get(it.key)?.res(resp); waiters.delete(it.key);
          sentAny = true;
          sentHandlers.forEach(f => f(it, resp));
        } catch (e) {
          // нет сети, запрос повис (таймаут) или сервер временно недоступен (502/503/504, выкатка) — запись НЕ отклоняется:
          // повтор с растущей паузой (2, 4, 8 … до 60 с) сколько угодно раз (T6-3, T6-9). Без сети очередь ждёт по порядку;
          // при таймауте/502 остальных не держим (одна «вечная» 502 не должна остановить всё; зависимые записи ждут
          // свою по временным id). Прочие 5xx (ошибка в самом ядре) — до 3 попыток; 501 «не реализовано» — сразу отклонено
          const waitAll = e.status === 0 || TRANSIENT.has(e.status);
          const retryable = waitAll || (e.status >= 500 && e.status !== 501 && it.tries < 2);
          if (retryable) {
            it.tries += 1;
            it.next_at = Date.now() + Math.min(waitAll ? 60000 : 300000, 2000 * 2 ** Math.min(it.tries - 1, 10));
            it.last_status = e.status; it.last_code = e.code;
            it.last_error = e.code === "network" ? "нет связи — отправлю, когда появится сеть"
              : e.code === "timeout" ? `${e.message.toLowerCase()} — повторю сам`
              : TRANSIENT.has(e.status) ? `сервер временно недоступен (ошибка ${e.status}) — повторю сам`
              : e.message;
            await qPut(it);
            schedule(it.next_at);
            if (e.code === "network") { setOnline(false); break; }
            continue;
          }
          // ссылка на несуществующую сущность — по-человечески, а не общее «Не найдено»
          if (e.status === 404 && ENT_WHAT[e.details?.entity] && !String(e.message || "").includes("Нет ")) {
            e.message = `Не найден ${ENT_WHAT[e.details.entity]}${e.details.id != null ? ` (№${e.details.id})` : ""}: его удалили или он не сохранился. Выберите другой в «Изменить» или удалите запись.`;
          }
          if (e.status >= 500 && !e.details) e.message = e.status === 501 ? "Сервер пока не умеет это сохранять" : `Сервер не смог сохранить (ошибка ${e.status})`;
          it.state = e.code === "version_conflict" ? "conflict" : "error";
          it.error = { status: e.status, code: e.code, message: e.message, details: e.details };
          await qPut(it);
          waiters.get(it.key)?.rej(e); waiters.delete(it.key);
          failHandlers.forEach(f => f(it, e));
        } finally { flushingKey = null; }
        emit();
      }
    } while (again);
  } finally {
    flushing = false; emit();
    // очередь опустела после отправки — экраны перечитывают данные сервера (store.staleNow)
    if (sentAny && !isMock()) qAll().then(left => { if (!left.some(i => i.state === "pending")) window.dispatchEvent(new CustomEvent("budget:queue-empty")); }).catch(() => {});
  }
}
/** Запись ждёт сети (а не ответа сервера): за ней очередь стоит по порядку. */
const offlineErr = it => it.last_code === "network" || (it.last_status === 0 && !it.last_code) || it.last_status === undefined;
let retryAt = 0;
/** Следующая попытка — к самому раннему сроку из ждущих (раньше последний вызов переставлял таймер на свой, более поздний). */
function schedule(at) {
  if (retryTimer && retryAt > Date.now() && retryAt <= at) return;
  clearTimeout(retryTimer);
  retryAt = at;
  retryTimer = setTimeout(() => { retryTimer = null; retryAt = 0; flushQueue(); }, Math.max(500, at - Date.now()));
}
setInterval(() => { if (navigator.onLine) flushQueue(); }, 30000);
document.addEventListener("visibilitychange", () => { if (!document.hidden) flushQueue(); });

/** Сразу (не через очередь) — для действий, которым нужен ответ: разбор текста, загрузка файлов, напоминание. */
export async function apiPost(path, body) {
  guardWrite(path);
  if (isMock()) { const r = await mockWrite({ key: uuid(), method: "POST", path, body }); return r.data; }
  return (await net("POST", `api/v1/${path}`, { body })).data;
}
export async function apiUpload(method, path, file, fields = {}) {
  guardWrite(path);
  const form = new FormData();
  form.append("file", file);
  Object.entries(fields).forEach(([k, v]) => v !== undefined && v !== null && form.append(k, v));
  if (isMock()) {
    if (!navigator.onLine) throw new ApiError(0, { code: "network" });
    if (path === "imports") return structuredClone(await loadJson(FIX + "import_1.json"));
    return (await mockExample(method, path)) || {};
  }
  return (await net(method, `api/v1/${path}`, { form })).data;
}
/** Адрес файла (выгрузка, копия) — относительный; в моках файлов нет. */
export function fileUrl(path) { return `api/v1/${path}`; }
/** Заголовки для прямого fetch файла (Excel): вход Telegram и бюджет — как у обычных запросов. */
export function authHeaders() { const h = headers({}, false); delete h.Accept; return h; }

/** Сумма в тыйнах → "12 345" / "1 966,72" (деньги в API — целые минорные единицы, §4.1). */
export function formatMoney(minor) { return fmtNum(minor); }

/** Сбросить локальные данные моков (кнопка в настройках). */
export async function resetMockState() {
  localStorage.removeItem(SEEN); localStorage.removeItem(LOG); mockAcc.reset();
  await idb("queue", "readwrite", s => s.clear());
  await idb("cache", "readwrite", s => s.clear());
  mem.clear(); emit();
}
export { emit as refreshStatus };

/** Сразу на сервер, мимо очереди: для секретов (токен бота не должен лечь ни в IndexedDB, ни в localStorage) и настроек,
 *  где нужен ответ сервера сейчас (статус бота). Без сети — ошибка «нет связи», ничего не сохраняется. */
export async function apiDirect(method, path, body) {
  if (method !== "GET") guardWrite(path);
  if (isMock()) {
    const r = await mockAcc.write(method, path, body);           // имя и название бюджета — как на ядре
    if (r !== undefined) { invalidate(path.split("/")[0]); invalidate("me"); invalidate("access"); return r; }
    throw new ApiError(501, { code: "not_implemented", message: "На моках недоступно — нужно ядро" });
  }
  // запись, созданная офлайн и уже отправленная, могла остаться на экране со временным id (operations/-N) — подставим настоящий
  const ref = { path, body, budget: budgetId || "" };
  resolveRefs(ref);
  const r = await net(method, `api/v1/${ref.path}`, { body: ref.body });
  invalidate(path.split("/")[0]);
  return r.data;
}
