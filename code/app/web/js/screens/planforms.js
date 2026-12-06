// Формы плана — общие для «Плана» и «На руках» (волна 4, отзыв владельца №6):
// обязательные платежи, ожидаемые доходы, планируемые покупки — добавить, изменить, удалить; «оплачено» / «пришло».
// Все изменения — через очередь (entityPatch / entityCreate), onDone() — перечитать экран.
import { html, raw, ico, chip, toggle, on, toast, openSheet, confirmSheet, catIco } from "../ui.js";
import { money, fmtNum, fmtMonth, parseAmount, toInput, todayStr, thisMonth, uuid } from "../format.js";
import { S, entityPatch, entityCreate, entityLocal, accounts, accShort, catByCode } from "../store.js";
import { pickCategory } from "./common.js";
import { apiGet, apiSend, invalidate } from "../api.js";
import { tg } from "../tg.js";

export const KIND_LABEL = { monthly: "каждый месяц", yearly: "раз в год", once: "один раз" };
const usd = (a, c) => (c === "USD" ? `$${fmtNum(a)}` : money(a));
const kgsOf = (amount, cur) => (amount == null ? null : cur === "USD" ? Math.round(amount * S.meta.rate.rate_e4 / 10000) : amount);
const curSelect = cur => html`<select class="select" name="currency"><option value="KGS" ${cur === "KGS" ? raw("selected") : ""}>сом</option><option value="USD" ${cur === "USD" ? raw("selected") : ""}>$</option></select>`;

/** Удалить сущность плана (DELETE через очередь) с подтверждением. */
async function remove(entity, path, title, onDone, s) {
  if (!(await confirmSheet({ title: `Удалить «${title}»?`, text: "Пропадёт из плана и из «На руках». Операции, если были, останутся.", ok: "Удалить", danger: true }))) return;
  await entityPatch(entity, idFromPath(path), { _deleted: true }, { method: "DELETE", path, body: null, label: `удалить: ${title}` });
  tg.haptic("warning"); toast(`Удалил «${title}»`); s.close(); onDone?.();
}
const idFromPath = p => Number(p.split("/")[1]);

// ------------------------------------------------------------------ обязательный платёж
export function obligationSheet(o, { onDone, month = thisMonth() } = {}) {
  if (o && o.id < 0) { toast("Ещё сохраняется — открою через секунду", { timeout: 1800 }); setTimeout(() => onDone?.(), 900); return null; }
  const isNew = !o;
  o = o || { title: "", kind: "monthly", amount: null, currency: "KGS", day_of_month: Number(todayStr().slice(8)), month_of_year: null, mandatory: true, paid_this_period: false };
  const s = openSheet({
    title: isNew ? "Новый обязательный платёж" : o.title,
    body: html`${!isNew ? (o.paid_this_period
        ? html`<div class="note" style="align-items:center">${ico("checkCircle", { size: 18, cls: "pos" })}<span style="flex:1">Оплачено за ${fmtMonth(month).toLowerCase()}</span><button class="btn btn-sm" data-unpaid>Снять отметку</button></div>`
        : html`<button class="btn btn-lg btn-block btn-pos" data-paid>${ico("check", { size: 18 })} Оплачено за ${fmtMonth(month).toLowerCase()}</button>`) : ""}
      <label class="field"><span class="field-label">Название</span><input class="input" name="title" maxlength="60" value="${o.title}" placeholder="Claude Max" autocomplete="off"></label>
      <div class="form-2"><label class="field"><span class="field-label">Сумма</span><input class="input" name="amount" inputmode="decimal" value="${o.amount != null ? toInput(o.amount) : ""}" placeholder="пусто — не знаю"></label>
        <label class="field"><span class="field-label">Валюта</span>${curSelect(o.currency)}</label></div>
      <div class="form-2"><label class="field"><span class="field-label">Как часто</span><select class="select" name="kind">${Object.entries(KIND_LABEL).map(([k, v]) => html`<option value="${k}" ${k === o.kind ? raw("selected") : ""}>${v}</option>`)}</select></label>
        <label class="field"><span class="field-label">Число месяца</span><input class="input" name="day" inputmode="numeric" value="${o.day_of_month || ""}"></label></div>
      <label class="field" data-yearly ${o.kind === "yearly" ? "" : raw('hidden')}><span class="field-label">Месяц (для годового)</span><input class="input" name="moy" inputmode="numeric" value="${o.month_of_year || ""}" placeholder="10 — октябрь"></label>
      ${toggle("mandatory", o.mandatory, { label: "Обязательный", sub: "спишется в любом случае" })}
      ${toggle("incf", o.include_in_forecast ?? true, { label: "Учитывать в «На руках»" })}
      <button class="btn btn-primary btn-lg btn-block" data-ok>${isNew ? "Добавить" : "Сохранить"}</button>
      ${!isNew ? html`<button class="btn btn-danger-soft btn-block" data-del>${ico("trash", { size: 18 })} Удалить платёж</button>` : ""}`,
  });
  const g = n => s.body.querySelector(`[name=${n}]`);
  g("kind").addEventListener("change", () => { s.body.querySelector("[data-yearly]").hidden = g("kind").value !== "yearly"; });
  on(s.body, "click", "[data-paid]", async () => {
    await entityPatch("obligation", o.id, { paid_this_period: true }, { method: "POST", path: `obligations/${o.id}/paid`, body: { period: month, status: "paid" }, label: `оплачено: ${o.title}` });
    tg.haptic("success"); toast(`${o.title}: оплачено`); s.close(); onDone?.();
  });
  // снять свою отметку (DELETE …/paid?period=); если ядро нашло операцию оплаты за месяц — платёж остаётся оплаченным
  on(s.body, "click", "[data-unpaid]", async () => {
    const r = await entityPatch("obligation", o.id, { paid_this_period: false }, { method: "DELETE", path: `obligations/${o.id}/paid?period=${month}`, body: null, label: `снять «оплачено»: ${o.title}` });
    s.close(); onDone?.();
    const res = await r.done.catch(() => null);
    if (!res) return;
    if (res.data?.id === o.id && res.data.paid_this_period) {
      entityLocal("obligation", o.id, { paid_this_period: true });
      toast(`Отметку снял, но «${o.title}» всё равно оплачен: за ${fmtMonth(month).toLowerCase()} есть операция оплаты`, { timeout: 5000 });
    } else toast(`${o.title}: отметка снята — снова в «На руках»`);
    onDone?.();
  });
  on(s.body, "click", "[data-ok]", async () => {
    const body = { title: g("title").value.trim(), amount: parseAmount(g("amount").value), currency: g("currency").value, kind: g("kind").value,
      day_of_month: Number(g("day").value) || null, mandatory: g("mandatory").checked, include_in_forecast: g("incf").checked };
    if (body.kind === "yearly") body.month_of_year = Number(g("moy").value) || null;
    if (!body.title) { toast("Впиши название", { kind: "err" }); return; }
    if (body.day_of_month && (body.day_of_month < 1 || body.day_of_month > 31)) { toast("Число — от 1 до 31", { kind: "err" }); return; }
    const view = { ...body, amount_kgs: kgsOf(body.amount, body.currency) };
    if (isNew) await entityCreate("obligation", "obligations", body, { ...view, paid_this_period: false, next_due: null, version: 1 }, { label: `обязательный: ${body.title}`, clientId: false });
    else if (same(body, o)) { s.close(); toast("Без изменений", { timeout: 1500 }); return; }
    else await entityPatch("obligation", o.id, view, { path: `obligations/${o.id}`, body: { version: o.version, ...body } });
    tg.haptic("success"); toast(isNew ? "Добавил" : "Сохранил"); s.close(); onDone?.();
  });
  on(s.body, "click", "[data-del]", () => remove("obligation", `obligations/${o.id}`, o.title, onDone, s));
  return s;
}

// ------------------------------------------------------------------ ожидаемый доход
export function incomeSheet(i, { onDone } = {}) {
  if (i && i.id < 0) { toast("Ещё сохраняется — открою через секунду", { timeout: 1800 }); setTimeout(() => onDone?.(), 900); return null; }
  const isNew = !i;
  const today = todayStr();
  i = i || { title: "", amount: null, currency: "KGS", window_from: today, window_to: today, include_in_forecast: true, account_id: null, note: null, status: "expected" };
  const st = { acc: i.account_id };
  const s = openSheet({
    title: isNew ? "Ожидаемый доход" : i.title,
    body: html`<label class="field"><span class="field-label">Что</span><input class="input" name="title" maxlength="60" value="${i.title}" placeholder="Микропроект" autocomplete="off"></label>
      <div class="form-2"><label class="field"><span class="field-label">Сумма</span><input class="input" name="amount" inputmode="decimal" value="${i.amount != null ? toInput(i.amount) : ""}"></label>
        <label class="field"><span class="field-label">Валюта</span>${curSelect(i.currency)}</label></div>
      <div class="form-2"><label class="field"><span class="field-label">Ждать с</span><input class="input" type="date" name="from" value="${i.window_from || ""}"></label>
        <label class="field"><span class="field-label">по</span><input class="input" type="date" name="to" value="${i.window_to || ""}"></label></div>
      <div class="field"><span class="field-label">Куда придёт</span><div class="chips wrap">${chip("не знаю", { on: !st.acc, act: "acc", val: "" })}${accounts().map(a => chip(accShort(a), { on: st.acc === a.id, act: "acc", val: a.id }))}</div></div>
      <label class="field"><span class="field-label">Заметка</span><input class="input" name="note" value="${i.note || ""}" autocomplete="off"></label>
      ${toggle("inc", i.include_in_forecast, { label: "Учитывать в «На руках»" })}
      <button class="btn btn-primary btn-lg btn-block" data-ok>${isNew ? "Добавить" : "Сохранить"}</button>
      ${!isNew && i.status === "expected" ? html`<button class="btn btn-soft btn-block" data-recv>${ico("check", { size: 18 })} Пришло — записать доход…</button>` : ""}
      ${!isNew ? html`<button class="btn btn-danger-soft btn-block" data-del>${ico("trash", { size: 18 })} Удалить</button>` : ""}`,
  });
  const g = n => s.body.querySelector(`[name=${n}]`);
  on(s.body, "click", "[data-act=acc]", b => { st.acc = b.dataset.val ? Number(b.dataset.val) : null; s.body.querySelectorAll("[data-act=acc]").forEach(x => x.classList.toggle("on", x === b)); });
  on(s.body, "click", "[data-recv]", () => { s.close(); receiveSheet(i, { onDone }); });
  on(s.body, "click", "[data-ok]", async () => {
    const body = { title: g("title").value.trim(), amount: parseAmount(g("amount").value), currency: g("currency").value,
      window_from: g("from").value, window_to: g("to").value || g("from").value, account_id: st.acc, note: g("note").value.trim() || null, include_in_forecast: g("inc").checked };
    if (!body.title || !body.amount) { toast("Нужны название и сумма", { kind: "err" }); return; }
    if (!body.window_from) { toast("Когда ждать?", { kind: "err" }); return; }
    if (body.window_to < body.window_from) { toast("«По» раньше «с»", { kind: "err" }); return; }
    if (!isNew && same(body, i)) { s.close(); toast("Без изменений", { timeout: 1500 }); return; }
    const view = { ...body, amount_kgs: kgsOf(body.amount, body.currency) };
    if (isNew) await entityCreate("income", "incomes", { source: "other", ...body }, { source: "other", ...view, plan_id: null, status: "expected", operation_id: null, version: 1 }, { label: `доход: ${body.title}` });
    else await entityPatch("expected_income", i.id, view, { path: `incomes/${i.id}`, body: { version: i.version, ...body } });
    tg.haptic("success"); toast(isNew ? "Добавил" : "Сохранил"); s.close(); onDone?.();
  });
  on(s.body, "click", "[data-del]", () => remove("expected_income", `incomes/${i.id}`, i.title, onDone, s));
  return s;
}

/** одинаково ли (правка без изменений не уходит на сервер — пустые update в журнале) */
function same(body, orig) {
  return Object.keys(body).every(k => {
    const a = body[k] ?? null, b = orig?.[k] ?? null;
    return a === b || (typeof a === "number" && Number(a) === Number(b)) || (a === "" && b === null) || (a === null && b === "");
  });
}

/** FM T4-4: доход уже записан (предупреждение income_maybe_received) — привязать эту запись к ожиданию, новую не создавать.
 *  Отмена — только статус «ждём»: привязанная запись своя (из выписки или ручная), в корзину её не отправляем. */
export async function linkReceived(i, opId, day, { onDone } = {}) {
  if (!(await confirmSheet({ title: `«${i.title}» пришло?`, text: `Привяжу доход, записанный ${day || "раньше"}, к этому ожиданию — второй раз он в прогнозе не посчитается. Новую запись не создам.`, ok: "Да, пришло" }))) return;
  const r = await entityPatch("expected_income", i.id, { status: "received", operation_id: opId }, { method: "POST", path: `incomes/${i.id}/receive`, body: { operation_id: opId }, label: `пришло: ${i.title}` });
  invalidate("incomes", "forecast", "reports");
  tg.haptic?.("success"); onDone?.();
  toast("Отметил как пришло", { action: "Отменить", timeout: 6000, onAction: async () => {
    try { await r?.done; } catch {}
    const month = (i.window_from || i.date || todayStr()).slice(0, 7);
    let fresh = i; try { fresh = (await apiGet("incomes", { month }, { fresh: true })).items?.find(x => x.id === i.id) || i; } catch {}
    await entityPatch("expected_income", i.id, { status: "expected" }, { path: `incomes/${i.id}`, body: { version: fresh.version, status: "expected" }, label: `вернуть в ожидаемые: ${i.title}` });
    invalidate("incomes", "forecast", "reports"); onDone?.();
  } });
}

/** «Вернуть в ожидаемые»: статус — снова «ждём», запись дохода, созданную «пришло», — в корзину (её можно восстановить из ленты). */
export async function unreceiveIncome(i, { onDone, ask = true } = {}) {
  const month = (i.window_from || i.date || todayStr()).slice(0, 7);
  let fresh = i;
  try { fresh = (await apiGet("incomes", { month }, { fresh: true })).items?.find(x => x.id === i.id) || i; } catch {}
  if (ask && !(await confirmSheet({ title: `Вернуть «${i.title}» в ожидаемые?`, text: fresh.operation_id ? "Запись дохода в ленте уйдёт в корзину, доход снова будет в прогнозе «ждём»." : "Доход снова будет в прогнозе «ждём».", ok: "Вернуть" }))) return false;
  await entityPatch("expected_income", i.id, { status: "expected" }, { path: `incomes/${i.id}`, body: { version: fresh.version, status: "expected" }, label: `вернуть в ожидаемые: ${i.title}` });
  if (fresh.operation_id) await apiSend("DELETE", `operations/${fresh.operation_id}`, null, { label: "доход — в корзину" });
  invalidate("incomes", "forecast", "operations", "reports");
  toast("Вернул в ожидаемые"); tg.haptic?.("select"); onDone?.();
  return true;
}

export function receiveSheet(i, { onDone } = {}) {
  const st = { acc: i.account_id || S.meta.accounts.find(a => a.currency === i.currency && !a.is_archived && (i.currency === "USD" ? a.kind === "crypto" : a.kind === "bank" || a.kind === "debit_card"))?.id
    || S.meta.accounts.find(a => a.currency === i.currency && !a.is_archived)?.id };
  const s = openSheet({
    title: `Пришло: ${i.title}`,
    body: html`<label class="field"><span class="field-label">Сколько пришло, ${i.currency === "USD" ? "$" : "сом"}</span><input class="input input-lg" name="amount" inputmode="decimal" value="${toInput(i.amount)}"></label>
      <div class="field"><span class="field-label">Куда</span><div class="chips wrap">${accounts().map(a => chip(accShort(a), { on: st.acc === a.id, act: "acc", val: a.id }))}</div></div>
      <p class="field-hint">Создаст операцию дохода. Если она уже есть из выписки — импорт склеит их.</p>
      <button class="btn btn-pos btn-lg btn-block" data-ok>${ico("check", { size: 18 })} Записать доход</button>`,
  });
  on(s.body, "click", "[data-act=acc]", b => { st.acc = Number(b.dataset.val); s.body.querySelectorAll("[data-act=acc]").forEach(x => x.classList.toggle("on", x === b)); });
  on(s.body, "click", "[data-ok]", async () => {
    const amount = parseAmount(s.body.querySelector("[name=amount]").value) || i.amount;
    const r = await entityPatch("expected_income", i.id, { status: "received" }, { method: "POST", path: `incomes/${i.id}/receive`, body: { client_id: uuid(), account_id: st.acc, amount, currency: i.currency }, label: `пришло: ${i.title}` });
    tg.haptic("success"); s.close(); onDone?.();
    toast(`Отметил как пришло · ${usd(amount, i.currency)}`, { action: "Отменить", timeout: 6000, onAction: async () => { try { await r?.done; } catch {} unreceiveIncome(i, { onDone, ask: false }); } });
  });
  return s;
}

// ------------------------------------------------------------------ постоянный доход (каждый месяц N–M числа)
// /income-plans: из плана ядро само заводит ожидание на каждый месяц. PATCH — без version (ответ B1).
export function incomePlanSheet(pl, { onDone } = {}) {
  const isNew = !pl;
  if (pl && pl.id < 0) { toast("Ещё сохраняется — открою через секунду", { timeout: 1800 }); setTimeout(() => onDone?.(), 900); return null; }
  pl = pl || { title: "", amount: null, currency: "KGS", day_from: 10, day_to: 14, account_id: null, note: null };
  const st = { acc: pl.account_id };
  const s = openSheet({
    title: isNew ? "Постоянный доход" : pl.title,
    body: html`<label class="field"><span class="field-label">Что</span><input class="input" name="title" maxlength="60" value="${pl.title}" placeholder="Зарплата" autocomplete="off"></label>
      <div class="form-2"><label class="field"><span class="field-label">Сумма</span><input class="input" name="amount" inputmode="decimal" value="${pl.amount != null ? toInput(pl.amount) : ""}"></label>
        <label class="field"><span class="field-label">Валюта</span>${curSelect(pl.currency)}</label></div>
      <div class="form-2"><label class="field"><span class="field-label">Каждый месяц с числа</span><input class="input" name="from" inputmode="numeric" value="${pl.day_from || ""}"></label>
        <label class="field"><span class="field-label">по число</span><input class="input" name="to" inputmode="numeric" value="${pl.day_to || ""}"></label></div>
      <div class="field"><span class="field-label">Куда приходит</span><div class="chips wrap">${chip("не знаю", { on: !st.acc, act: "acc", val: "" })}${accounts().map(a => chip(accShort(a), { on: st.acc === a.id, act: "acc", val: a.id }))}</div></div>
      <label class="field"><span class="field-label">Заметка</span><input class="input" name="note" value="${pl.note || ""}" autocomplete="off"></label>
      <button class="btn btn-primary btn-lg btn-block" data-ok>${isNew ? "Добавить" : "Сохранить"}</button>
      ${!isNew ? html`<button class="btn btn-danger-soft btn-block" data-del>${ico("trash", { size: 18 })} Больше не получаю</button>` : ""}`,
  });
  const g = n => s.body.querySelector(`[name=${n}]`);
  on(s.body, "click", "[data-act=acc]", b => { st.acc = b.dataset.val ? Number(b.dataset.val) : null; s.body.querySelectorAll("[data-act=acc]").forEach(x => x.classList.toggle("on", x === b)); });
  on(s.body, "click", "[data-ok]", async () => {
    const body = { title: g("title").value.trim(), amount: parseAmount(g("amount").value), currency: g("currency").value,
      day_from: Number(g("from").value) || null, day_to: Number(g("to").value) || null, account_id: st.acc, note: g("note").value.trim() || null };
    if (!body.title || !body.amount || !body.day_from) { toast("Нужны название, сумма и число", { kind: "err" }); return; }
    if (body.day_from < 1 || body.day_from > 31 || (body.day_to && (body.day_to < body.day_from || body.day_to > 31))) { toast("Числа — от 1 до 31, «по» не раньше «с»", { kind: "err" }); return; }
    if (isNew) await entityCreate("income_plan", "income-plans", { source: "other", ...body }, { source: "other", ...body, category_id: null }, { label: `постоянный доход: ${body.title}`, clientId: false });
    else await entityPatch("income_plan", pl.id, body, { path: `income-plans/${pl.id}`, body, label: `постоянный доход: ${body.title}` });
    tg.haptic("success"); toast(isNew ? "Добавил — ожидание появится в месяцах" : "Сохранил"); s.close(); onDone?.();
  });
  on(s.body, "click", "[data-del]", () => remove("income_plan", `income-plans/${pl.id}`, pl.title, onDone, s));
  return s;
}

// ------------------------------------------------------------------ планируемая покупка
export function purchaseSheet(p, { onDone, month = thisMonth() } = {}) {
  if (p && p.id < 0) { toast("Ещё сохраняется — открою через секунду", { timeout: 1800 }); setTimeout(() => onDone?.(), 900); return null; }
  const isNew = !p;
  p = p || { title: "", amount: null, target_month: month, include_in_forecast: true, status: "planned", category_id: catByCode("shop.other")?.id, person_id: null };
  const st = { cat: p.category_id };
  const s = openSheet({
    title: isNew ? "Планирую купить" : p.title,
    body: html`<label class="field"><span class="field-label">Что</span><input class="input" name="title" maxlength="60" value="${p.title}" placeholder="Ноутбук" autocomplete="off"></label>
      <label class="field"><span class="field-label">Примерно сколько, сом</span><input class="input input-lg" name="amount" inputmode="decimal" value="${p.amount != null ? toInput(p.amount) : ""}" placeholder="пусто — пока не знаю"></label>
      <label class="field"><span class="field-label">Месяц</span><input class="input" type="month" name="month" value="${p.target_month || ""}"></label>
      <button class="pick" data-cat>${catIco(S.cat.get(st.cat)?.code, S.catGroup.get(st.cat)?.code, { size: 36 })}<span class="pick-main"><small>Категория</small><span data-catname>${S.cat.get(st.cat)?.name || "выбрать"}</span></span>${ico("chevR", { size: 18 })}</button>
      ${toggle("inc", p.include_in_forecast, { label: "Учитывать в «На руках»" })}
      <button class="btn btn-primary btn-lg btn-block" data-ok>${isNew ? "Добавить" : "Сохранить"}</button>
      ${!isNew && p.status === "planned" ? html`<div class="btn-row"><button class="btn" data-st="bought">${ico("check", { size: 18 })} Купил</button><button class="btn" data-st="dropped">Передумал</button></div>` : ""}
      ${!isNew ? html`<button class="btn btn-danger-soft btn-block" data-del>${ico("trash", { size: 18 })} Удалить</button>` : ""}`,
  });
  const g = n => s.body.querySelector(`[name=${n}]`);
  on(s.body, "click", "[data-cat]", async () => { const id = await pickCategory({ selected: st.cat }); if (id) { st.cat = id; s.body.querySelector("[data-catname]").textContent = S.cat.get(id).name; } });
  on(s.body, "click", "[data-ok]", async () => {
    const body = { title: g("title").value.trim(), amount: parseAmount(g("amount").value), target_month: g("month").value || null, category_id: st.cat, include_in_forecast: g("inc").checked };
    if (!body.title) { toast("Впиши, что покупаешь", { kind: "err" }); return; }
    if (isNew) await entityCreate("purchase", "purchases", body, { ...body, currency: "KGS", amount_kgs: body.amount, person_id: null, status: "planned", operation_id: null, note: null, version: 1 }, { label: `покупка: ${body.title}` });
    else if (same(body, p)) { s.close(); toast("Без изменений", { timeout: 1500 }); return; }
    else await entityPatch("purchase", p.id, { ...body, amount_kgs: body.amount }, { path: `purchases/${p.id}`, body: { version: p.version, ...body } });
    tg.haptic("success"); toast(isNew ? "Добавил" : "Сохранил"); s.close(); onDone?.();
  });
  on(s.body, "click", "[data-st]", async b => {
    await entityPatch("purchase", p.id, { status: b.dataset.st }, { path: `purchases/${p.id}`, body: { version: p.version, status: b.dataset.st } });
    toast(b.dataset.st === "bought" ? "Отметил: куплено. Саму трату запиши во «Вводе»." : "Убрал из плана", { timeout: 3500 }); s.close(); onDone?.();
  });
  on(s.body, "click", "[data-del]", () => remove("purchase", `purchases/${p.id}`, p.title, onDone, s));
  return s;
}
