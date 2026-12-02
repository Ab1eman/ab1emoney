// Состояние клиента: справочники из GET /meta и «оверлей» — изменения, сделанные здесь,
// поверх ответов сервера (оптимистичный интерфейс, §5.5). Пока запись в очереди — она видна
// сразу с пометкой «не отправлено». На моках оверлей живёт постоянно (сервер моков ничего не хранит).
import * as api from "./api.js";
import { uuid, nowTs, todayStr, setToday } from "./format.js";
import { registerMeta } from "./cats.js";

export const S = {
  meta: null, acc: new Map(), cat: new Map(), grp: new Map(), catGroup: new Map(), people: new Map(), types: new Map(),
};

export async function loadMeta({ fresh = false } = {}) {
  const m = await api.apiGet("meta", {}, { fresh, ttl: 5 * 60000 });
  S.meta = m;
  S.acc = new Map(m.accounts.map(a => [a.id, a]));
  S.grp = new Map(m.groups.map(g => [g.id, g]));
  S.cat = new Map(); S.catGroup = new Map();
  m.groups.forEach(g => g.categories.forEach(c => { S.cat.set(c.id, c); S.catGroup.set(c.id, g); }));
  S.people = new Map(m.people.map(p => [p.id, p]));
  S.types = new Map(m.types.map(t => [t.code, t]));
  registerMeta(m.groups, m.category_icons); // вид своих групп/категорий (не из дерева по умолчанию) — из данных
  if (api.isMock() && m.now) setToday(m.now.slice(0, 10));
  return m;
}
export const rateE4 = () => S.meta?.rate?.rate_e4 || 873000;
export const catByCode = code => [...S.cat.values()].find(c => c.code === code);
/** Куда «Отложил» и откуда «отложено» по умолчанию: копилка, иначе счёт-крипто (по виду счёта из базы). */
export const savingsAccount = () => accounts().find(a => a.kind === "savings") || accounts().find(a => a.kind === "crypto") || null;
/** Счёт для переводов без комиссии и по умолчанию для доходов/возвратов: банк, иначе карта (без transfer_fee_bp). */
export const freeAccount = () => accounts().find(a => a.kind === "bank" && !a.transfer_fee_bp) || accounts().find(a => a.kind === "debit_card" && !a.transfer_fee_bp) || null;
export const accounts = () => (S.meta?.accounts || []).filter(a => !a.is_archived).sort((a, b) => a.sort - b.sort);
// скрытые (архивные) группы и категории не показываются во «Вводе» и выборе категории; управление — Настройки → Категории
export const expenseGroups = () => (S.meta?.groups || []).filter(g => g.kind === "expense" && !g.is_archived);
export const incomeGroups = () => (S.meta?.groups || []).filter(g => g.kind === "income" && !g.is_archived);
export const incomeGroup = () => incomeGroups()[0];
/** категория действует: есть, не скрыта, её группа не скрыта */
export const liveCat = id => { const c = S.cat.get(id), g = S.catGroup.get(id); return !!(c && g && !c.is_archived && !g.is_archived); };
export function personName(id) { return (S.people.get(id) || newEntities("person").find(p => p.id === id))?.display_name || ""; }
/** Все люди: из meta + созданные здесь; сальдо — с учётом оверлея. */
export function allPeople() {
  const base = (S.meta?.people || []).map(p => applyEntity("person", p));
  return [...base, ...newEntities("person")].filter(p => !p.is_archived).map(p => ({ ...p, owed_to_me: personOwed(p.id, p.owed_to_me || 0) }));
}
export function accShort(a) {
  if (!a) return "";
  if (typeof a === "number") a = S.acc.get(a);
  if (!a) return "";
  // коротко, из данных: «Кредитка», «Карта *1234» (последние цифры — из названия счёта), иначе — название счёта
  const last4 = (a.name.match(/\*\d{3,4}/) || [])[0];
  const same = accounts().filter(x => x.kind === a.kind).length;
  if (a.kind === "credit_card") return same > 1 && last4 ? `Кредитка ${last4}` : "Кредитка";
  if (a.kind === "debit_card") return last4 ? `Карта ${last4}` : same > 1 ? a.name : "Карта";
  if (a.kind === "cash") return "Наличные";
  return a.name;
}

// ------------------------------------------------------------------ последние выборы
// ключи устройства — по бюджету (id объектов в разных бюджетах совпадают, §3.6); без аккаунтов — как раньше
export const scopedKey = k => { const b = api.currentBudget(); return b ? `${k}@${b}` : k; };
const LAST = "budget_last";
export function last(key, def = null) { try { return JSON.parse(localStorage.getItem(scopedKey(LAST)) || "{}")[key] ?? def; } catch { return def; } }
export function setLast(key, val) {
  const o = JSON.parse(localStorage.getItem(scopedKey(LAST)) || "{}"); o[key] = val; localStorage.setItem(scopedKey(LAST), JSON.stringify(o));
}
/** Частота категорий (локально) — для сетки «8 частых». */
export function bumpCat(id) { const f = last("catfreq", {}); f[id] = (f[id] || 0) + 1; setLast("catfreq", f); }

// ------------------------------------------------------------------ оверлей
const OVK = () => scopedKey(api.isMock() ? "overlay_mock" : "overlay_real");
let OV = load();
function load() { try { return JSON.parse(localStorage.getItem(OVK()) || "[]"); } catch { return []; } }
function save() { localStorage.setItem(OVK(), JSON.stringify(OV)); changed(); }
const subs = new Set();
export function onChange(fn) { subs.add(fn); return () => subs.delete(fn); }
// Пока палец/мышь на экране, фоновые перерисовки ждут: иначе перерисовка между нажатием и отпусканием
// «съедает» клик (баг «кнопки срабатывают со второго раза»).
let tmr, pressing = false, pressTimer;
document.addEventListener("pointerdown", () => { pressing = true; clearTimeout(pressTimer); }, true);
const release = () => { clearTimeout(pressTimer); pressTimer = setTimeout(() => { pressing = false; }, 350); };
document.addEventListener("pointerup", release, true);
document.addEventListener("pointercancel", release, true);
function changed() {
  clearTimeout(tmr);
  tmr = setTimeout(function run() { if (pressing) { tmr = setTimeout(run, 120); return; } subs.forEach(f => f()); }, 30);
}
export function overlay() { return OV; }
// временные id уникальны и между перезапусками (карта «временный → настоящий» хранится долго): от текущего времени
let nextLocalId = -Date.now();

// после ответа ядра — свежие справочники (имена людей, остатки), чтобы правка сразу была видна везде
let metaTmr;
function refreshMetaSoon() {
  clearTimeout(metaTmr);
  metaTmr = setTimeout(async () => { try { await loadMeta({ fresh: true }); changed(); } catch {} }, 250);
}
api.onSent((it, resp) => {
  const e = OV.find(x => x.key === it.key);
  if (!api.isMock()) { api.invalidate(); refreshMetaSoon(); }
  if (!e) return;
  if (api.isMock()) { e.pending = false; e.error = null; }
  else {
    // сервер теперь знает об изменении — свежие данные возьмём с сервера; новое имя/поля держим, пока не придёт meta
    const op = resp?.data?.operation;
    if (op && e.data?.op) sentIds.set(e.data.op.client_id, op.id);
    if (e.kind === "entity" && resp?.data && typeof resp.data === "object") e.pending = false;
    else OV = OV.filter(x => x !== e);
    setTimeout(() => { OV = OV.filter(x => x !== e); save(); }, 4000);
  }
  save();
});
// двойное нажатие склеено очередью — лишнюю оптимистичную запись убираем
api.onDuplicate(newKey => { OV = OV.filter(x => x.key !== newKey); save(); });
// запись убрали из очереди («Удалить» в листе «Не отправлено» или самопочинка) — убираем и её след в интерфейсе
api.onDropped(key => { const n = OV.length; OV = OV.filter(x => x.key !== key); if (OV.length !== n) save(); });
// Сервер не принял: правку/удаление/галочку на экранах НЕ показываем как применённую (откат к данным сервера);
// новую запись (операцию, событие долга) оставляем с пометкой «ошибка» — она ждёт решения в листе «Не отправлено».
api.onFailed((it, err) => {
  const e = OV.find(x => x.key === it.key);
  if (!e) return;
  if (["entity", "op_patch", "op_delete", "op_restore"].includes(e.kind)) OV = OV.filter(x => x !== e);
  else { e.pending = false; e.error = err.message; }
  if (!api.isMock()) api.invalidate();
  save();
});
const sentIds = new Map();

/** Собрать OperationOut-подобный объект из тела OperationCreate. */
export function buildOp(b) {
  const a = S.acc.get(b.account_id ?? S.meta.settings.default_account_id) || {};
  const c = S.cat.get(b.category_id);
  const g = c ? S.catGroup.get(c.id) : null;
  const ts = b.ts || nowTs();
  const rate = a.currency === "USD" ? rateE4() : 10000;
  // запись в другой валюте, чем счёт ($ с сомового счёта): сумма счёта — пересчёт, исходная — orig_* (как отдаёт ядро)
  const acur = a.currency || "KGS";
  const r = b.rate_e4 || rateE4();
  let amount = b.amount, orig = null;
  if (b.currency && b.currency !== acur) {
    orig = { orig_amount: b.amount, orig_currency: b.currency, orig_rate_e4: r };
    amount = acur === "KGS" ? Math.round(b.amount * r / 10000) : Math.round(b.amount * 10000 / r);
  }
  return {
    id: nextLocalId--, client_id: b.client_id, ts, day: ts.slice(0, 10), month: ts.slice(0, 7),
    account_id: a.id, account_name: a.name, amount, currency: acur, rate_e4: rate,
    amount_kgs: Math.round((amount * (acur === "USD" ? r : 10000)) / 10000), type: b.type, ...(orig || {}),
    category_id: c?.id ?? null, category_code: c?.code ?? null, category_name: c?.name ?? null,
    group_code: g?.code ?? null, group_name: g?.name ?? null,
    person_id: b.person_id ?? null, person_name: b.person_id ? personName(b.person_id) : null,
    merchant: b.merchant ?? null, comment: b.comment ?? null, parent_id: null, is_fee: false, fee_operation_id: null,
    transfer_group: null, one_off: !!b.one_off, source: b.source || "manual", import_id: null, status: "ok", question: null,
    debt_event_id: null, created_at: ts, updated_at: ts, deleted_at: null, version: 1,
  };
}

/** Комиссия 3% по §6.9 (null — нет). */
export function feeFor({ account_id, amount, type, person_id, category_id }) {
  const a = S.acc.get(account_id ?? S.meta?.settings?.default_account_id);
  if (!a || !a.transfer_fee_bp || !(amount < 0)) return null;
  const treats = S.cat.get(category_id)?.code === "food.treats";
  if (type === "loan_out" || type === "for_other" || person_id || treats) return Math.round((Math.abs(amount) * a.transfer_fee_bp) / 10000);
  return null;
}

/** Создать операцию: оверлей + очередь. Возвращает {key, op}. */
/** Ядро умеет комиссию у перевода между своими? (B1 вводит; признак — meta.features или флаг в настройках) */
export const hasFeature = name => (S.meta?.features || []).includes(name);
export const transferFeeSupported = () => hasFeature("transfer_fee") || S.meta?.settings?.transfer_fee_supported === true;

export async function createOp(body, { label = "" } = {}) {
  body = { client_id: uuid(), source: "manual", ...body };
  if (body.account_id == null) body.account_id = S.meta.settings.default_account_id;
  // Временный обход (до поддержки в ядре): перевод между своими с «кредитными средствами» — сам перевод без комиссии
  // + отдельная запись «Комиссия 3%» (расход банка) с тем же временем. Ключ комиссии выводится из ключа перевода.
  if ((body.type === "transfer" || body.type === "saving") && body.fee > 0 && !transferFeeSupported()) {
    const feeAmt = body.fee;
    const main = { ...body }; delete main.fee;
    const r = await createOp(main, { label });
    await createOp({ client_id: body.client_id + ":fee", type: "expense", amount: -feeAmt, currency: body.currency, rate_e4: body.rate_e4, account_id: body.account_id, category_id: catByCode("bank.fee3")?.id,
      merchant: "Комиссия 3%", comment: "за перевод кредитных средств", ts: body.ts, fee: 0, source: body.source }, { label: "комиссия 3% за перевод" });
    return r;
  }
  const op = buildOp(body);
  const extra = [];
  // credit_fee (ядро считает само): для оптимистичной строки посчитаем так же — 3% от суммы в валюте счёта
  const accBp = S.acc.get(body.account_id)?.transfer_fee_bp || 0;
  const fee = body.fee ?? (body.credit_fee === true ? Math.round(Math.abs(op.amount) * accBp / 10000) || null : body.credit_fee === false ? null : feeFor(body));
  const feeToDebt = body.type === "loan_out" && (body.fee_to_debt ?? S.meta.settings.loan_fee_to_debt);
  if (fee && feeToDebt) { op.amount -= fee; op.amount_kgs -= fee; op.comment = op.comment || "+3% в долг"; op._fee_in_debt = fee; }
  else if (fee) {
    const f = buildOp({ ...body, client_id: body.client_id + ":fee", amount: -fee, type: "expense", category_id: catByCode("bank.fee3")?.id, person_id: null, merchant: "Комиссия 3%", comment: null });
    f.is_fee = true; f.parent_id = op.id; op.fee_operation_id = f.id;
    extra.push(f);
  }
  if (body.type === "transfer" || body.type === "saving") {
    const b2 = { ...body, client_id: body.client_id + ":to", account_id: body.counter_account_id, amount: body.counter_amount ?? -body.amount, currency: undefined };
    const leg = buildOp(b2);
    op.transfer_group = leg.transfer_group = body.client_id; // одна строка в ленте
    extra.push(leg);
  }
  const entry = { key: body.client_id, kind: "op_create", pending: true, at: Date.now(), data: { op, extra }, label };
  OV.push(entry); save();
  await api.apiSend("POST", "operations", body, { label });
  return { key: body.client_id, op, extra };
}

/** Шаблон: POST /templates/{id}/use. */
export async function useTemplate(t, amount) {
  const body = { client_id: uuid() };
  if (amount != null && amount !== t.amount) body.amount = amount;
  const amt = amount ?? t.amount;
  const op = buildOp({ client_id: body.client_id, account_id: t.account_id, amount: t.type === "income" ? amt : -Math.abs(amt), type: t.type, category_id: t.category_id, person_id: t.person_id, merchant: t.merchant, comment: t.comment, source: "template" });
  const extra = [];
  const fee = feeFor(op);
  if (fee) { const f = buildOp({ client_id: body.client_id + ":fee", account_id: t.account_id, amount: -fee, type: "expense", category_id: catByCode("bank.fee3")?.id, merchant: "Комиссия 3%" }); f.is_fee = true; extra.push(f); }
  OV.push({ key: body.client_id, kind: "op_create", pending: true, at: Date.now(), data: { op, extra }, label: t.title });
  save();
  await api.apiSend("POST", `templates/${t.id}/use`, body, { label: t.title });
  return { key: body.client_id, op };
}

/** Отменить только что созданное (тост «Отменить»). */
export async function undoCreate(key) {
  const e = OV.find(x => x.key === key);
  const dq = await api.dequeue(key);
  if (dq || api.isMock()) {
    OV = OV.filter(x => x !== e); save();
    if (!dq && api.isMock()) await api.apiSend("DELETE", `operations/${e?.data?.op?.id ?? 0}`, null, { label: "отмена" });
    return true;
  }
  const sid = sentIds.get(key);
  if (sid) { await deleteOp({ id: sid, client_id: key, version: 1 }); return true; }
  return false;
}

export async function patchOp(op, patch) {
  const local = OV.find(x => x.kind === "op_create" && x.data.op.client_id === op.client_id);
  if (local) {
    Object.assign(local.data.op, patch, recompute(local.data.op, patch));
    if (local.pending && await api.dequeue(local.key)) {
      const b = opToBody(local.data.op);
      await api.apiSend("POST", "operations", b, { label: local.label });
    }
    save(); return;
  }
  const body = { version: op.version, ...patch };
  const key = uuid();
  OV.push({ key, kind: "op_patch", pending: true, at: Date.now(), data: { id: op.id, client_id: op.client_id, patch: { ...patch, ...recompute(op, patch) } } });
  save();
  await api.apiSend("PATCH", `operations/${op.id}`, body, { idempotencyKey: key, label: "правка" });
}
function recompute(op, patch) {
  const out = {};
  if ("category_id" in patch) {
    const c = S.cat.get(patch.category_id), g = c ? S.catGroup.get(c.id) : null;
    Object.assign(out, { category_code: c?.code ?? null, category_name: c?.name ?? null, group_code: g?.code ?? null, group_name: g?.name ?? null });
  }
  if ("account_id" in patch) out.account_name = S.acc.get(patch.account_id)?.name;
  if ("person_id" in patch) out.person_name = patch.person_id ? personName(patch.person_id) : null;
  if ("amount" in patch) { const r = op.rate_e4 || 10000; out.amount_kgs = Math.round((patch.amount * r) / 10000); }
  if ("ts" in patch && patch.ts) { out.day = patch.ts.slice(0, 10); out.month = patch.ts.slice(0, 7); }
  return out;
}
function opToBody(op) {
  const b = { client_id: op.client_id, ts: op.ts, account_id: op.account_id, amount: op.amount + (op._fee_in_debt || 0), type: op.type, source: op.source === "template" ? "template" : "manual" };
  ["category_id", "person_id", "merchant", "comment"].forEach(k => { if (op[k] != null) b[k] = op[k]; });
  if (op.one_off) b.one_off = true;
  return b;
}

export async function deleteOp(op) {
  const local = OV.find(x => x.kind === "op_create" && x.data.op.client_id === op.client_id);
  if (local && local.pending && await api.dequeue(local.key)) { OV = OV.filter(x => x !== local); save(); return; }
  if (local && api.isMock()) { local.data.op.deleted_at = nowTs(); save(); await api.apiSend("DELETE", `operations/${op.id}`, null, { label: "удаление" }); return; }
  const key = uuid();
  OV.push({ key, kind: "op_delete", pending: true, at: Date.now(), data: { id: op.id, client_id: op.client_id } });
  save();
  await api.apiSend("DELETE", `operations/${op.id}`, null, { idempotencyKey: key, label: "удаление" });
}
export async function restoreOp(op) {
  const local = OV.find(x => x.kind === "op_create" && x.data.op.client_id === op.client_id);
  if (local) { local.data.op.deleted_at = null; save(); }
  OV = OV.filter(x => !(x.kind === "op_delete" && x.data.id === op.id));
  const key = uuid();
  if (!local) OV.push({ key, kind: "op_restore", pending: true, at: Date.now(), data: { id: op.id } });
  save();
  await api.apiSend("POST", `operations/${op.id}/restore`, null, { idempotencyKey: key, label: "восстановление" });
}

/** Лента месяца + оверлей. */
export function applyOps(items, { month = null } = {}) {
  let list = items.map(o => ({ ...o }));
  const byId = new Map(list.map(o => [o.id, o]));
  const byCid = new Map(list.map(o => [o.client_id, o]));
  for (const e of OV) {
    if (e.kind === "op_create") {
      for (const o of [e.data.op, ...(e.data.extra || [])]) {
        if (month && o.month !== month) continue;
        if (byCid.has(o.client_id)) continue;
        const c = { ...o, _pending: e.pending, _error: e.error, _local: true };
        list.push(c); byCid.set(c.client_id, c);
      }
    } else if (e.kind === "op_patch") {
      const o = byId.get(e.data.id) || byCid.get(e.data.client_id);
      if (o) { Object.assign(o, e.data.patch); o._pending = e.pending || o._pending; o._error = e.error; o.version = (o.version || 1) + (api.isMock() ? 0 : 0); }
    } else if (e.kind === "op_delete") {
      const o = byId.get(e.data.id);
      if (o) { o.deleted_at = o.deleted_at || nowTs(); o._pending = e.pending; }
    } else if (e.kind === "op_restore") {
      const o = byId.get(e.data.id);
      if (o) { o.deleted_at = null; o._pending = e.pending; }
    }
  }
  if (month) list = list.filter(o => o.month === month);
  list.sort((a, b) => (a.ts < b.ts ? 1 : a.ts > b.ts ? -1 : b.id - a.id));
  return list;
}

// ------------------------------------------------------------------ долги
export async function debtEvent(body, { label = "" } = {}) {
  body = { client_id: uuid(), date: todayStr(), ...body };
  const ev = { id: nextLocalId--, client_id: body.client_id, person_id: body.person_id, person_name: personName(body.person_id), kind: body.kind, date: body.date,
    amount: body.amount, includes_fee: !!body.includes_fee, operation_ids: [], comment: body.comment ?? null, source: "manual", balance_after: null, version: 1 };
  const data = { ev };
  if (body.operation) {
    const sign = body.kind === "lent" || body.kind === "repaid_by_me" ? -1 : 1;
    const type = body.kind === "lent" ? "loan_out" : body.kind === "repaid" ? "loan_back" : "my_debt";
    data.op = buildOp({ client_id: body.client_id + ":op", account_id: body.operation.account_id ?? S.meta.settings.default_account_id, amount: sign * body.amount, type, person_id: body.person_id, comment: body.comment, ts: body.operation.ts });
  }
  OV.push({ key: body.client_id, kind: "debt_event", pending: true, at: Date.now(), data, label });
  save();
  await api.apiSend("POST", "debts/events", body, { label });
  return { key: body.client_id, ev };
}
/** Сдвиг сальдо от оверлея по людям: {person_id: {owed, iowe, events:[]}} */
function debtDeltas() {
  const d = {};
  const add = (pid, owed, iowe, ev) => { (d[pid] ||= { owed: 0, iowe: 0, events: [] }); d[pid].owed += owed; d[pid].iowe += iowe; if (ev) d[pid].events.push(ev); };
  for (const e of OV) {
    if (e.kind === "op_create") {
      const o = e.data.op;
      if (o.deleted_at || !o.person_id) continue;
      const amt = Math.abs(o.amount_kgs);
      const ev = (kind) => ({ id: o.id, client_id: o.client_id, person_id: o.person_id, person_name: o.person_name, kind, date: o.day, amount: amt, includes_fee: !!o._fee_in_debt, operation_ids: [o.id], comment: o.comment, source: "manual", balance_after: null, version: 1, _pending: e.pending });
      if (o.type === "loan_out") add(o.person_id, amt, 0, ev("lent"));
      if (o.type === "loan_back") add(o.person_id, -amt, 0, ev("repaid"));
      if (o.type === "my_debt") o.amount > 0 ? add(o.person_id, 0, amt, ev("borrowed")) : add(o.person_id, 0, -amt, ev("repaid_by_me"));
    } else if (e.kind === "debt_event") {
      const v = e.data.ev;
      const k = v.kind;
      const ev = { ...v, _pending: e.pending };
      if (k === "lent") add(v.person_id, v.amount, 0, ev);
      else if (k === "repaid" || k === "forgiven") add(v.person_id, -v.amount, 0, ev);
      else if (k === "borrowed") add(v.person_id, 0, v.amount, ev);
      else if (k === "repaid_by_me") add(v.person_id, 0, -v.amount, ev);
    }
  }
  return d;
}
const zero = v => (Math.abs(v) < 100 ? 0 : v);
export function applyDebts(debts) {
  const d = debtDeltas();
  const out = structuredClone(debts);
  const rows = new Map(out.people.map(p => [p.person_id, p]));
  for (const [pidS, x] of Object.entries(d)) {
    const pid = Number(pidS);
    let r = rows.get(pid);
    if (!r) {
      const p = S.people.get(pid);
      r = { person_id: pid, display_name: p?.display_name || "?", full_name: null, photo_url: p?.photo_url || null, owed_to_me: p?.owed_to_me || 0, i_owe: p?.i_owe || 0, last_lent: null, last_repaid: null, open_days: null, promise: null, reliability: "no_data" };
      out.people.push(r); rows.set(pid, r);
    }
    r.owed_to_me = zero(r.owed_to_me + x.owed); r.i_owe = zero(r.i_owe + x.iowe);
    const lastLent = x.events.filter(e => e.kind === "lent").map(e => e.date).sort().pop();
    const lastRep = x.events.filter(e => e.kind === "repaid").map(e => e.date).sort().pop();
    if (lastLent) r.last_lent = lastLent; if (lastRep) r.last_repaid = lastRep;
    r._pending = x.events.some(e => e._pending);
  }
  out.people = out.people.filter(p => p.owed_to_me !== 0 || p.i_owe !== 0).sort((a, b) => b.owed_to_me - a.owed_to_me || b.i_owe - a.i_owe);
  out.owed_to_me_total = out.people.reduce((s, p) => s + Math.max(0, p.owed_to_me), 0);
  out.i_owe_total = out.people.reduce((s, p) => s + Math.max(0, p.i_owe), 0);
  return out;
}
export function applyDossier(dos) {
  const x = debtDeltas()[dos.person.id];
  const out = structuredClone(dos);
  out.person = applyEntity("person", out.person);
  if (!x) return out;
  out.person.owed_to_me = zero(out.person.owed_to_me + x.owed);
  out.person.i_owe = zero(out.person.i_owe + x.iowe);
  out.stats.open_amount = out.person.owed_to_me;
  let bal = out.events.length ? out.events[0].balance_after : 0;
  const add = [...x.events].sort((a, b) => (a.date < b.date ? -1 : 1)).map(e => {
    bal += (e.kind === "lent" ? 1 : e.kind === "repaid" || e.kind === "forgiven" ? -1 : e.kind === "borrowed" ? -1 : 1) * e.amount;
    if (e.kind === "lent") out.stats.lent_total += e.amount;
    if (e.kind === "repaid") out.stats.repaid_total += e.amount;
    if (e.kind === "forgiven") out.stats.forgiven_total = (out.stats.forgiven_total || 0) + e.amount;
    return { ...e, balance_after: bal };
  }).reverse();
  out.events = [...add, ...out.events];
  return out;
}
export function personOwed(pid, base) {
  const x = debtDeltas()[pid];
  return zero((base ?? S.people.get(pid)?.owed_to_me ?? 0) + (x?.owed || 0));
}

// ------------------------------------------------------------------ прочие сущности (план, прогноз, люди, настройки)
/** Изменить сущность: оверлей {entity,id,patch} + очередь. */
export async function entityPatch(entity, id, patch, { method = "PATCH", path, body, label = "" } = {}) {
  const key = uuid();
  OV.push({ key, kind: "entity", pending: true, at: Date.now(), data: { entity, id, patch } });
  save();
  // {key, done}: done — ответ сервера (когда очередь его отправит)
  return api.apiSend(method, path, body === undefined ? patch : body, { idempotencyKey: key, label });
}
/** Только локально (без отправки): поправить вид сущности по ответу сервера. */
export function entityLocal(entity, id, patch) {
  if (!api.isMock()) return; // с ядром свежие данные и так придут после сброса кэша
  OV.push({ key: uuid(), kind: "entity", pending: false, at: Date.now(), data: { entity, id, patch } });
  save();
}
export function applyEntity(entity, obj) {
  if (!obj) return obj;
  let o = obj;
  for (const e of OV) if (e.kind === "entity" && e.data.entity === entity && e.data.id === obj.id) { o = { ...o, ...e.data.patch, _pending: e.pending || o._pending }; }
  return o;
}
export function entityValue(entity, id, field, def) {
  let v = def;
  for (const e of OV) if (e.kind === "entity" && e.data.entity === entity && e.data.id === id && field in e.data.patch) v = e.data.patch[field];
  return v;
}
/** Создание прочих сущностей (люди, обещания, покупки…): оверлей {entity, obj}. */
export async function entityCreate(entity, path, body, obj, { label = "", clientId = true } = {}) {
  // у ObligationIn и LimitIn нет client_id — для них ключ идёт заголовком Idempotency-Key
  const key = uuid();
  if (clientId) body = { client_id: key, ...body };
  obj = { id: nextLocalId--, ...obj, client_id: key };
  const entry = { key, kind: "entity_new", pending: true, at: Date.now(), data: { entity, obj } };
  OV.push(entry);
  save();
  // temp: очередь запомнит «временный id → id сервера» и подменит его в записях, которые на него ссылаются
  const { done } = await api.apiSend("POST", path, body, { label, idempotencyKey: key, temp: obj.id });
  // онлайн ждём настоящий id (долей секунды): форма, из которой человека выбрали, сразу получит id сервера.
  // Офлайн/медленно — отдаём временный: очередь подменит его при отправке.
  if (!api.isMock() && api.getOnline()) {
    const r = await Promise.race([done.catch(() => null), new Promise(res => setTimeout(() => res(null), 2500))]);
    const real = r?.data?.id;
    if (Number.isInteger(real) && real > 0) { entry.data.obj = obj = { ...obj, id: real }; save(); }
  }
  return obj;
}
/** Самопочинка: записи, застрявшие со временным id (до этой правки они уходили с person_id < 0 и отклонялись). */
export async function healTempRefs() {
  if (api.isMock()) return 0;
  const items = await api.queueItems();
  const stuck = items.filter(it => api.tempRefs(it).length);
  if (!stuck.length) return 0;
  await loadMeta({ fresh: true }).catch(() => {});
  const uniq = (pool, name) => {
    const n = String(name || "").trim().toLowerCase();
    if (!n) return null;
    const hit = [...pool].filter(x => !x.is_archived && String(x.display_name ?? x.name ?? "").trim().toLowerCase() === n);
    return hit.length === 1 ? hit[0].id : null; // двое с одним именем — не гадаем
  };
  let n = 0;
  for (const it of stuck) {
    const ov = OV.find(x => x.key === it.key);
    const d = ov?.data || {};
    const names = { person_id: d.ev?.person_name ?? d.op?.person_name, account_id: d.op?.account_name, counter_account_id: undefined, category_id: d.op?.category_name };
    for (const { field, tmp } of api.tempRefs(it)) {
      const born = OV.find(x => x.kind === "entity_new" && x.data.obj.id === tmp);
      const pool = field === "person_id" ? S.people.values() : field === "category_id" ? S.cat.values() : S.acc.values();
      const real = uniq(pool, field === "person_id" ? (born?.data.obj.display_name ?? names.person_id) : names[field]);
      if (real) api.rememberId(tmp, real, it.budget);
    }
    if (!api.tempRefs(it).length) {
      // всё нашлось: снова в отправку, подмена id произойдёт при отправке
      if (await api.patchItem(it.key, x => { x.state = "pending"; x.error = null; x.tries = 0; x.next_at = 0; })) n++;
      if (ov) { ov.pending = true; ov.error = null; }
    }
  }
  if (n) save();
  return n;
}
export function newEntities(entity) {
  return OV.filter(e => e.kind === "entity_new" && e.data.entity === entity).map(e => ({ ...e.data.obj, _pending: e.pending }));
}
export function clearOverlay() { OV = []; save(); }

// ------------------------------------------------------------------ свежесть данных (пачка 2, B7)
// Баг «На руках на сайте −28 095, на сервере −64 424»: экран прогноза загружался один раз и дальше жил со старым ответом,
// а наложение (OV) подтверждённой правки доживало до таймера в 4 с — закрыл вкладку раньше, и оно оставалось в localStorage
// насовсем, перекрывая данные сервера. Теперь:
//  • наложение живёт только пока его запись есть в очереди (подтверждённое и «осиротевшее» убираются при старте и после сверки);
//  • при возврате на вкладку, после опустошения очереди и раз в 5 минут кэш сбрасывается, справочники и экраны перечитываются.
/** Убрать из наложения записи, которых нет в очереди (сервер их уже подтвердил или они потерялись). */
export async function reconcileOverlay() {
  if (api.isMock()) return 0;
  const keys = new Set((await api.queueItems().catch(() => [])).map(i => i.key));
  const n = OV.length;
  OV = OV.filter(e => keys.has(e.key) || Date.now() - (e.at || 0) < 10000); // свежие (ещё ставятся в очередь) не трогаем
  if (OV.length !== n) save();
  return n - OV.length;
}
const staleSubs = new Set();
/** Подписка экрана на «данные могли устареть — перечитай». */
export function onStale(fn) { staleSubs.add(fn); return () => staleSubs.delete(fn); }
let staleBusy = false;
export async function staleNow() {
  if (api.isMock() || staleBusy) return;
  staleBusy = true;
  try {
    api.invalidate();
    await loadMeta({ fresh: true }).catch(() => {});
    await reconcileOverlay();
    changed();
    staleSubs.forEach(f => { try { f(); } catch {} });
  } finally { staleBusy = false; }
}
let hiddenAt = 0;
document.addEventListener("visibilitychange", () => {
  if (document.hidden) { hiddenAt = Date.now(); return; }
  if (hiddenAt && Date.now() - hiddenAt > 15000) staleNow();
});
window.addEventListener("budget:queue-empty", () => staleNow());
setInterval(() => { if (!document.hidden && !document.querySelector(".sheet-wrap")) staleNow(); }, 5 * 60000);
