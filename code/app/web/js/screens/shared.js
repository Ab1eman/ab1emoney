// Общие траты с соседом — раздел «Квартира» (контракт §4.27). Одна сумма «кто кому должен», таблица месяца, чеки с позициями,
// «Рассчитались», ссылка соседу только на этот раздел. Моя доля — обычный расход, доля соседа — долг; депозит отдельно.
import { html, raw, render, ico, row, seg, chip, on, toast, openSheet, confirmSheet, empty, avatar, catIco, toggle } from "../ui.js";
import { money, fmtNum, fmtDate, fmtTime, fmtMonth, parseAmount, toInput, todayStr, nowTs, uuid, shortName, thisMonth } from "../format.js";
import { S, last, setLast, catByCode, liveCat, allPeople } from "../store.js";
import { apiGet, apiDirect, isMock, invalidate } from "../api.js";
import { topbar, pickCategory, pickAccount, pickPerson } from "./common.js";
import { readOnly } from "../accounts.js";
import { tg } from "../tg.js";

export const KINDS = {
  groceries: { label: "Продукты", icon: "cart", cat: "food.groceries" },
  household: { label: "Хозтовары", icon: "bag", cat: "food.groceries" },
  rent: { label: "Аренда", icon: "home" },
  internet: { label: "Интернет", icon: "monitor" },
  utilities: { label: "Коммуналка", icon: "zap" },
  other: { label: "Другое", icon: "grid" },
  deposit: { label: "Депозит", icon: "lock" },
};
const why = e => e?.details?.fields ? Object.values(e.details.fields)[0] : e?.status === 0 ? "Нет связи — ничего не отправлено" : e?.message || "Не получилось";

async function send(method, path, body) {
  if (isMock()) { toast("На моках общие траты не сохраняются — нужно ядро", { kind: "err" }); throw new Error("mock"); }
  const r = await apiDirect(method, path, body);
  invalidate("shared", "operations", "debts", "people", "reports", "forecast", "accounts");
  tg.haptic?.("success");
  return r;
}

// ------------------------------------------------------------------ лист траты
/**
 * Новая трата, «В общие» из ленты (o.op) или правка (o.exp).
 * Сумма — весь чек; «только моё» внутри него соседу не показывается и в общее не входит.
 */
export function expenseSheet({ space, op = null, exp = null, onDone }) {
  const name = shortName(space.person_name);
  const half = exp ? exp.their_share === Math.floor(exp.total / 2) : true;
  const st = {
    kind: exp?.kind || "groceries", title: exp?.title || op?.merchant || "", paid: exp?.paid_by || "me",
    total: exp ? toInput(exp.total + exp.personal) : op ? toInput(Math.abs(op.amount)) : "",
    personal: exp?.personal ? toInput(exp.personal) : "", half, theirs: exp && !half ? toInput(exp.their_share) : "",
    items: (exp?.items || []).map(i => ({ ...i })), itemsTouched: false,
    acc: last("shared_acc") || last("acc_expense") || S.meta?.settings?.default_account_id || null,
    cat: null, catTouched: false, date: todayStr(), note: exp?.note || "",
  };
  const canMoney = !exp || exp.my_operation_id;                    // связали только долю соседа — суммы правятся в ленте
  // категория моей доли: как в прошлый раз → «Продукты» для еды и хозтоваров → категория с названием раздела («Квартира»)
  const defCat = () => {
    const used = last(`shared_cat_${st.kind}`);
    if (used && liveCat(used)) return used;
    const code = KINDS[st.kind].cat;
    const c = code ? catByCode(code) : [...S.cat.values()].find(x => x.name.toLowerCase() === space.title.toLowerCase());
    return c && liveCat(c.id) ? c.id : null;
  };
  if (!exp && !op) st.cat = defCat();
  const calc = () => {
    const total = parseAmount(st.total) || 0, personal = st.paid === "me" ? parseAmount(st.personal) || 0 : 0;
    const common = total - personal;
    const theirs = st.half ? Math.floor(common / 2) : parseAmount(st.theirs) || 0;
    return { total, personal, common, theirs, mine: common - theirs, bad: total <= 0 || common <= 0 || theirs > common };
  };
  const s = openSheet({ title: exp ? "Общая трата" : op ? "В общие" : "Новая общая трата", full: true, cls: "shared-sheet" });
  const noteHtml = () => {
    const c = calc();
    if (c.bad) return c.total <= 0 ? "Впиши сумму чека." : "Доли больше общей части чека.";
    return st.paid === "me"
      ? html`Общее ${money(c.common)}: моя часть <b>${money(c.mine)}</b>, ${name} — <b>${money(c.theirs)}</b>.${c.personal ? ` Только моё ${money(c.personal)}.` : ""}`
      : html`Мой расход <b>${money(c.mine)}</b>, столько же добавится к моему долгу. ${name} — ${money(c.theirs)}.`;
  };
  function body() {
    const acc = S.acc.get(st.acc), c = S.cat.get(st.cat), g = S.catGroup.get(st.cat), ro = readOnly();
    return html`
      <div class="field"><span class="field-label">Что это</span><div class="chips wrap">${Object.entries(KINDS).map(([k, v]) => chip(v.label, { on: st.kind === k, act: "kind", val: k }))}</div></div>
      ${canMoney ? html`<div class="form-2"><label class="field"><span class="field-label">Весь чек, сом</span><input class="input input-lg" name="total" inputmode="decimal" value="${st.total}" ${op ? raw("readonly") : ""}></label>
        <label class="field"><span class="field-label">Где / что</span><input class="input input-lg" name="title" maxlength="80" value="${st.title}" autocomplete="off"></label></div>` : ""}
      ${!exp && !op ? html`<div class="field"><span class="field-label">Кто платил</span>${seg("paid", [{ value: "me", label: "Я" }, { value: "them", label: name }], st.paid)}</div>` : exp ? html`<p class="field-hint">Платил: ${exp.paid_by === "me" ? "я" : name} · ${fmtDate(exp.ts.slice(0, 10))}, ${fmtTime(exp.ts)}</p>` : ""}
      ${canMoney && st.items.length ? html`<div class="field"><span class="field-label">Позиции чека — нажми, чтобы сменить «общее» и «моё»</span>
        <div class="card list flush shared-items">${st.items.map((i, n) => html`<button type="button" class="shared-item ${i.shared ? "" : "mine"}" data-item="${n}"><span>${i.name}</span><b>${fmtNum(i.amount)}</b><small>${i.shared ? "общее" : "моё"}</small></button>`)}</div></div>` : ""}
      ${canMoney ? html`${st.paid === "me" ? html`<label class="field"><span class="field-label">Из них только моё (необязательно)</span><input class="input" name="personal" inputmode="decimal" value="${st.personal}" placeholder="0"></label>` : ""}
      <div class="field"><span class="field-label">Как делить общее</span>${seg("half", [{ value: "1", label: "Пополам" }, { value: "0", label: "Иначе" }], st.half ? "1" : "0")}</div>
      ${st.half ? "" : html`<label class="field"><span class="field-label">Доля: ${name}</span><input class="input" name="theirs" inputmode="decimal" value="${st.theirs}" placeholder="0"></label>`}` : html`<p class="field-hint">Суммы этой траты правятся в ленте.</p>`}
      ${!exp && !op ? html`<label class="field"><span class="field-label">Дата</span><input class="input" type="date" name="date" value="${st.date}" max="${todayStr()}"></label>
        ${st.paid === "me" ? html`<button type="button" class="pick" data-acc><span class="acc-ico">${ico("card", { size: 20 })}</span><span class="pick-main"><small>Чем платил</small>${acc?.name || "выбрать"}</span>${ico("chevR", { size: 18 })}</button>` : ""}
        <button type="button" class="pick" data-cat>${c ? catIco(c.code, g?.code, { size: 36 }) : html`<span class="acc-ico">${ico("grid", { size: 20 })}</span>`}<span class="pick-main"><small>Категория моей доли</small>${c?.name || "выбрать"}</span>${ico("chevR", { size: 18 })}</button>` : ""}
      <label class="field"><span class="field-label">Заметка для себя</span><input class="input" name="note" maxlength="300" value="${st.note}" autocomplete="off"></label>
      ${canMoney ? html`<div class="note ${calc().bad ? "warn" : "info"}" data-calc>${ico("info", { size: 18 })}<span>${noteHtml()}</span></div>` : ""}
      ${ro ? "" : html`<button class="btn btn-primary btn-lg btn-block" data-ok>${exp ? "Сохранить" : op ? "Сделать общей" : "Добавить"}</button>`}
      ${exp && !ro ? html`${exp.paid_by === "me" && exp.my_operation_id && exp.kind !== "deposit" ? html`<button class="btn btn-block" data-keep>${ico("undo", { size: 18 })} Убрать из общих — вся моя</button>` : ""}
        <button class="btn btn-danger-soft btn-block" data-del>${ico("trash", { size: 18 })} Удалить трату</button>` : ""}`;
  }
  const sync = () => { for (const k of ["total", "title", "personal", "theirs", "date", "note"]) { const i = s.body.querySelector(`[name=${k}]`); if (i) st[k] = i.value; } };
  const draw = () => s.render(body());
  draw();
  s.body.addEventListener("input", () => {
    sync();
    const n = s.body.querySelector("[data-calc]");
    if (n) { n.className = `note ${calc().bad ? "warn" : "info"}`; render(n.querySelector("span"), html`${noteHtml()}`); }
  });
  on(s.body, "click", "[data-act=kind]", b => { sync(); st.kind = b.dataset.val; if (!st.catTouched) st.cat = defCat(); draw(); });
  on(s.body, "click", "[data-seg=paid] .seg-btn", b => { sync(); st.paid = b.dataset.val; draw(); });
  on(s.body, "click", "[data-seg=half] .seg-btn", b => { sync(); const c = calc(); st.half = b.dataset.val === "1"; if (!st.half && !st.theirs) st.theirs = toInput(c.theirs); draw(); });
  on(s.body, "click", "[data-item]", b => {
    if (readOnly()) return;
    sync();
    const i = st.items[Number(b.dataset.item)];
    i.shared = !i.shared; st.itemsTouched = true;
    const p = Math.max((parseAmount(st.personal) || 0) + (i.shared ? -i.amount : i.amount), 0);
    st.personal = p ? toInput(p) : "";
    draw();
  });
  on(s.body, "click", "[data-acc]", async () => { sync(); const id = await pickAccount({ selected: st.acc, title: "Чем платил" }); if (id) st.acc = id; draw(); });
  on(s.body, "click", "[data-cat]", async () => { sync(); const id = await pickCategory({ kind: "expense", selected: st.cat, title: "Категория моей доли" }); if (id) { st.cat = id; st.catTouched = true; } draw(); });
  on(s.body, "click", "[data-ok]", async b => {
    sync();
    const c = calc();
    if (canMoney && c.bad) { toast(c.total <= 0 ? "Впиши сумму" : "Проверь доли", { kind: "err" }); return; }
    const own = { kind: st.kind, note: st.note.trim() || null, ...(canMoney ? { title: st.title.trim() || null } : {}) };
    const parts = { personal: c.personal, ...(st.half ? {} : { their_share: c.theirs }) };
    let req;
    if (exp) {
      const changed = canMoney && (c.total !== exp.total + exp.personal || c.personal !== exp.personal || c.theirs !== exp.their_share);
      req = ["PATCH", `shared/expenses/${exp.id}`, { version: exp.version, ...own, ...(changed ? { total: c.total, ...parts } : {}), ...(st.itemsTouched ? { items: st.items } : {}) }];
    } else if (op) {
      req = ["POST", `shared/${space.id}/expenses`, { client_id: uuid(), ...own, ...parts, operation_id: op.id }];
    } else {
      if (st.paid === "me" && !st.acc) { toast("Чем платил?", { kind: "err" }); return; }
      if (!st.cat && c.mine + c.personal > 0) { toast("Выбери категорию моей доли", { kind: "err" }); return; }
      const now = nowTs();
      req = ["POST", `shared/${space.id}/expenses`, { client_id: uuid(), ...own, ...parts, total: c.total, paid_by: st.paid, category_id: st.cat,
        ...(st.paid === "me" ? { account_id: st.acc } : {}), ts: st.date === todayStr() ? now : `${st.date}T12:00:00+06:00` }];
    }
    b.disabled = true;
    try {
      await send(...req);
      if (!exp && !op) { if (st.paid === "me") setLast("shared_acc", st.acc); setLast(`shared_cat_${st.kind}`, st.cat); }
      toast(exp ? "Сохранил" : "Записал в общие", { timeout: 1800 });
      s.close(); onDone?.();
    } catch (e) { b.disabled = false; toast(why(e), { kind: "err", timeout: 4500 }); }
  });
  const drop = async (keep, q) => {
    if (!(await confirmSheet(q))) return;
    try { await send("DELETE", `shared/expenses/${exp.id}${keep ? "?keep_mine=true" : ""}`); toast(keep ? "Теперь это только моя трата" : "Удалил"); s.close(); onDone?.(); }
    catch (e) { toast(why(e), { kind: "err", timeout: 4500 }); }
  };
  on(s.body, "click", "[data-keep]", () => drop(true, { title: "Убрать из общих?", text: `Вся сумма станет моим расходом, доля ${money(exp.their_share)} уйдёт из долга.`, ok: "Убрать" }));
  on(s.body, "click", "[data-del]", () => drop(false, { title: "Удалить трату?", text: "Уйдут обе записи: моя доля и доля соседа. Вернуть можно из корзины ленты.", ok: "Удалить", danger: true }));
  return s;
}

// ------------------------------------------------------------------ «Рассчитались»
function settleSheet({ space, onDone }) {
  const name = shortName(space.person_name);
  const st = { me: space.balance < 0, amount: toInput(Math.abs(space.balance)), acc: last("shared_acc") || last("acc_expense") || S.meta?.settings?.default_account_id || null, fee: false };
  const s = openSheet({ title: "Рассчитались" });
  const body = () => {
    const acc = S.acc.get(st.acc);
    return html`<div class="field"><span class="field-label">Кто перевёл</span>${seg("me", [{ value: "1", label: "Я" }, { value: "0", label: name }], st.me ? "1" : "0")}</div>
      <label class="field"><span class="field-label">Сумма, сом</span><input class="input input-lg" name="amount" inputmode="decimal" value="${st.amount}"></label>
      <button type="button" class="pick" data-acc><span class="acc-ico">${ico("card", { size: 20 })}</span><span class="pick-main"><small>${st.me ? "С какого счёта" : "На какой счёт"}</small>${acc?.name || "выбрать"}</span>${ico("chevR", { size: 18 })}</button>
      ${st.me && acc?.kind === "credit_card" ? toggle("fee", st.fee, { label: "Кредитные средства", sub: "банк возьмёт комиссию за перевод" }) : ""}
      <p class="field-hint">Это не расход и не доход — просто закрывает долг между вами.</p>
      <button class="btn btn-primary btn-lg btn-block" data-ok>Записать</button>`;
  };
  const sync = () => { st.amount = s.body.querySelector("[name=amount]").value; st.fee = !!s.body.querySelector("[name=fee]")?.checked; };
  s.render(body());
  on(s.body, "click", "[data-seg=me] .seg-btn", b => { sync(); st.me = b.dataset.val === "1"; s.render(body()); });
  on(s.body, "click", "[data-acc]", async () => { sync(); const id = await pickAccount({ selected: st.acc }); if (id) st.acc = id; s.render(body()); });
  on(s.body, "click", "[data-ok]", async b => {
    sync();
    const amount = parseAmount(st.amount);
    if (!amount || amount <= 0) { toast("Впиши сумму", { kind: "err" }); return; }
    if (!st.acc) { toast("Выбери счёт", { kind: "err" }); return; }
    b.disabled = true;
    try {
      await send("POST", `shared/${space.id}/settle`, { client_id: uuid(), amount, from_me: st.me, account_id: st.acc, ...(st.me && S.acc.get(st.acc)?.kind === "credit_card" ? { credit_fee: st.fee } : {}) });
      toast("Записал расчёт"); s.close(); onDone?.();
    } catch (e) { b.disabled = false; toast(why(e), { kind: "err", timeout: 4500 }); }
  });
}

// ------------------------------------------------------------------ экран
export async function mount(el, params, ctx) {
  let spaces = null, d = null, err = null, month = params.month || null;
  const cur = () => (spaces || []).find(x => String(x.id) === String(params.id)) || (spaces || [])[0];
  async function load() {
    try {
      spaces = (await apiGet("shared", {}, { fresh: true })).items || [];
      const sp = cur();
      if (sp) { d = await apiGet(`shared/${sp.id}`, month ? { month } : {}, { fresh: true }); month = d.month; }
      err = null;
    } catch (e) { err = e; }
    draw();
  }
  const expRow = e => row({
    lead: html`<span class="more-ico">${ico(KINDS[e.kind].icon, { size: 20 })}</span>`, title: e.title || KINDS[e.kind].label,
    sub: `${fmtDate(e.ts.slice(0, 10))} · платил ${e.paid_by === "me" ? "я" : shortName(d.space.person_name)}${e.items.length ? ` · позиций: ${e.items.filter(i => i.shared).length}` : ""}`,
    side: html`<b>${fmtNum(e.total)}</b>`, sideSub: `моя ${fmtNum(e.my_share)}`, act: "exp", attrs: `data-id="${e.id}"`,
  });
  function hero() {
    const b = d.space.balance, name = shortName(d.space.person_name);
    return html`<div class="card shared-hero">
      <div class="shared-who">${avatar(d.space.person_name, S.people.get(d.space.person_id)?.photo_url, { size: 36 })}<span>${b < 0 ? `Ты должен · ${name}` : b > 0 ? `${name} · должен тебе` : `${name} · вы в расчёте`}</span></div>
      <div class="shared-sum ${b < 0 ? "neg" : b > 0 ? "pos" : ""}">${money(Math.abs(b))}</div>
      ${readOnly() ? "" : html`<div class="btn-row"><button class="btn btn-primary" data-act="new">${ico("plus", { size: 18 })} Общая трата</button>${b ? html`<button class="btn btn-soft" data-act="settle">${ico("check", { size: 18 })} Рассчитались</button>` : ""}</div>`}</div>`;
  }
  function table() {
    if (!d.by_kind.length) return html`<div class="card">${empty({ emoji: "🏠", title: "В этом месяце пусто", text: "Добавь общую трату здесь или открой покупку в ленте и нажми «В общие»." })}</div>`;
    const line = (name, k, cls = "") => html`<tr class="${cls}"><td>${name}</td><td>${fmtNum(k.total)}</td><td>${k.i_paid ? fmtNum(k.i_paid) : "—"}</td><td>${k.they_paid ? fmtNum(k.they_paid) : "—"}</td></tr>`;
    const sum = f => d.by_kind.reduce((a, k) => a + k[f], 0);
    return html`<div class="card"><table class="shared-table"><thead><tr><th></th><th>всего</th><th>платил я</th><th>${shortName(d.space.person_name)}</th></tr></thead>
      <tbody>${d.by_kind.map(k => line(KINDS[k.kind].label, k))}${line("Итого", { total: d.total, i_paid: sum("i_paid"), they_paid: sum("they_paid") }, "sum")}</tbody></table>
      <p class="field-hint">Моя доля за месяц: ${money(d.my_total)}</p></div>`;
  }
  function view() {
    const actions = d && !readOnly() ? html`<button class="icon-btn" data-act="link" aria-label="Ссылка соседу">${ico("share")}</button>` : "";
    return html`${topbar({ title: d?.space.title || "Квартира", back: true, actions })}<div class="screen shared">
      ${err ? html`<div class="card">${empty({ emoji: "📡", title: "Не загрузилось", text: why(err), action: html`<button class="btn" data-act="reload">Повторить</button>` })}</div>`
        : spaces === null ? html`<div class="card"><p class="muted">Загружаю…</p></div>`
        : !d ? html`<div class="card">${empty({ emoji: "🏠", title: "Общих трат пока нет", text: "Выбери, с кем делишь жильё: аренда, интернет и продукты будут делиться, а долг считаться одной суммой.", action: readOnly() ? "" : html`<button class="btn btn-primary" data-act="create">Выбрать человека</button>` })}</div>`
        : html`${hero()}
          <div class="chips">${d.months.map(m => chip(fmtMonth(m, { short: m.slice(0, 4) === thisMonth().slice(0, 4) }), { on: m === d.month, act: "month", val: m }))}</div>
          ${table()}
          ${d.expenses.length ? html`<div class="sec-title"><span>Траты · ${d.expenses.length}</span></div><div class="card list">${d.expenses.map(expRow)}</div>` : ""}
          ${d.settlements.length ? html`<div class="sec-title"><span>Переводы между вами</span></div><div class="card list">${d.settlements.map(m => row({ lead: html`<span class="more-ico">${ico("swap", { size: 20 })}</span>`, title: m.from_me ? "От меня" : `От · ${shortName(d.space.person_name)}`, sub: fmtDate(m.date), side: html`<b>${fmtNum(m.amount)}</b>` }))}</div>` : ""}
          ${d.deposits.length ? html`<div class="sec-title"><span>Депозит</span></div><div class="card list">${d.deposits.map(e => row({ lead: html`<span class="more-ico">${ico(KINDS.deposit.icon, { size: 20 })}</span>`, title: e.title || "Депозит", sub: `${fmtDate(e.ts.slice(0, 10))} · в траты месяца не входит`, side: html`<b>${fmtNum(e.total)}</b>`, sideSub: `мой ${fmtNum(e.my_share)}`, act: "exp", attrs: `data-id="${e.id}"` }))}</div>` : ""}`}
    </div>`;
  }
  function draw() { if (el.isConnected) render(el, view()); }
  on(el, "click", "[data-act]", async b => {
    const a = b.dataset.act, space = d?.space;
    if (a === "reload") { err = null; spaces = null; draw(); load(); }
    if (a === "month") { month = b.dataset.val; ctx.setParams({ month }); load(); }
    if (a === "new") expenseSheet({ space, onDone: load });
    if (a === "settle") settleSheet({ space, onDone: load });
    if (a === "exp") { const e = [...d.expenses, ...d.deposits].find(x => x.id === Number(b.dataset.id)); if (e) expenseSheet({ space, exp: e, onDone: load }); }
    if (a === "link") {
      const p = allPeople().find(x => x.id === space.person_id) || { id: space.person_id, display_name: space.person_name };
      const n = shortName(space.person_name);
      (await import("./sharelink.js")).shareSheet(p, { base: `shared/${space.id}`, title: "Ссылка соседу",
        intro: `${n} увидит только раздел «${space.title}»: общие траты, позиции чеков, переводы между вами и кто кому должен. Без кнопок, без твоих личных покупок, заметок и счетов.`,
        noteLabel: "Пометка для себя", subject: space.title, text: `${n}, вот наши общие траты: ${space.title}.` });
    }
    if (a === "create") {
      const id = await pickPerson({ title: "С кем делишь жильё" });
      if (!id) return;
      try { await send("POST", "shared", { client_id: uuid(), person_id: id }); load(); } catch (e) { toast(why(e), { kind: "err", timeout: 4500 }); }
    }
  });
  draw();
  load();
}
