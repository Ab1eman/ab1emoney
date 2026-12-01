// Люди (contract.md §1.1): итог «мне должны», список должников (фото/инициалы, сколько, с какого числа,
// обещание, надёжность), вкладки «Я должен» и «Все». Отдельный экран «Мои долги».
import { html, raw, render, ico, amt, avatar, row, badge, seg, on, $, empty, skeletonRows, toast, openSheet, chip, toggle } from "../ui.js";
import { money, fmtNum, fmtDate, fmtWindow, days, shortName, parseAmount, toInput, todayStr } from "../format.js";
import { freeAccount } from "../store.js";
import { S, applyDebts, allPeople, onChange, debtEvent, accounts, accShort } from "../store.js";
import { apiGet } from "../api.js";
import { topbar, newPersonSheet, pickPerson, pickAccount, keypadHtml, pressKey, displayAmount, accIcon } from "./common.js";
import { tg } from "../tg.js";

export const REL = {
  reliable: { t: "надёжный", s: "надёжный", k: "pos" }, usually: { t: "обычно возвращает", s: "обычно", k: "accent" }, slow: { t: "с задержками", s: "медленно", k: "warn" },
  risky: { t: "рискованно", s: "риск", k: "neg" }, no_data: { t: "мало данных", s: "мало данных", k: "" },
};
/** Коротко для списка: «вернёт 4–6 дек», «вернёт скоро», «со своей зп». */
export function promiseShort(p) {
  if (p.due_from && p.trigger !== "soon" && p.trigger !== "own_salary") return `вернёт ${fmtWindow(p.due_from, p.due_to)}`;
  return ({ soon: "вернёт скоро", own_salary: "со своей зп", with_income: "с моей зп" })[p.trigger] || p.text || "обещал";
}
const RELATION = { friend: "Друзья", family: "Семья", partner: "Близкие", colleague: "Коллеги", other: "Другие" };

export function promiseText(p) {
  if (!p) return "";
  const w = p.due_from ? fmtWindow(p.due_from, p.due_to) : "";
  const t = p.text || ({ soon: "скоро", own_salary: "со своей зп", with_income: "вместе с моим доходом", date: "" })[p.trigger] || "";
  return [t, w && !t.includes(w) ? w : ""].filter(Boolean).join(" · ");
}

export async function mount(el, params, ctx) {
  const st = { tab: params.tab || "owed", q: (params.q || "").toLowerCase() };
  let debts = null, people = null, err = null;
  async function load() {
    try {
      const [d, p] = await Promise.all([apiGet("debts"), apiGet("people")]);
      debts = applyDebts(d); people = p.items;
    } catch (e) { err = e; }
    draw();
  }
  function view() {
    const head = topbar({ title: "Люди", actions: html`<button class="icon-btn" data-act="add" aria-label="Добавить человека">${ico("userPlus")}</button>` });
    if (err) return html`${head}<div class="screen">${empty({ emoji: "📡", title: "Не загрузилось", text: err.message })}</div>`;
    if (!debts) return html`${head}<div class="screen">${skeletonRows(7)}</div>`;
    const owed = debts.people.filter(p => p.owed_to_me > 0);
    const iowe = debts.people.filter(p => p.i_owe > 0);
    const expected = owed.filter(p => p.promise).reduce((s, p) => s + Math.min(p.promise.expected_amount || p.owed_to_me, p.owed_to_me), 0);
    return html`${head}<div class="screen">
      <div class="card people-hero">
        <div><div class="k">Мне должны</div><div class="amt lg">${fmtNum(debts.owed_to_me_total, { decimals: 0 })}<small>&nbsp;сом</small></div>
          <div class="row-sub">${owed.length} чел.${expected ? ` · обещали вернуть ${money(expected, { round: true })}` : ""}</div></div>
        <div style="text-align:right"><div class="k">Я должен</div><div class="amt md ${debts.i_owe_total ? "neg" : "zero"}">${fmtNum(debts.i_owe_total, { decimals: 0 })}</div></div>
      </div>
      ${seg("tab", [{ value: "owed", label: "Мне должны", badge: owed.length || "" }, { value: "iowe", label: "Я должен", badge: iowe.length || "" }, { value: "all", label: "Все" }], st.tab)}
      ${st.tab === "owed" ? (owed.length ? html`<div class="card list">${owed.map(p => debtRow(p))}</div>
          <div class="btn-row"><button class="btn btn-soft btn-lg" data-act="quick" data-type="loan_out">${ico("arrowUp", { size: 18 })} Дал в долг</button><button class="btn btn-soft btn-lg" data-act="quick" data-type="loan_back">${ico("arrowDown", { size: 18 })} Вернули</button></div>`
        : empty({ emoji: "🤝", title: "Никто не должен", text: "Когда дашь в долг — человек появится здесь с досье и напоминаниями." }))
      : st.tab === "iowe" ? myDebtsBlock(iowe)
      : allBlock()}
    </div>`;
  }
  function debtRow(p) {
    const overdue = p.promise?.overdue || (!p.promise && p.open_days > (S.meta.settings.overdue_days || 60));
    const rel = REL[p.reliability] || REL.no_data;
    const sub = [p.last_lent ? `с ${fmtDate(p.last_lent)}` : null, p.open_days ? `${p.open_days} дн.` : null].filter(Boolean).join(" · ");
    return row({
      lead: avatar(p.display_name, p.photo_url, { ring: overdue ? "ring-neg" : p.promise ? "" : "" }),
      title: p.display_name,
      sub: p.promise ? html`<span class="pos">${ico("clock", { size: 13 })} ${promiseShort(p.promise)}</span>` : overdue ? html`<span class="neg">просрочка · ${sub}</span>` : sub,
      side: amt(p.owed_to_me, { sign: false, color: false }), sideSub: html`${p._pending ? badge("не отпр.", "pending") : badge(rel.s || rel.t, rel.k)}`,
      act: "person", attrs: `data-id="${p.person_id}"`,
    });
  }
  function allBlock() {
    const list = allPeople().filter(p => !st.q || p.display_name.toLowerCase().includes(st.q));
    const groups = {};
    list.forEach(p => (groups[p.relation] ||= []).push(p));
    return html`<div class="search">${ico("search", { size: 18 })}<input class="input" data-q placeholder="Найти человека" value="${st.q}" autocomplete="off"></div>
      ${Object.keys(RELATION).filter(k => groups[k]).map(k => html`<div class="sec-title"><span>${RELATION[k]} · ${groups[k].length}</span></div>
        <div class="card list">${groups[k].sort((a, b) => a.display_name.localeCompare(b.display_name, "ru")).map(p => row({
          lead: avatar(p.display_name, p.photo_url, { size: 40 }), title: p.display_name,
          sub: p.owed_to_me > 0 ? `должен ${money(p.owed_to_me)}` : p.i_owe > 0 ? `я должен ${money(p.i_owe)}` : "в расчёте",
          act: "person", attrs: `data-id="${p.id}"`, chevron: true,
        }))}</div>`)}
      ${!list.length ? empty({ emoji: "🔍", title: "Никого", text: "Добавь человека кнопкой сверху." }) : ""}`;
  }
  function draw() {
    const f = document.activeElement?.matches?.("[data-q]");
    render(el, view());
    if (f) { const i = $("[data-q]", el); i.focus(); i.setSelectionRange(i.value.length, i.value.length); }
  }
  on(el, "click", "[data-seg] .seg-btn", b => { st.tab = b.dataset.val; ctx.setParams?.({ tab: st.tab === "owed" ? null : st.tab }); tg.haptic("select"); draw(); });
  on(el, "input", "[data-q]", i => { st.q = i.value.trim().toLowerCase(); ctx.setParams?.({ q: i.value.trim() }); draw(); });
  on(el, "click", "[data-act]", async b => {
    const a = b.dataset.act;
    if (a === "person") ctx.go(`#/person/${b.dataset.id}`);
    if (a === "add") { const p = await newPersonSheet(); if (p) ctx.go(`#/person/${p.id}`); }
    if (a === "quick") ctx.go(`#/quick?type=${b.dataset.type}`);
    if (a === "borrow" || a === "repay-mine") myDebtSheet(a === "borrow" ? "borrowed" : "repaid_by_me");
  });
  const off = onChange(load);
  load();
  return off;
}

function myDebtsBlock(iowe) {
  return html`${iowe.length ? html`<div class="card list">${iowe.map(p => row({ lead: avatar(p.display_name, p.photo_url), title: p.display_name, sub: p.last_lent ? `с ${fmtDate(p.last_lent)}` : "", side: amt(-p.i_owe, { color: false }), act: "person", attrs: `data-id="${p.person_id}"` }))}</div>`
    : html`<div class="card">${empty({ emoji: "🎉", title: "Ты никому не должен", text: "Кредитка не в счёт — она гасится целиком и видна в «На руках»." })}</div>`}
    <div class="btn-row"><button class="btn btn-soft btn-lg" data-act="borrow">${ico("arrowDown", { size: 18 })} Взял в долг</button><button class="btn btn-soft btn-lg" data-act="repay-mine">${ico("arrowUp", { size: 18 })} Вернул</button></div>`;
}

/** Мои долги — отдельный экран (из «Ещё»). */
export async function mountMyDebts(el, params, ctx) {
  let debts = null;
  async function load() { try { debts = applyDebts(await apiGet("debts")); } catch {} draw(); }
  function draw() {
    render(el, html`${topbar({ title: "Мои долги", back: true })}<div class="screen">
      ${!debts ? skeletonRows(2) : html`<div class="card people-hero"><div><div class="k">Я должен</div><div class="amt lg ${debts.i_owe_total ? "neg" : ""}">${fmtNum(debts.i_owe_total, { decimals: 0 })}<small>&nbsp;сом</small></div>
        <div class="row-sub">${debts.i_owe_total ? "" : "Других долгов нет — так и записано с твоих слов (01.12.2026)"}</div></div></div>
        ${myDebtsBlock(debts.people.filter(p => p.i_owe > 0))}
        <div class="note info">${ico("info", { size: 18 })}<span>Других долгов нет. Свои прошлые долги людям видны в их досье.</span></div>`}
    </div>`);
  }
  on(el, "click", "[data-act]", b => {
    const a = b.dataset.act;
    if (a === "person") ctx.go(`#/person/${b.dataset.id}`);
    if (a === "borrow" || a === "repay-mine") myDebtSheet(a === "borrow" ? "borrowed" : "repaid_by_me");
  });
  const off = onChange(load);
  load();
  return off;
}

/** Лист «Дал / Вернул / Взял / Вернул сам» с клавиатурой — общий для досье и «моих долгов». */
export async function debtSheet({ kind, person, prefill = null }) {
  const p = person || (await pickPerson({ title: kind === "borrowed" ? "У кого взял" : "Кому вернул" }).then(id => id && allPeople().find(x => x.id === id)));
  if (!p) return;
  const T = { lent: "Дал в долг", repaid: "Вернул(а) мне", borrowed: "Взял в долг", repaid_by_me: "Вернул сам", forgiven: "Простить долг" }[kind];
  const mb = freeAccount(); // возвраты — по умолчанию на счёт без комиссии (банк/карта)
  const st = { text: prefill ? toInput(prefill) : "", acc: kind === "lent" ? S.meta.settings.default_account_id : mb?.id, cash: kind === "forgiven", comment: "", date: todayStr() };
  const fee = () => {
    const a = S.acc.get(st.acc);
    const v = parseAmount(st.text) || 0;
    return kind === "lent" && !st.cash && a?.transfer_fee_bp ? Math.round(v * a.transfer_fee_bp / 10000) : 0;
  };
  const s = openSheet({ title: `${T} · ${shortName(p.display_name)}`, cls: "debt-sheet" });
  const tpl = () => html`
      <div class="amount-box ${st.text ? "has" : ""}"><div class="amount-line"><span class="amount-val">${displayAmount(st.text)}</span><span class="amount-cur">сом</span></div>
        <div class="amount-hint">${fee() ? html`<span class="fee-note">+3% = ${money(fee())}${S.meta.settings.loan_fee_to_debt ? " в долг" : ""}</span>` : kind === "repaid" && p.owed_to_me ? html`<button class="link-btn" data-full>весь долг — ${money(p.owed_to_me)}</button>` : kind === "forgiven" ? html`<span class="muted">не деньги: долг уменьшится, на счёт ничего не придёт</span>` : ""}</div></div>
      ${kind !== "forgiven" ? html`<div class="chips">${accounts().filter(a => a.currency === "KGS").map(a => chip(accShort(a), { on: !st.cash && st.acc === a.id, act: "acc", val: a.id }))}${chip("мимо счетов", { on: st.cash, act: "cash" })}</div>` : ""}
      <input class="input" data-comment placeholder="${kind === "forgiven" ? "За что простил (подарок на ДР…)" : "Комментарий"}" value="${st.comment}">
      ${st.date !== todayStr() ? html`<div class="badge accent">${ico("calendar", { size: 13 })} ${fmtDate(st.date)}</div>` : ""}
      ${keypadHtml({ saveLabel: "Записать", fn: "calendar" })}`;
  const paint = () => { st.comment = s.body.querySelector("[data-comment]")?.value ?? st.comment; render(s.body, tpl()); };
  s.body.addEventListener("click", async e => {
    const k = e.target.closest("[data-key]")?.dataset.key;
    if (k === "save") return save();
    if (k === "more") {
      const inp = document.createElement("input"); inp.type = "date"; inp.value = st.date; inp.className = "sr"; s.body.appendChild(inp);
      inp.addEventListener("change", () => { st.date = inp.value || todayStr(); paint(); });
      try { inp.showPicker(); } catch { inp.click(); }
      return;
    }
    if (k) { tg.haptic("select"); st.text = pressKey(st.text, k); paint(); return; }
    const c = e.target.closest("[data-act]");
    if (c?.dataset.act === "acc") { st.acc = Number(c.dataset.val); st.cash = false; paint(); }
    if (c?.dataset.act === "cash") { st.cash = !st.cash; paint(); }
    if (e.target.closest("[data-full]")) { st.text = toInput(p.owed_to_me); paint(); }
  });
  paint();
  tg.main("Записать", () => save());
  const prevClose = s.close;
  s.close = r => { tg.main(null); prevClose(r); };
  async function save() {
    const v = parseAmount(st.text);
    if (!v) { tg.haptic("error"); toast("Набери сумму", { kind: "err" }); return; }
    st.comment = s.body.querySelector("[data-comment]")?.value || "";
    const f = fee();
    const ftd = S.meta.settings.loan_fee_to_debt;
    const body = { person_id: p.id ?? p.person_id, kind, amount: v + (f && ftd ? f : 0), includes_fee: !!(f && ftd), date: st.date };
    if (st.comment) body.comment = st.comment;
    if (!st.cash && kind !== "forgiven") body.operation = { account_id: st.acc };
    await debtEvent(body, { label: `${T}: ${p.display_name}` });
    tg.haptic("success");
    toast(`${T}: ${money(body.amount)}`);
    s.close();
  }
}
function myDebtSheet(kind) { debtSheet({ kind }); }
