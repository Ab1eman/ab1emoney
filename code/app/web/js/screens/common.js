// Общие части экранов: шапка, клавиатура суммы, выбор категории / счёта / человека,
// карточка операции (правка всех полей), новый человек.
import { apiGet } from "../api.js";
import { html, raw, render, ico, amt, catIco, avatar, row, chip, toggle, badge, openSheet, toast, confirmSheet, on, esc } from "../ui.js";
import { money, fmtNum, fmtRate, fmtDate, fmtTime, fmtDay, parseAmount, toInput, todayStr, nowTs, uuid, thisMonth } from "../format.js";
import { S, hasFeature, accounts, expenseGroups, incomeGroup, incomeGroups, accShort, patchOp, deleteOp, restoreOp, feeFor, allPeople, entityCreate, last } from "../store.js";
import { opView, TYPE_VIEW, catEmoji, groupColor } from "../cats.js";
import { tg } from "../tg.js";
import { roBanner, readOnly, loginNotice } from "../accounts.js";

// ------------------------------------------------------------------ шапка
/** T6-6/T6-7: битый или несуществующий параметр в ссылке — тихо убрать его из адреса (без перехода и без hashchange) */
export function dropParam(name) {
  const [path, q = ""] = location.hash.split("?");
  const u = new URLSearchParams(q);
  if (!u.has(name)) return;
  u.delete(name);
  const s = u.toString();
  history.replaceState(history.state, "", path + (s ? `?${s}` : ""));
}
const MONTH_RE = /^\d{4}-(0[1-9]|1[0-2])$/;
export const okMonth = m => typeof m === "string" && MONTH_RE.test(m);
/** T6-R5: месяц из адреса. Пусто — fallback; не разобрался или вне диапазона (раньше 2000-01 или позже max) —
 *  тоже fallback, а параметр молча убирается из адреса. max по умолчанию — текущий месяц (будущего в фактах нет). */
export function monthFrom(params, fallback, { max = thisMonth() } = {}) {
  const m = params?.month;
  if (m == null || m === "") return fallback;
  if (okMonth(m) && m >= "2000-01" && m <= max) return m;
  dropParam("month");
  return fallback;
}

export function topbar({ title, sub = "", back = false, actions = "" }) {
  return html`<header class="topbar ${back ? "has-back" : ""}">
    ${back ? html`<button class="icon-btn" data-nav-back aria-label="Назад">${ico("chevL")}</button>` : ""}
    <h1>${title}${sub ? html` <span class="sub">${sub}</span>` : ""}</h1>
    <div class="topbar-actions"><span data-status></span>${actions}</div></header>${roBanner()}${loginNotice()}`;
}

// ------------------------------------------------------------------ подписи операций
// T1-3: ручная запись с человеком (угощение, перевод другу) — ядро подставляло имя человека в «где» на момент записи;
// после переименования там оставалось старое имя. Заголовок такой записи — всегда нынешнее имя человека, а «где»
// (если там что-то своё, не имя) — в подписи. В выписке «где» — написание банка, оно остаётся заголовком.
const personFirst = op => !!op.person_name && op.source !== "import" && (op.type === "expense" || op.type === "income");
const realMerchant = op => (op.merchant && !/^[\d\s.*#-]+$/.test(op.merchant) ? op.merchant : null); // «444» (номер QR-кассы) — не имя
export function opTitle(op) {
  if (op.is_fee) return "Комиссия 3%";
  if (["loan_out", "loan_back", "my_debt", "for_other"].includes(op.type) && op.person_name) return op.person_name;
  if (personFirst(op)) return op.person_name;
  return realMerchant(op) || op.person_name || op.category_name || TYPE_VIEW[op.type]?.label || "Операция";
}
export function opSub(op, { time = true, date = false } = {}) {
  const parts = [];
  if (op.type === "expense" || op.type === "income") parts.push(op.category_name || "без категории");
  else parts.push(TYPE_VIEW[op.type]?.short || op.type);
  if (personFirst(op)) { const m = realMerchant(op); if (m && m !== op.person_name) parts.push(m); }
  else if (op.person_name && op.merchant && (op.type === "expense" || op.type === "income")) parts.push(op.person_name);
  parts.push(accShort(op.account_id) || op.account_name);
  if (date) parts.push(fmtDate(op.day));
  if (time && op.ts) parts.push(fmtTime(op.ts));
  return parts.filter(Boolean).join(" · ");
}
export function opRow(op, { date = false } = {}) {
  const v = opView(op);
  const flags = [];
  if (op._pending) flags.push(badge("не отправлено", "pending"));
  if (op._error) flags.push(badge("ошибка", "neg"));
  if (op.status === "review") flags.push(badge("уточнить", "warn"));
  if (op.one_off) flags.push(badge("разовая"));
  if (op._xfer) return transferRow(op, { date, flags });
  const sub = flags.length ? html`${flags} ${opSub(op, { date })}` : opSub(op, { date });
  // обе суммы (п. 17): запись в $ — крупно $, мелко сомы; в сомах со счёта в $ — наоборот
  const m = money2(op);
  return row({
    lead: catIco(op.category_code, op.group_code, { emoji: v.emoji, color: v.color }),
    title: opTitle(op), sub,
    side: amt(m.main, { cur: m.cur, color: op.type !== "transfer" }),
    sideSub: m.second != null ? money(m.second, { cur: m.secondCur }) : (op.type === "loan_out" && op._fee_in_debt ? "с 3% в долг" : ""),
    act: "op", attrs: `data-id="${op.id}" data-cid="${esc(op.client_id || "")}"`,
    cls: `${op._pending ? "pending" : ""} ${op.deleted_at ? "deleted" : ""} swipe`,
  });
}
/** Главная и вторая сумма операции: {main, cur, second, secondCur}. */
export function money2(op) {
  const oc = op.orig_currency && op.orig_currency !== op.currency ? op.orig_currency : null;
  if (oc) return { main: op.orig_amount, cur: oc, second: oc === "USD" ? op.amount_kgs : op.amount, secondCur: oc === "USD" ? "KGS" : op.currency };
  if ((op.currency || "KGS") === "USD") return { main: op.amount, cur: "USD", second: op.amount_kgs, secondCur: "KGS" };
  return { main: op.amount, cur: "KGS", second: null };
}

// ------------------------------------------------------------------ «Кредитные средства +3%» в карточке
const CREDIT_TYPES = ["transfer", "saving", "loan_out", "for_other", "expense"];
export function creditFeeOf(op) { return op.credit_fee ?? (!!op.fee_operation_id || !!op._fee_in_debt); }
function creditToggle(st, op, { name = "credit_fee" } = {}) {
  const a = S.acc.get(st.account_id ?? op.account_id);
  if (!a?.transfer_fee_bp || !CREDIT_TYPES.includes(st.type) || op.is_fee || op.amount > 0) return "";
  const ready = hasFeature("credit_fee");
  const on = st.credit_fee ?? creditFeeOf(op);
  return html`<label class="switch-row ${ready ? "" : "is-disabled"}"><span class="switch-text"><span>Кредитные средства +3%</span><small>${ready ? (on ? "комиссия 3% к сумме — ядро пересчитает" : "без комиссии — свои деньги на кредитке") : "скоро: ждёт обновления ядра"}</small></span>
    <span class="switch"><input type="checkbox" name="${name}" ${on ? raw("checked") : ""} ${ready ? "" : raw("disabled")}><span class="switch-track"><span class="switch-thumb"></span></span></span></label>`;
}

// ------------------------------------------------------------------ перевод между своими — одной строкой
/** Склеить ноги перевода (общий transfer_group) и спрятать строку его комиссии. Порядок списка сохраняется. */
// строка комиссии перевода: от ядра (is_fee, parent_id) или временная отдельная запись «<ключ перевода>:fee»
const isFeeOf = (f, out) => !!out && !f.deleted_at && ((f.is_fee && (f.parent_id === out.id || (out.fee_operation_id && f.id === out.fee_operation_id))) || (out.client_id && f.client_id === out.client_id + ":fee"));
export function collapseTransfers(list, all = list) {
  const groups = new Map();
  all.forEach(o => { if (o.transfer_group && ["transfer", "saving"].includes(o.type) && !o.deleted_at) (groups.get(o.transfer_group) || groups.set(o.transfer_group, []).get(o.transfer_group)).push(o); });
  const legIds = new Set(), feeOf = new Map();
  for (const legs of groups.values()) {
    if (legs.length < 2) continue;
    legs.forEach(l => legIds.add(l.id));
    const out = legs.find(l => l.amount < 0);
    const fee = all.find(f => isFeeOf(f, out));
    if (fee) feeOf.set(fee.id, true);
  }
  const res = [], done = new Set();
  for (const o of list) {
    if (feeOf.has(o.id)) continue; // комиссия — мелкой строкой под переводом
    if (legIds.has(o.id)) {
      if (done.has(o.transfer_group)) continue;
      const legs = groups.get(o.transfer_group);
      const out = legs.find(l => l.amount < 0) || legs[0], inn = legs.find(l => l.amount > 0) || legs[1];
      const fee = all.find(f => isFeeOf(f, out));
      // в фильтре по счёту виден только его край — тогда обычная строка
      if (!list.includes(out) || !list.includes(inn)) { res.push(o); continue; }
      done.add(o.transfer_group);
      res.push({ ...out, _xfer: { out, inn, fee }, _pending: out._pending || inn._pending, _error: out._error || inn._error });
      continue;
    }
    res.push(o);
  }
  return res;
}
function transferRow(x, { date, flags }) {
  const { out, inn, fee } = x._xfer;
  const got = money2(inn);
  const sub = html`${flags}${TYPE_VIEW[out.type]?.short || "Перевод"}${fee ? html` · <span class="warn">комиссия 3%: ${money(-fee.amount)}</span>` : ""}${date ? ` · ${fmtDate(out.day)}` : ""} · ${fmtTime(out.ts)}`;
  return row({
    lead: html`<span class="cat-ico xfer-ico" style="--c:var(--text-3);--s:40px">${ico("swap", { size: 20 })}</span>`,
    title: `${accShort(out.account_id)} → ${accShort(inn.account_id)}`, sub,
    side: amt(Math.abs(got.main), { cur: got.cur, color: false, sign: false }),
    sideSub: got.second != null ? money(Math.abs(got.second), { cur: got.secondCur }) : "",
    act: "xfer", attrs: `data-id="${out.id}" data-cid="${esc(out.client_id || "")}"`,
    cls: `${x._pending ? "pending" : ""} swipe`,
  });
}
/** Карточка перевода: обе ноги (каждая открывается), комиссия, удалить. */
export function transferSheet(x, { onChanged } = {}) {
  const { out, inn, fee } = x._xfer;
  const s = openSheet({
    title: `${accShort(out.account_id)} → ${accShort(inn.account_id)}`,
    body: html`<div class="card list flush">
        ${row({ lead: html`<span class="sign-ico m">−</span>`, title: `Списано · ${out.account_name}`, sub: `${fmtDate(out.day, { year: true })} ${fmtTime(out.ts)}`, side: amt(out.amount, { cur: out.currency, color: false }), act: "leg", attrs: `data-leg="out"`, chevron: true })}
        ${row({ lead: html`<span class="sign-ico p">+</span>`, title: `Пришло · ${inn.account_name}`, sub: `${fmtDate(inn.day, { year: true })} ${fmtTime(inn.ts)}`, side: amt(inn.amount, { cur: inn.currency, color: false }), act: "leg", attrs: `data-leg="in"`, chevron: true })}
        ${fee ? row({ lead: html`<span class="sign-ico n">%</span>`, title: "Комиссия 3% (кредитные средства)", sub: "единственная часть перевода, что идёт в расходы", side: amt(fee.amount, { color: false }), act: "leg", attrs: `data-leg="fee"`, chevron: true }) : ""}
      </div>
      ${S.acc.get(out.account_id)?.transfer_fee_bp ? html`<div class="card">${creditToggle({ credit_fee: creditFeeOf(out), type: out.type, account_id: out.account_id }, out, { name: "xfer_credit" })}</div>` : ""}
      <p class="field-hint" style="margin:0">Перевод между своими — не расход и не доход: деньги переехали со счёта на счёт.</p>
      <button class="btn btn-danger-soft btn-lg btn-block" data-del>${ico("trash", { size: 18 })} Удалить перевод</button>`,
  });
  on(s.body, "change", 'input[name="xfer_credit"]', async i => {
    await patchOp(out, { credit_fee: i.checked }); tg.haptic("select");
    toast(i.checked ? "Комиссия 3% добавлена" : "Без комиссии — свои деньги"); s.close(); onChanged?.();
  });
  on(s.body, "click", "[data-leg]", b => { const op = { out, in: inn, fee }[b.dataset.leg]; s.close(); opSheet(op, { onChanged }); });
  on(s.body, "click", "[data-del]", async () => {
    if (!(await confirmSheet({ title: "Удалить перевод?", text: "Удалятся обе ноги и комиссия. Можно восстановить из ленты (с удалёнными).", ok: "Удалить", danger: true }))) return;
    await deleteOp(out); if (fee && !fee.is_fee) await deleteOp(fee); // временная отдельная комиссия — удалить вместе
    tg.haptic("warning"); toast("Удалил перевод"); s.close(); onChanged?.();
  });
  return s;
}

// ------------------------------------------------------------------ клавиатура суммы
export function keypadHtml({ save = true, saveLabel = "Сохранить", fn = "sliders" } = {}) {
  const k = d => html`<button type="button" class="key" data-key="${d}">${d}</button>`;
  return html`<div class="keypad">
    ${k("1")}${k("2")}${k("3")}<button type="button" class="key fn" data-key="back" aria-label="Стереть">${ico("backspace")}</button>
    ${k("4")}${k("5")}${k("6")}<button type="button" class="key fn" data-key="more" aria-label="Подробнее">${ico(fn, { size: 20 })}</button>
    ${k("7")}${k("8")}${k("9")}${save ? html`<button type="button" class="key save" data-key="save">${ico("check")}${saveLabel}</button>` : html`<button type="button" class="key fn" data-key="clear">C</button>`}
    ${save ? html`<button type="button" class="key fn tg-only" data-key="clear">C</button>` : ""}
    ${k(",")}${k("0")}<button type="button" class="key fn" data-key="000">000</button>
    ${save ? html`<button type="button" class="key fn tg-only" data-key="clear2" style="visibility:hidden"></button>` : html`<span></span>`}
  </div>`;
}
/** Логика клавиатуры: state.text — строка «1234,5». */
export function pressKey(text, key) {
  if (key === "back") return text.slice(0, -1);
  if (key === "clear" || key === "clear2") return "";
  if (key === ",") return text.includes(",") ? text : (text || "0") + ",";
  const [w, f] = text.split(",");
  if (f !== undefined && f.length >= 2) return text;
  if (key === "000") { if (!text || text === "0" || f !== undefined) return text; return (w + "000").length > 9 ? text : text + "000"; }
  if (f === undefined && w.length >= 9) return text;
  if (text === "0" && key !== ",") return key;
  return text + key;
}
export function displayAmount(text) {
  if (!text) return "0";
  const [w, f] = text.split(",");
  const ww = (w || "0").replace(/\B(?=(\d{3})+(?!\d))/g, " ");
  return f !== undefined ? `${ww},${f}` : ww;
}

// ------------------------------------------------------------------ выбор категории
export function pickCategory({ kind = "expense", selected = null, title = "Категория" } = {}) {
  return new Promise(res => {
    let done = false;
    const groups = kind === "income" ? incomeGroups() : expenseGroups();
    const s = openSheet({ roOk: true,
      title, full: true,
      body: html`<div class="search">${ico("search", { size: 18 })}<input class="input" data-q placeholder="Найти категорию" autocomplete="off"></div>
        <div data-list>${groups.map(g => html`<div class="cat-group" data-g="${g.code}">
          <div class="sec-title"><span style="color:color-mix(in srgb, ${groupColor(g.code, g.color)} 70%, var(--text))">${g.name}</span></div>
          <div class="cat-grid">${g.categories.filter(c => !c.is_archived).map(c => html`<button type="button" class="cat-cell ${c.id === selected ? "on" : ""}" data-cat="${c.id}" data-name="${c.name.toLowerCase()} ${(c.hint || "").toLowerCase()}">
            ${catIco(c.code, g.code, { size: 46 })}<span>${c.name}</span></button>`)}</div></div>`)}</div>`,
      onClose: () => { if (!done) res(null); },
    });
    on(s.body, "click", "[data-cat]", b => { done = true; tg.haptic("select"); res(Number(b.dataset.cat)); s.close(); });
    s.body.querySelector("[data-q]").addEventListener("input", e => {
      const q = e.target.value.trim().toLowerCase();
      s.body.querySelectorAll("[data-cat]").forEach(b => { b.style.display = !q || b.dataset.name.includes(q) ? "" : "none"; });
      s.body.querySelectorAll(".cat-group").forEach(g => { g.style.display = [...g.querySelectorAll("[data-cat]")].some(b => b.style.display !== "none") ? "" : "none"; });
    });
  });
}

// ------------------------------------------------------------------ выбор счёта
export function pickAccount({ selected = null, exclude = null, title = "Счёт", amount = null, type = null, person = null } = {}) {
  return new Promise(res => {
    let done = false;
    const list = accounts().filter(a => a.id !== exclude);
    const s = openSheet({ roOk: true,
      title,
      body: html`<div class="card list flush sheet-list" style="background:transparent">${list.map(a => {
        const fee = amount ? feeFor({ account_id: a.id, amount: -Math.abs(amount), type, person_id: person }) : null;
        return row({
          lead: html`<span class="acc-ico acc-${a.kind}">${ico(a.kind === "credit_card" ? "card" : a.kind === "crypto" ? "coins" : a.kind === "cash" ? "wallet" : "bank", { size: 20 })}</span>`,
          title: a.name, sub: a.kind === "credit_card" ? `доступно ${money(a.credit_available)}${fee ? ` · +3% = ${money(fee)}` : ""}` : `остаток ${money(a.balance, { cur: a.currency })}`,
          side: a.id === selected ? raw(`<span class="pos">${ico("check")}</span>`) : "", act: "acc", attrs: `data-acc="${a.id}"`,
        });
      })}</div>`,
      onClose: () => { if (!done) res(null); },
    });
    on(s.body, "click", "[data-acc]", b => { done = true; tg.haptic("select"); res(Number(b.dataset.acc)); s.close(); });
  });
}

// ------------------------------------------------------------------ выбор человека
export function pickPerson({ selected = null, title = "Кто", debtorsFirst = false, onlyIds = null } = {}) {
  return new Promise(res => {
    let done = false;
    let people = allPeople();
    if (onlyIds) people = people.filter(p => onlyIds.includes(p.id));
    people.sort((a, b) => (debtorsFirst ? b.owed_to_me - a.owed_to_me : 0) || a.display_name.localeCompare(b.display_name, "ru"));
    const list = q => people.filter(p => !q || p.display_name.toLowerCase().includes(q));
    const draw = q => html`${list(q).map(p => row({
      lead: avatar(p.display_name, p.photo_url, { size: 40 }), title: p.display_name,
      sub: p.owed_to_me > 0 ? `должен ${money(p.owed_to_me)}` : p.i_owe > 0 ? `я должен ${money(p.i_owe)}` : ({ friend: "друг", family: "семья", partner: "близкий человек", colleague: "коллега" }[p.relation] || ""),
      side: p.id === selected ? raw(`<span class="pos">${ico("check")}</span>`) : "", act: "p", attrs: `data-p="${p.id}"`,
    }))}`;
    const s = openSheet({
      title, full: true,
      body: html`<div class="search">${ico("search", { size: 18 })}<input class="input" data-q placeholder="Имя" autocomplete="off"></div>
        <button class="btn btn-soft btn-block" data-new>${ico("userPlus", { size: 18 })} Новый человек</button>
        <div class="sheet-list" data-list>${draw("")}</div>`,
      onClose: () => { if (!done) res(null); },
    });
    on(s.body, "click", "[data-p]", b => { done = true; tg.haptic("select"); res(Number(b.dataset.p)); s.close(); });
    s.body.querySelector("[data-q]").addEventListener("input", e => render(s.body.querySelector("[data-list]"), draw(e.target.value.trim().toLowerCase())));
    s.body.querySelector("[data-new]").onclick = async () => {
      const p = await newPersonSheet(s.body.querySelector("[data-q]").value.trim());
      if (p) { done = true; res(p.id); s.close(); }
    };
  });
}

export function newPersonSheet(name = "") {
  return new Promise(res => {
    let done = false;
    const s = openSheet({
      title: "Новый человек",
      body: html`<label class="field"><span class="field-label">Как показывать</span><input class="input" name="display_name" value="${name}" placeholder="Бакыт" autocomplete="off"></label>
        <label class="field"><span class="field-label">Полное имя (как в выписках)</span><input class="input" name="full_name" placeholder="Асанов Бакыт" autocomplete="off"></label>
        <label class="field"><span class="field-label">Кто это</span><select class="select" name="relation">
          <option value="friend">Друг</option><option value="family">Семья</option><option value="colleague">Коллега</option><option value="partner">Близкий человек</option><option value="other">Другое</option></select></label>
        <label class="field"><span class="field-label">Телефон</span><input class="input" name="phone" inputmode="tel" placeholder="+996…" autocomplete="off"></label>
        <button class="btn btn-primary btn-lg btn-block" data-ok>Добавить</button>`,
      onClose: () => { if (!done) res(null); },
    });
    setTimeout(() => s.body.querySelector("[name=display_name]").focus(), 280);
    s.body.querySelector("[data-ok]").onclick = async () => {
      const f = n => s.body.querySelector(`[name=${n}]`).value.trim();
      if (!f("display_name")) { toast("Впиши имя", { kind: "err" }); return; }
      const full = f("full_name") || null;
      const body = { display_name: f("display_name"), full_name: full, relation: f("relation"), phone: f("phone") || null, aliases: full ? [full] : [] };
      const p = await entityCreate("person", "people", body, { ...body, telegram: null, notes: null, photo_url: null, aliases: (body.aliases).map((a, i) => ({ id: -i - 1, alias: a, source: "manual" })), is_archived: false, owed_to_me: 0, i_owe: 0, version: 1 }, { label: "новый человек" });
      done = true; tg.haptic("success"); toast(`Добавил: ${p.display_name}`); res(p); s.close();
    };
  });
}

// ------------------------------------------------------------------ карточка операции
const TYPES_EDIT = ["expense", "income", "found", "loan_out", "loan_back", "my_debt", "for_other", "transfer", "inflow", "saving"];
/** Карточка операции в чужом бюджете (только просмотр, T2-3 = T3-1): те же сведения, без полей и кнопок записи. */
function opViewSheet(op) {
  const v = opView(op), m = money2(op);
  const kv = (k, val) => (val === null || val === undefined || val === "" ? "" : row({ title: k, side: val, cls: "no-lead kv-row" }));
  return openSheet({
    title: op.is_fee ? "Комиссия 3%" : "Операция", full: true,
    body: html`<div class="op-head">${catIco(op.category_code, op.group_code, { size: 56, emoji: v.emoji, color: v.color })}
      <div class="op-head-main"><div class="op-head-title">${opTitle(op)}</div><div class="row-sub">${fmtDay(op.day)} · ${fmtTime(op.ts)} · ${({ manual: "вручную", import: "из выписки", bot: "из бота", template: "шаблон", migration: "перенос" })[op.source] || op.source}</div></div></div>
      <div class="card op-view-sum">${amt(m.main, { cur: m.cur, color: op.type !== "transfer", cls: "lg" })}${m.second != null ? html`<div class="row-sub">${money(m.second, { cur: m.secondCur })}</div>` : ""}</div>
      <div class="card list flush">
        ${kv("Тип", TYPE_VIEW[op.type]?.label || op.type)}
        ${op.type === "expense" || op.type === "income" ? kv("Категория", op.category_name || "без категории") : ""}
        ${kv("Счёт", S.acc.get(op.account_id)?.name || op.account_name)}
        ${kv("Человек", op.person_name)}
        ${kv("Где / что", realMerchant(op) && realMerchant(op) !== op.person_name ? realMerchant(op) : null)}
        ${kv("Комментарий", op.comment)}
        ${op.one_off ? kv("Разовая трата", "да") : ""}
        ${op.deleted_at ? kv("Удалена", fmtDate(op.deleted_at.slice(0, 10), { year: true })) : ""}
      </div>`,
  });
}
export function opSheet(op, { onChanged } = {}) {
  if (readOnly()) return opViewSheet(op);
  // сумма — в валюте записи (orig_*, если записано в $ с сомового счёта); курс правится для $ (PATCH rate_e4)
  const ocur = op.orig_currency && op.orig_currency !== op.currency ? op.orig_currency : (op.currency || "KGS");
  const oamt = op.orig_currency && op.orig_currency !== op.currency ? op.orig_amount : op.amount;
  const orate = op.orig_rate_e4 || (op.currency === "USD" ? op.rate_e4 : null);
  const st = { ...op, cur: ocur, amountText: toInput(Math.abs(oamt)), rateText: orate ? fmtRate(orate) : "", date: op.day, time: fmtTime(op.ts) };
  // знак: тип не меняли — как был (возврат магазина с плюсом остаётся плюсом); сменили — по таблице §4.6
  const sign = () => (st.type === op.type ? (op.amount >= 0 ? 1 : -1) : ["income", "loan_back", "inflow", "found"].includes(st.type) ? 1 : -1);
  const v = () => opView(st);
  const draw = () => html`
    <div class="op-head">${catIco(st.category_code, st.group_code, { size: 56, emoji: v().emoji, color: v().color })}
      <div class="op-head-main"><div class="op-head-title">${opTitle(st)}</div><div class="row-sub">${fmtDay(st.date)} · ${st.time} · ${({ manual: "вручную", import: "из выписки", bot: "из бота", template: "шаблон", migration: "перенос" })[st.source] || st.source}</div></div></div>
    ${op._pending ? html`<div class="note warn">${ico("cloudOff", { size: 18 })}<span>Ещё не отправлено на сервер — уйдёт, как появится сеть.</span></div>` : ""}
    ${op.status === "review" && op.question ? html`<div class="note warn">${ico("alert", { size: 18 })}<span>${op.question}</span></div>` : ""}
    <div class="form-2 amount-cur-row"><label class="field"><span class="field-label">Сумма</span><input class="input input-lg" name="amount" inputmode="decimal" value="${st.amountText}"></label>
      <div class="field"><span class="field-label">Валюта</span><div class="cur-seg big">${[["KGS", "сом"], ["USD", "$"]].map(([c, l]) => html`<button type="button" class="${st.cur === c ? "on" : ""}" data-cur="${c}">${l}</button>`)}</div></div></div>
    ${st.cur === "USD" ? html`<label class="field"><span class="field-label">Курс этой записи, сом за $1 ${op.amount_kgs ? html`<span class="muted">· сейчас ≈ ${money(Math.abs(op.amount_kgs), { round: true })}</span>` : ""}</span><input class="input" name="rate" inputmode="decimal" value="${st.rateText || fmtRate(S.meta.rate.rate_e4)}"></label>` : ""}
    <div class="field"><span class="field-label">Тип</span><div class="chips">${TYPES_EDIT.map(t => chip(TYPE_VIEW[t].short, { on: st.type === t, act: "type", val: t }))}</div></div>
    ${st.type === "expense" || st.type === "income" ? html`<button class="pick" data-pick="cat">${catIco(st.category_code, st.group_code, { size: 36 })}<span class="pick-main"><small>Категория</small>${st.category_name || "выбрать"}</span>${ico("chevR", { size: 18 })}</button>` : ""}
    <button class="pick" data-pick="acc"><span class="acc-ico">${ico("card", { size: 20 })}</span><span class="pick-main"><small>Счёт</small>${S.acc.get(st.account_id)?.name || "—"}</span>${ico("chevR", { size: 18 })}</button>
    <button class="pick" data-pick="person">${st.person_id ? avatar(st.person_name || "", null, { size: 36 }) : html`<span class="acc-ico">${ico("user", { size: 20 })}</span>`}<span class="pick-main"><small>Человек</small>${st.person_name || "нет"}</span>${ico("chevR", { size: 18 })}</button>
    <div class="form-2"><label class="field"><span class="field-label">Дата</span><input class="input" type="date" name="date" value="${st.date}"></label>
      <label class="field"><span class="field-label">Время</span><input class="input" type="time" name="time" value="${st.time}"></label></div>
    <label class="field"><span class="field-label">Где / что</span><input class="input" name="merchant" value="${st.merchant || ""}" placeholder="Кофейня, магазин…" autocomplete="off"></label>
    <label class="field"><span class="field-label">Комментарий</span><input class="input" name="comment" value="${st.comment || ""}" autocomplete="off"></label>
    ${creditToggle(st, op)}
    ${st.type === "expense" ? toggle("one_off", st.one_off, { label: "Разовая трата", sub: "не входит в средние траты" }) : ""}
    ${hasFeature("split") && op.type === "expense" && op.amount < 0 && !op.is_fee && !op.deleted_at && op.id > 0 ? html`<button class="btn btn-soft btn-block" data-split>${ico("users", { size: 18 })} Разделить счёт с людьми</button>` : ""}
    ${hasFeature("shared") && op.type === "expense" && op.amount < 0 && !op.is_fee && !op.deleted_at && op.id > 0 && (op.currency || "KGS") === "KGS" ? html`<button class="btn btn-soft btn-block" data-shared>${ico("home", { size: 18 })} В общие траты</button>` : ""}
    <div class="btn-row">${op.deleted_at ? html`<button class="btn btn-lg btn-soft" data-restore>${ico("undo", { size: 18 })} Восстановить</button>` : html`<button class="btn btn-lg btn-danger-soft" data-del>${ico("trash", { size: 18 })} Удалить</button>`}
      <button class="btn btn-lg btn-primary" data-save>Сохранить</button></div>`;
  const s = openSheet({ title: op.is_fee ? "Комиссия 3%" : "Операция", body: draw, full: true });
  const redraw = () => { syncInputs(); s.render(draw()); };
  function syncInputs() {
    const g = n => s.body.querySelector(`[name=${n}]`);
    if (g("amount")) st.amountText = g("amount").value;
    if (g("rate")) st.rateText = g("rate").value;
    if (g("date")) st.date = g("date").value;
    if (g("time")) st.time = g("time").value;
    if (g("merchant")) st.merchant = g("merchant").value.trim() || null;
    if (g("comment")) st.comment = g("comment").value.trim() || null;
    if (g("one_off")) st.one_off = g("one_off").checked;
    if (g("credit_fee") && !g("credit_fee").disabled) st.credit_fee = g("credit_fee").checked;
  }
  on(s.body, "click", "[data-cur]", b => { syncInputs(); st.cur = b.dataset.cur; redraw(); });
  on(s.body, "click", "[data-act=type]", async b => {
    syncInputs(); st.type = b.dataset.val;
    if ((st.type === "expense" || st.type === "income") && (!st.category_id || (S.catGroup.get(st.category_id)?.kind === "income") !== (st.type === "income"))) {
      const id = await pickCategory({ kind: st.type === "income" ? "income" : "expense" });
      setCat(id);
    }
    if (["expense", "income"].indexOf(st.type) < 0) { st.category_id = null; st.category_code = null; st.category_name = null; st.group_code = null; }
    redraw();
  });
  function setCat(id) { if (!id) return; const c = S.cat.get(id), g = S.catGroup.get(id); Object.assign(st, { category_id: id, category_code: c.code, category_name: c.name, group_code: g.code, group_name: g.name }); }
  on(s.body, "click", "[data-pick]", async b => {
    syncInputs();
    const k = b.dataset.pick;
    if (k === "cat") { setCat(await pickCategory({ kind: st.type === "income" ? "income" : "expense", selected: st.category_id })); }
    if (k === "acc") { const id = await pickAccount({ selected: st.account_id }); if (id) { st.account_id = id; st.account_name = S.acc.get(id).name; } }
    if (k === "person") { const id = await pickPerson({ selected: st.person_id }); if (id) { st.person_id = id; st.person_name = allPeople().find(p => p.id === id)?.display_name; } }
    redraw();
  });
  on(s.body, "click", "[data-save]", async () => {
    syncInputs();
    const a = parseAmount(st.amountText);
    if (!a) { toast("Впиши сумму", { kind: "err" }); return; }
    const signed = sign() * Math.abs(a);
    const patch = {};
    // по контракту (схема 3) amount в PATCH всегда идёт вместе со своей валютой
    if (signed !== oamt || st.cur !== ocur) { patch.amount = signed; patch.currency = st.cur; }
    const r = st.cur === "USD" ? parseAmount(st.rateText) : null;
    if (r && r * 100 !== orate) patch.rate_e4 = r * 100;
    if (st.type !== op.type) patch.type = st.type;
    if (st.category_id !== op.category_id) patch.category_id = st.category_id;
    if (st.account_id !== op.account_id) patch.account_id = st.account_id;
    if (st.person_id !== op.person_id) patch.person_id = st.person_id;
    if ((st.merchant || null) !== (op.merchant || null)) patch.merchant = st.merchant;
    if ((st.comment || null) !== (op.comment || null)) patch.comment = st.comment;
    if (!!st.one_off !== !!op.one_off) patch.one_off = !!st.one_off;
    if (st.credit_fee !== undefined && hasFeature("credit_fee") && !!st.credit_fee !== creditFeeOf(op)) patch.credit_fee = !!st.credit_fee;
    const ts = `${st.date}T${st.time || "12:00"}:${(op.ts || "").slice(17, 19) || "00"}+06:00`;
    if (st.date !== op.day || st.time !== fmtTime(op.ts)) patch.ts = ts;
    if (op.status === "review" && (patch.category_id || patch.type)) patch.status = "ok";
    if (!Object.keys(patch).length) { s.close(); return; }
    await patchOp(op, patch);
    tg.haptic("success");
    toast(patch.category_id && op.source === "import" ? "Исправил · запомню на будущее" : "Сохранил");
    s.close(); onChanged?.();
  });
  on(s.body, "click", "[data-shared]", async () => {
    let space = null;
    try { space = ((await apiGet("shared", {}, { fresh: true })).items || [])[0]; } catch (e) { toast(e.message || "Не загрузилось", { kind: "err" }); return; }
    if (!space) { toast("Сначала выбери соседа: «Ещё» → «Квартира»", { timeout: 4500 }); return; }
    const { expenseSheet } = await import("./shared.js");
    s.close();
    expenseSheet({ space, op, onDone: () => onChanged?.() });
  });
  on(s.body, "click", "[data-split]", async () => {
    const { splitSheet } = await import("../split.js");
    s.close();
    // не ждём шторку внутри обработчика: защита от двойного нажатия (ключ по классу «btn») держала бы кнопку «Разделить» в ней
    splitSheet({ amount: Math.abs(op.amount), currency: op.currency,  /* в валюте счёта (§4.21) */ account_id: op.account_id, category_id: op.category_id, merchant: op.merchant || undefined, comment: op.comment || undefined, ts: op.ts, replaceOp: op })
      .then(r => { if (r) onChanged?.(); });
  });
  on(s.body, "click", "[data-del]", async () => {
    if (!(await confirmSheet({ title: "Удалить операцию?", text: `${opTitle(op)} · ${money(op.amount, { cur: op.currency })}. Можно будет восстановить из ленты.`, ok: "Удалить", danger: true }))) return;
    await deleteOp(op); tg.haptic("warning");
    toast("Удалил", { action: "Вернуть", onAction: () => restoreOp({ ...op }), timeout: 5000 });
    s.close(); onChanged?.();
  });
  on(s.body, "click", "[data-restore]", async () => { await restoreOp(op); toast("Восстановил"); s.close(); onChanged?.(); });
  return s;
}

export function accIcon(kind) { return ico(kind === "credit_card" ? "card" : kind === "crypto" ? "coins" : kind === "cash" ? "wallet" : "bank", { size: 20 }); }
export { fmtNum, money, uuid, last };
