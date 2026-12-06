// Быстрый ввод (стартовый экран, contract.md §1.1): клавиатура суммы → категория (или человек) → «Сохранить».
// Шаблоны сверху — тап = сразу запись. «Текстом» — разбор как у бота (/quick/parse). Тост «Записал · Отменить» 5 с.
import { html, raw, render, ico, amt, catIco, avatar, chip, toggle, badge, openSheet, toast, on, $, row, empty, promptSheet } from "../ui.js";
import { money, fmtNum, fmtRate, parseAmount, toInput, todayStr, nowTs, addMonths, thisMonth, fmtTime, shortName } from "../format.js";
import { savingsAccount, freeAccount } from "../store.js";
import { readOnly, budgetName } from "../accounts.js";
import { S, hasFeature, accounts, accShort, createOp, useTemplate, undoCreate, feeFor, last, setLast, bumpCat, catByCode, allPeople, applyOps, onChange, incomeGroup, incomeGroups, liveCat, expenseGroups, entityCreate } from "../store.js";
import { apiGet, apiPost, isMock } from "../api.js";
import { localParse, extraPart, badDates, MAX_UNITS } from "../quickparse.js";
import { tg } from "../tg.js";
import { topbar, keypadHtml, pressKey, displayAmount, pickCategory, pickAccount, pickPerson, opRow, opSheet, accIcon, collapseTransfers, transferSheet } from "./common.js";
import { TYPE_VIEW, catEmoji, groupColor } from "../cats.js";

const TYPES = [
  { t: "expense", label: "Расход" }, { t: "income", label: "Доход" }, { t: "found", label: "Найдено" }, { t: "loan_out", label: "Дал в долг" },
  { t: "loan_back", label: "Вернули" }, { t: "transfer", label: "Перевод" }, { t: "for_other", label: "За другого" }, { t: "saving", label: "Отложил" },
];
const DEFAULT_CATS = ["food.coffee", "transport.bus", "food.cafe", "food.treats", "food.groceries", "transport.taxi", "family.parents", "fun.club", "health.pharmacy"];
let freqCats = null;

async function loadFreq() {
  if (freqCats) return freqCats;
  try {
    const m = thisMonth();
    const [a, b] = await Promise.all([apiGet("operations", { month: m }), apiGet("operations", { month: addMonths(m, -1) })]);
    const cnt = {};
    [...a.items, ...b.items].forEach(o => { if (o.type === "expense" && o.category_id && !o.is_fee && o.amount < 0) cnt[o.category_id] = (cnt[o.category_id] || 0) + 1; });
    const local = last("catfreq", {});
    Object.entries(local).forEach(([k, v]) => { cnt[k] = (cnt[k] || 0) + v * 3; });
    freqCats = Object.entries(cnt).sort((x, y) => y[1] - x[1]).map(([k]) => Number(k));
  } catch { freqCats = []; }
  DEFAULT_CATS.forEach(c => { const id = catByCode(c)?.id; if (id && !freqCats.includes(id)) freqCats.push(id); });
  return freqCats;
}

export async function mount(el, params, ctx) {
  const panel = !!ctx.panel;
  // бюджет «только просмотр» (чужой / просмотр админа): записи нет — объясняем и даём сменить бюджет
  if (readOnly()) {
    render(el, html`${panel ? "" : topbar({ title: "Ввод" })}<div class="screen">
      <div class="card">${empty({ emoji: "🔒", title: "Здесь только просмотр", text: `Это бюджет «${budgetName()}». Записывать траты можно в своём бюджете.`, action: html`<button class="btn btn-primary" data-budget-switch>Сменить бюджет</button>` })}</div></div>`);
    return () => {};
  }
  const st = {
    type: params.type || last("qtype", "expense"), text: "", cat: null, person: null, acc: null, to: null,
    comment: "", merchant: null, date: null, time: null, one_off: false, feeOff: false, feeToDebt: null, mode: "keys",
    cur: "KGS", rate: null, credit: null, // null — по умолчанию (см. creditOn)
  };
  if (!TYPES.some(x => x.t === st.type)) st.type = "expense";
  if (params.person) { st.person = Number(params.person); }
  if (params.amount) st.text = String(params.amount);
  const cats = await loadFreq();
  const defAcc = () => {
    const d = S.meta.settings.default_account_id;
    if (st.type === "income") return last("acc_income", freeAccount()?.id ?? d);
    if (st.type === "found") return last("acc_found", S.meta.accounts.find(a => a.code === "cash")?.id ?? d);
    if (st.type === "loan_back") return last("acc_loan_back", freeAccount()?.id ?? d);
    if (st.type === "saving") return last("acc_saving", d);
    return last("acc_" + st.type, last("acc", d));
  };
  st.acc = defAcc();
  if (st.type === "saving" && !st.to) st.to = savingsAccount()?.id;
  if (st.type === "transfer" && !st.to) st.to = (freeAccount()?.id !== st.acc ? freeAccount()?.id : null);

  const amount = () => parseAmount(st.text) || 0;
  const acc = () => S.acc.get(st.acc);
  // «Найдено» — плюс; «пропало» (корректировка вниз) — минус
  const signed = () => (st.type === "found" ? (st.lost ? -1 : 1) : ["income", "loan_back"].includes(st.type) ? 1 : -1) * amount();
  const needCat = () => st.type === "expense" || st.type === "income";
  const needPerson = () => ["loan_out", "loan_back", "for_other"].includes(st.type);
  // предел, как у разбора текста и ядра (T6-R2, решение мозга): больше 10 млн — не сумма (лишние цифры), в очередь не идёт
  const tooBig = () => amount() > MAX_UNITS * 100;
  const canSave = () => amount() > 0 && !tooBig() && (!needCat() || st.cat) && (!needPerson() || st.person) && (!["transfer", "saving"].includes(st.type) || (st.to && st.to !== st.acc));
  // валюта записи (п. 17 владельца): сом или $; $ по умолчанию со счёта в $, но счёт можно сменить — пересчитает ядро
  const rateE4 = () => st.rate || S.meta.rate.rate_e4;
  const toKgs = minor => (st.cur === "USD" ? Math.round(minor * rateE4() / 10000) : minor);
  const toAcc = minor => { const ac = acc()?.currency || "KGS"; if (ac === st.cur) return minor; return ac === "KGS" ? toKgs(minor) : Math.round(minor * 10000 / rateE4()); };
  // «Кредитные средства +3%» (п. 18): с кредитки людям и между своими; вводится сумма, которую получит получатель
  // галочка видна сразу (и при сумме 0), как только списание с кредитки: перевод, отложил, займ, за другого, расход
  const creditVisible = () => !!acc()?.transfer_fee_bp && ["transfer", "saving", "loan_out", "for_other", "expense"].includes(st.type);
  // по умолчанию: деньги людям и между своими — вкл. (последний выбор запоминается); покупка/QR — выкл. (комиссии нет)
  const plainPurchase = () => st.type === "expense" && !st.person && S.cat.get(st.cat)?.code !== "food.treats";
  const creditOn = () => (st.credit !== null ? st.credit : plainPurchase() ? false : last("credit_funds", true));
  const creditApplies = () => creditVisible() && creditOn();
  const fee = () => (creditApplies() && amount() ? Math.round(Math.abs(toAcc(amount())) * acc().transfer_fee_bp / 10000) : null);

  function hint() {
    if (tooBig()) return html`<span class="neg">Слишком большая сумма — проверь, не лишние ли цифры (не больше 10 000 000).</span>`;
    if (!amount() && !creditVisible()) {
      if (needCat() && st.cat) return html`<span class="dim">Набери сумму</span>`;
      return html`<span class="muted">${st.type === "loan_back" ? "Кто вернул? Тап по человеку подставит весь долг" : st.type === "loan_out" ? "Сумма и кому" : "Сумма, потом категория"}</span>`;
    }
    const usd = st.cur === "USD" ? html`<button class="rate-note" data-act="rate">≈ ${money(toKgs(amount()), { round: true })} по курсу ${fmtRate(rateE4())} (${st.rate ? "свой" : S.meta.rate.source === "manual" ? "ручной" : S.meta.rate.source === "nbkr" ? "НБКР" : "авто"}) ${ico("edit", { size: 13 })}</button>` : "";
    if (creditVisible()) {
      const on = creditOn(), a0 = Math.abs(toAcc(amount())), f = Math.round(a0 * acc().transfer_fee_bp / 10000);
      const sub = !on ? (plainPurchase() ? "покупка по карте/QR — без комиссии" : "свои деньги на кредитке — без комиссии")
        : !amount() ? "с суммы будет +3%" : `спишется ${money(a0 + f)} · комиссия ${money(f)}${st.type === "loan_out" && (st.feeToDebt ?? S.meta.settings.loan_fee_to_debt) ? " (в долг)" : ""}`;
      return html`${usd}<div class="credit-row">${toggle("credit", on, { label: "Кредитные средства +3%", sub })}</div>`;
    }
    if (needCat() && !st.cat) return html`${usd}<span class="muted">Выбери категорию</span>`;
    if (needPerson() && !st.person) return html`${usd}<span class="muted">Выбери человека</span>`;
    return usd;
  }

  function gridCats() {
    const kind = st.type === "income" ? "income" : "expense";
    let ids = (kind === "income" ? incomeGroups().flatMap(g => g.categories || []).map(c => c.id) : cats.filter(id => S.catGroup.get(id)?.kind === "expense")).filter(liveCat);
    ids = ids.slice(0, 9);
    if (st.cat && liveCat(st.cat) && !ids.includes(st.cat)) ids = [st.cat, ...ids.slice(0, 8)];
    return html`<div class="qgrid">${ids.map(id => {
      const c = S.cat.get(id), g = S.catGroup.get(id);
      return html`<button type="button" class="qcell ${st.cat === id ? "on" : ""}" data-cat="${id}" title="${c.name}" style="--c:${groupColor(g.code)}">${catIco(c.code, g.code, { size: 44 })}<span>${shortCat(c.name)}</span></button>`;
    })}<button type="button" class="qcell more" data-act="more-cat"><span class="cat-ico" style="--c:var(--text-3);--s:44px">${ico("grid", { size: 20 })}</span><span>Ещё</span></button></div>`;
  }
  function gridPeople() {
    let ppl = allPeople();
    if (st.type === "loan_back") ppl = ppl.filter(p => p.owed_to_me > 0).sort((a, b) => b.owed_to_me - a.owed_to_me);
    else {
      const f = last("pfreq", {});
      ppl.sort((a, b) => (f[b.id] || 0) - (f[a.id] || 0) || b.owed_to_me - a.owed_to_me || (a.relation === "friend" ? -1 : 1));
    }
    ppl = ppl.slice(0, 9);
    if (st.person && !ppl.some(p => p.id === st.person)) { const p = allPeople().find(x => x.id === st.person); if (p) ppl = [p, ...ppl.slice(0, 8)]; }
    if (!ppl.length) return html`<div class="note">${ico("info", { size: 18 })}<span>Сейчас никто не должен. Выбери человека через «Ещё».</span></div>`;
    // два «Армана» — добавим первую букву фамилии
    const sn = new Map(ppl.map(p => [p.id, shortName(p.display_name)]));
    const dup = new Set([...sn.values()].filter((v, i, a) => a.indexOf(v) !== i));
    const label = p => { const s = sn.get(p.id); if (!dup.has(s)) return s; const other = p.display_name.split(/\s+/).find(w => w !== s); return other ? `${s} ${other[0]}.` : s; };
    return html`<div class="qgrid">${ppl.map(p => html`<button type="button" class="qcell person ${st.person === p.id ? "on" : ""}" data-person="${p.id}" title="${p.display_name}">${avatar(p.display_name, p.photo_url, { size: 44 })}<span>${label(p)}</span>${st.type === "loan_back" && p.owed_to_me > 0 ? html`<em>${fmtNum(p.owed_to_me, { decimals: 0 })}</em>` : ""}</button>`)}
      <button type="button" class="qcell more" data-act="more-person"><span class="cat-ico" style="--c:var(--text-3);--s:44px">${ico("users", { size: 20 })}</span><span>Ещё</span></button></div>`;
  }
  function gridFound() {
    return html`<div class="card found-box">
      <div class="seg" data-seg="found">${[["0", "Нашёл"], ["1", "Пропало"]].map(([v, l]) => html`<button type="button" class="seg-btn ${String(+!!st.lost) === v ? "on" : ""}" data-act="lost" data-val="${v}">${l}</button>`)}</div>
      <p class="field-hint" style="margin:8px 0 0">Корректировка, не доход: деньги были (или пропали), а откуда — не помнишь. Не входит ни в доходы, ни в расходы — только в остаток счёта.</p>
    </div>`;
  }
  function gridTransfer() {
    const a = S.acc.get(st.acc), b = S.acc.get(st.to);
    return html`<div class="xfer">
      <button class="pick" data-act="acc-from"><span class="acc-ico">${accIcon(a?.kind)}</span><span class="pick-main"><small>Откуда</small><span class="pick-name">${a?.name || "—"}</span></span></button>
      <button class="xfer-swap icon-btn" data-act="swap" aria-label="Поменять">${ico("swap")}</button>
      <button class="pick" data-act="acc-to"><span class="acc-ico">${accIcon(b?.kind)}</span><span class="pick-main"><small>${st.type === "saving" ? "Куда отложить" : "Куда"}</small><span class="pick-name">${b?.name || "выбрать"}</span></span></button>
    </div>${st.type === "saving" ? html`<p class="field-hint" style="margin:0">Отложенное${savingsAccount() ? ` лежит на «${savingsAccount().name}»` : ""} — оно уменьшит «можно тратить».</p>` : ""}`;
  }

  // «Как вчера» (волна 6, п. 4): привычные траты в это время — чип сразу записывает (с «Отменить»); на старом ядре ряда нет
  let repeat = [];
  apiGet("suggestions/repeat", { at: nowTs(), limit: 5 }, { fresh: true }).then(r => { repeat = r?.items || []; if (repeat.length) draw(); }).catch(() => {});
  function repeatRow() {
    if (st.type !== "expense" || !repeat.length) return "";
    return html`<div class="chips repeat-row ${wide() || panel ? "wrap" : ""}"><span class="repeat-label">${ico("history", { size: 14 })} как обычно</span>${repeat.map(r => {
      const c = S.cat.get(r.category_id);
      return chip(raw(`${escH(r.merchant || r.category_name || "")} <b>${fmtNum(r.amount)}</b>`), { emoji: catEmoji(c?.code), cls: "tpl rep", act: "rep", val: r.key, attrs: `title="обычно в ${escH(r.usual_time || "")} · ${r.times} раз"` });
    })}</div>`;
  }
  async function useRepeat(key) {
    if (doubleTap("rep:" + key)) return;
    const r = repeat.find(x => x.key === key); if (!r) return;
    repeat = repeat.filter(x => x !== r); // сразу: второй тап по тому же чипу записи не создаст
    const res = await createOp({ ...r.operation, ts: nowTs() }, { label: `как обычно: ${r.merchant || r.category_name}` });
    tg.haptic("success");
    if (r.category_id) bumpCat(r.category_id);
    repeat = repeat.filter(x => x.key !== key);
    toast(`Записал ${money(r.operation.amount, { cur: r.currency })} · ${r.merchant || r.category_name}`, { action: "Отменить", timeout: 5000, onAction: async () => { await undoCreate(res.key); repeat = [r, ...repeat]; toast("Отменил"); draw(); } });
    draw();
  }
  function templatesRow() {
    if (st.type !== "expense") return "";
    const tpls = [...(S.meta.templates || [])].sort((a, b) => (b.use_count || 0) - (a.use_count || 0));
    return html`<div class="chips tpl-row ${wide() || panel ? "wrap" : ""}">${tpls.map(t => {
      const c = S.cat.get(t.category_id);
      return chip(t.amount ? raw(`${escH(t.title.replace(/\s*\d[\d\s]*$/, ""))} <b>${fmtNum(t.amount)}</b>`) : t.title, { emoji: catEmoji(c?.code), cls: "tpl", act: "tpl", val: t.id });
    })}</div>`;
  }

  function view() {
    const a = acc();
    return html`
      ${panel ? "" : topbar({ title: "Ввод", actions: html`<button class="icon-btn" data-act="mode" aria-label="Написать текстом">${ico(st.mode === "text" ? "keyboard" : "text")}</button><a class="icon-btn" href="#/more" aria-label="Ещё">${ico("grid")}</a>` })}
      <div class="screen quick ${panel ? "panel" : ""} ${!panel && st.mode !== "text" ? (wide() ? "desk" : "fit") : ""}">
        ${panel ? html`<div class="panel-head"><b>Быстрый ввод</b><button class="icon-btn" data-act="mode">${ico(st.mode === "text" ? "keyboard" : "text")}</button></div>` : ""}
        <div class="chips type-row ${wide() || panel ? "wrap" : ""}">${TYPES.map(x => chip(x.label, { on: st.type === x.t, act: "type", val: x.t, cls: "accent" }))}</div>
        ${st.mode === "text" ? textMode() : html`
          ${repeatRow()}
          ${templatesRow()}
          <div class="amount-box ${amount() ? "has" : ""}">
            <div class="amount-line"><span class="amount-sign">${amount() && !["transfer", "saving"].includes(st.type) ? (signed() > 0 ? "+" : "−") : ""}</span><span class="amount-val" data-amount>${st.cur === "USD" ? "$" : ""}${displayAmount(st.text)}</span>${st.cur === "USD" ? "" : html`<span class="amount-cur">сом</span>`}</div>
            <div class="amount-meta">
              <div class="cur-seg" role="group" aria-label="Валюта">${[["KGS", "сом"], ["USD", "$"]].map(([c, l]) => html`<button type="button" class="${st.cur === c ? "on" : ""}" data-act="cur" data-val="${c}">${l}</button>`)}</div>
              ${["transfer", "saving"].includes(st.type) ? "" : html`<button class="acc-pill" data-act="acc">${accIcon(a?.kind)}<span>${accShort(a)}</span>${ico("chevD", { size: 14 })}</button>`}
              ${st.type === "expense" && amount() && hasFeature("split") ? html`<button class="acc-pill" data-act="split" title="Разделить счёт с людьми">${ico("users", { size: 16 })}<span>Разделить</span></button>` : ""}
              ${(st.date && st.date !== todayStr()) || st.time ? html`<span class="badge accent">${ico("calendar", { size: 13 })} ${st.date && st.date !== todayStr() ? `${st.date.slice(8)}.${st.date.slice(5, 7)}` : "сегодня"}${st.time ? ` ${st.time}` : ""}</span>` : ""}
              ${st.comment ? html`<span class="badge">${st.comment}</span>` : ""}
              ${st.one_off ? html`<span class="badge">разовая</span>` : ""}
            </div>
            <div class="amount-hint">${hint()}</div>
          </div>
          ${needCat() ? gridCats() : needPerson() ? gridPeople() : st.type === "found" ? gridFound() : gridTransfer()}
          ${keypadHtml({ saveLabel: "Сохранить" })}
        `}
      </div>
      ${panel ? "" : html`<div class="screen quick-today"><div data-today></div></div>`}`;
  }
  function textMode() {
    return html`<div class="card text-entry">
      <textarea class="textarea" data-text placeholder="350 кофе&#10;дал Бакыту 3000&#10;Бакыт вернул 5000 на карту" rows="3">${st.freeText || ""}</textarea>
      <div class="btn-row"><button class="btn btn-lg btn-primary" data-act="parse">${ico("sparkle", { size: 18 })} Разобрать</button></div>
      <p class="field-hint" style="margin:0">Несколько записей — с новой строки или через «;». Ничего не записывается, пока не нажмёшь «Записать».</p>
    </div><div data-drafts></div>`;
  }

  function draw() {
    render(el, view());
    syncMain();
    fit();
    if (!panel) drawToday();
  }
  // блок ввода (типы → клавиатура → «Сохранить») — ровно по видимой высоте над нижней навигацией, без прокрутки:
  // в Telegram — viewportStableHeight (tg.js → --app-h), иначе окно; клавиатура тянется/сжимается под остаток (CSS .fit)
  function fit() {
    if (panel) return;
    const vh = parseFloat(getComputedStyle(document.documentElement).getPropertyValue("--app-h")) || window.innerHeight;
    const top = el.querySelector(".topbar")?.offsetHeight || 0;
    const tab = document.querySelector(".tabbar");
    const tabH = tab && getComputedStyle(tab).display !== "none" ? tab.offsetHeight : 0;
    el.style.setProperty("--quick-h", `${Math.max(360, Math.floor(vh - top - tabH))}px`);
  }
  const onVp = () => fit();
  const wideMQ = matchMedia("(min-width: 1024px)");
  function wide() { return !panel && wideMQ.matches; }
  const onWide = () => draw();
  wideMQ.addEventListener?.("change", onWide);
  addEventListener("resize", onVp);
  addEventListener("budget:viewport", onVp);
  function syncMain() {
    if (panel) return;
    if (st.mode === "keys") tg.main(canSave() ? `Сохранить ${money(signed(), { cur: st.cur })}` : "Сохранить", canSave() ? save : () => tg.haptic("error"), { enabled: canSave() });
    else tg.main(null);
    const k = $(".key.save", el);
    if (k) k.toggleAttribute("disabled", !canSave());
  }
  function updateAmountOnly() {
    const a = $("[data-amount]", el);
    if (!a) return draw();
    // перерисуем только блок суммы и сетку (быстро)
    const box = $(".amount-box", el);
    const tmp = document.createElement("div");
    render(tmp, view());
    box.replaceWith($(".amount-box", tmp));
    syncMain();
  }

  async function drawToday() {
    const host = $("[data-today]", el);
    if (!host) return;
    try {
      const m = thisMonth();
      const data = await apiGet("operations", { month: m });
      const ops = applyOps(data.items, { month: m }).filter(o => o.day === todayStr() && !o.deleted_at);
      const spent = ops.filter(o => o.type === "expense").reduce((s, o) => s + o.amount_kgs, 0);
      render(host, ops.length ? html`<div class="sec-title"><span>Сегодня</span><span class="amt">${money(spent)}</span></div><div class="card list">${collapseTransfers(ops).slice(0, 12).map(o => opRow(o))}</div>`
        : html`<div class="today-empty">${ico("sparkle", { size: 16 })} Сегодня ещё ничего не записано</div>`);
    } catch { host.innerHTML = ""; }
  }

  // Время записи (T1-15): выбранное в «Подробнее» время действует и при дате «сегодня»; без времени — сейчас
  // (сегодня) или 12:00 (другой день)
  function whenTs() {
    const today = todayStr();
    if (st.date && st.date !== today) return `${st.date}T${st.time || "12:00"}:00+06:00`;
    if (st.time) return `${today}T${st.time}:00+06:00`;
    return null;
  }
  // повторное нажатие той же кнопки (шаблон, «как обычно») в пределах 0,8 с — это двойной тап, а не вторая покупка
  const tapAt = new Map();
  function doubleTap(k, ms = 800) { const now = Date.now(), t = tapAt.get(k) || 0; tapAt.set(k, now); return now - t < ms; }
  // Q идея 1: Enter / «Сохранить» / тап по категории без суммы — не молчать, а сказать, чего не хватает
  function pulseAmount() { const av = $(".amount-box", el); av?.classList.add("pulse"); setTimeout(() => av?.classList.remove("pulse"), 700); }
  function whyNot() {
    const m = !amount() ? "Сначала сумма" : tooBig() ? "Слишком большая сумма — проверь, не лишние ли цифры" : needCat() && !st.cat ? "Выбери категорию" : needPerson() && !st.person ? "Выбери человека"
      : ["transfer", "saving"].includes(st.type) && !(st.to && st.to !== st.acc) ? "Выбери счёт «Куда»" : "";
    if (!m) return;
    toast(m, { timeout: 1800, kind: "err" });
    if (!amount()) pulseAmount();
  }
  // Одно нажатие — одна запись (T6-1, T6-2): пока запись ставится, повторный вызов (второй тап, Enter, кнопка Telegram)
  // ничего не делает; сразу после записи форма пуста — лишний тап молча игнорируется, без «Сначала сумма».
  let saving = false, savedAt = 0;
  async function save() {
    if (saving) return;
    if (!canSave()) { if (Date.now() - savedAt < 1200) return; tg.haptic("error"); whyNot(); return; }
    saving = true;
    try { await doSave(); } finally { saving = false; savedAt = Date.now(); }
  }
  async function doSave() {
    const a = amount();
    const body = { type: st.type, amount: signed(), account_id: st.acc };
    body.currency = st.cur; // явно: сумма введена в этой валюте
    if (st.cur === "USD" && st.rate) { body.currency = "USD"; body.rate_e4 = st.rate; }
    if (needCat()) body.category_id = st.cat;
    if (st.person) body.person_id = st.person;
    if (st.comment) body.comment = st.comment;
    if (st.merchant) body.merchant = st.merchant;
    if (st.one_off) body.one_off = true;
    // явно: +3% или без комиссии; fee — в валюте записи (как amount)
    if (creditVisible()) {
      if (hasFeature("credit_fee")) body.credit_fee = creditOn();             // ядро само посчитает комиссию
      else body.fee = creditOn() ? Math.round(amount() * acc().transfer_fee_bp / 10000) : 0; // старое ядро
    }
    else if (st.feeOff) body.fee = 0;
    if (st.type === "loan_out" && st.feeToDebt !== null) body.fee_to_debt = st.feeToDebt;
    if (["transfer", "saving"].includes(st.type)) {
      body.counter_account_id = st.to;
      const B = S.acc.get(st.to);
      // получатель получает введённую сумму (в своей валюте)
      body.counter_amount = B.currency === st.cur ? a : B.currency === "KGS" ? toKgs(a) : Math.round(a * 10000 / rateE4());
    }
    const ts = whenTs();
    if (ts) body.ts = ts;
    const label = needCat() ? S.cat.get(st.cat).name : needPerson() ? allPeople().find(p => p.id === st.person)?.display_name : TYPE_VIEW[st.type].short;
    const res = await createOp(body, { label });
    tg.haptic("success");
    setLast("acc_" + st.type, st.acc); setLast("qtype", st.type);
    if (creditVisible() && st.credit !== null && !plainPurchase()) setLast("credit_funds", st.credit);
    if (st.cat) bumpCat(st.cat);
    if (st.person) { const f = last("pfreq", {}); f[st.person] = (f[st.person] || 0) + 1; setLast("pfreq", f); }
    const msg = `Записал ${money(body.amount, { cur: st.cur })} · ${label}`;
    toast(navigator.onLine ? msg : `${msg} · отправлю, когда будет сеть`, { action: "Отменить", timeout: 5000, kind: navigator.onLine ? "" : "off", onAction: async () => { await undoCreate(res.key); toast("Отменил"); draw(); } });
    Object.assign(st, { text: "", cat: null, person: params.person ? st.person : null, comment: "", merchant: null, date: null, time: null, one_off: false, feeOff: false, feeToDebt: null, rate: null, credit: null });
    draw();
  }

  // ---------------------------------------------------------------- события
  on(el, "click", "[data-key]", async b => {
    const k = b.dataset.key;
    if (k === "save") return save();
    if (k === "more") return details();
    tg.haptic("select");
    st.text = pressKey(st.text, k);
    updateAmountOnly();
  });
  on(el, "change", 'input[name="credit"]', i => { st.credit = i.checked; tg.haptic("select"); updateAmountOnly(); });
  // долгое нажатие ⌫ — стереть всё
  let lp;
  el.addEventListener("pointerdown", e => { if (e.target.closest("[data-key=back]")) lp = setTimeout(() => { st.text = ""; tg.haptic("medium"); updateAmountOnly(); }, 500); });
  el.addEventListener("pointerup", () => clearTimeout(lp));
  el.addEventListener("pointerleave", () => clearTimeout(lp));

  on(el, "click", "[data-act]", async b => {
    const a = b.dataset.act;
    if (a === "type") {
      if (st.type === b.dataset.val) return;
      st.type = b.dataset.val; st.cat = null; st.lost = false; if (!params.person) st.person = null;
      st.acc = defAcc();
      if (st.type === "saving") st.to = savingsAccount()?.id;
      if (st.type === "transfer") st.to = (freeAccount()?.id !== st.acc ? freeAccount()?.id : null) || null;
      tg.haptic("select"); draw();
    }
    if (a === "lost") { st.lost = b.dataset.val === "1"; tg.haptic("select"); draw(); return; }
    if (a === "cur") {
      const c = b.dataset.val; if (c === st.cur) return;
      st.cur = c; st.rate = null; tg.haptic("select");
      if (!["transfer", "saving"].includes(st.type)) {
        if (c === "USD" && acc()?.currency !== "USD") st.acc = S.meta.accounts.find(x => x.currency === "USD")?.id ?? st.acc;
        if (c === "KGS" && acc()?.currency === "USD") st.acc = defAcc();
      }
      draw(); return;
    }
    if (a === "rate") {
      const v = await promptSheet({ title: "Курс этой записи", label: "Сом за $1", value: fmtRate(rateE4()), hint: "Только для этой записи. Общий курс — на «На руках».", ok: "Применить" });
      const n = parseAmount(v); if (n && n > 1000 && n < 100000) { st.rate = n * 100; draw(); }
      return;
    }
    if (a === "mode") { st.mode = st.mode === "text" ? "keys" : "text"; draw(); if (st.mode === "text") setTimeout(() => $("[data-text]", el)?.focus(), 50); }
    if (a === "split") {
      const { splitSheet } = await import("../split.js");
      splitSheet({ amount: amount(), currency: st.cur, account_id: st.acc || undefined, category_id: st.cat, comment: st.comment || undefined, ts: whenTs() || undefined })
        .then(r => { if (r) { st.text = ""; st.comment = ""; draw(); } });
      return;
    }
    if (a === "acc" || a === "acc-from") { const id = await pickAccount({ selected: st.acc, amount: amount() || null, type: st.type, person: st.person }); if (id) { st.acc = id; if (st.to === id) st.to = null; if (S.acc.get(id)?.currency === "USD") st.cur = "USD"; draw(); } }
    if (a === "acc-to") { const id = await pickAccount({ selected: st.to, exclude: st.acc, title: "Куда" }); if (id) { st.to = id; draw(); } }
    if (a === "swap") { [st.acc, st.to] = [st.to, st.acc]; draw(); }
    if (a === "to-free") { const mb = freeAccount(); if (mb) { st.acc = mb.id; tg.haptic("select"); draw(); toast(`Перевод с «${mb.name}» — без комиссии`); } }
    if (a === "more-cat") { const id = await pickCategory({ kind: st.type === "income" ? "income" : "expense", selected: st.cat }); if (id) { st.cat = id; draw(); } }
    if (a === "more-person") { const id = await pickPerson({ selected: st.person, debtorsFirst: st.type === "loan_back" }); if (id) { selectPerson(id); } }
    if (a === "tpl") return useTpl(Number(b.dataset.val));
    if (a === "rep") return useRepeat(b.dataset.val);
    if (a === "parse") return parse();
  });
  on(el, "click", "[data-cat]", b => {
    const id = Number(b.dataset.cat);
    st.cat = st.cat === id ? null : id; tg.haptic("select");
    updateGrid();
    if (st.cat && !amount()) { toast("Сначала сумма", { timeout: 1500, kind: "err" }); pulseAmount(); }
  });
  on(el, "click", "[data-person]", b => selectPerson(Number(b.dataset.person)));
  function selectPerson(id) {
    st.person = st.person === id ? null : id; tg.haptic("select");
    if (st.person && st.type === "loan_back" && !amount()) {
      const p = allPeople().find(x => x.id === id);
      if (p?.owed_to_me > 0) st.text = toInput(p.owed_to_me);
    }
    draw();
  }
  function updateGrid() {
    const tmp = document.createElement("div"); render(tmp, view());
    const g = $(".qgrid", el); if (g) g.replaceWith($(".qgrid", tmp));
    const box = $(".amount-box", el); if (box) box.replaceWith($(".amount-box", tmp));
    syncMain();
  }
  on(el, "click", "[data-act=op]", b => {
    // строка «Сегодня»
  });
  on(el, "click", ".row[data-act=op], .row[data-act=xfer]", async b => {
    const m = thisMonth();
    const data = await apiGet("operations", { month: m });
    const all = applyOps(data.items, { month: m });
    if (b.dataset.act === "xfer") { const x = collapseTransfers(all).find(o => o._xfer && (String(o.id) === b.dataset.id || o.client_id === b.dataset.cid)); if (x) transferSheet(x, { onChanged: draw }); return; }
    const op = all.find(o => String(o.id) === b.dataset.id || o.client_id === b.dataset.cid);
    if (op) opSheet(op, { onChanged: draw });
  });

  async function useTpl(id) {
    if (doubleTap("tpl:" + id)) return;
    const t = S.meta.templates.find(x => x.id === id);
    if (!t) return;
    const typed = amount();
    if (!t.amount && !typed) {
      // шаблон без суммы: подставить категорию/человека, ждём сумму
      st.type = t.type; st.cat = t.category_id; st.person = t.person_id; st.acc = t.account_id || st.acc; st.merchant = t.merchant;
      st.comment = t.person_id ? (t.comment || "") : st.comment;
      draw(); tg.haptic("select");
      const av = $(".amount-box", el); av?.classList.add("pulse"); setTimeout(() => av?.classList.remove("pulse"), 700);
      toast(`${t.title}: набери сумму`, { timeout: 2000 });
      return;
    }
    const res = await useTemplate(t, typed || t.amount);
    tg.haptic("success");
    if (t.category_id) bumpCat(t.category_id);
    toast(`Записал ${money(-(typed || t.amount))} · ${t.title.replace(/\s*\d[\d\s]*$/, "")}`, { action: "Отменить", timeout: 5000, onAction: async () => { await undoCreate(res.key); toast("Отменил"); draw(); } });
    st.text = ""; draw();
  }

  // ---------------------------------------------------------------- подробнее
  function details() {
    const today = todayStr();
    const yest = new Date(new Date(today + "T12:00:00") - 86400000).toISOString().slice(0, 10);
    const s = openSheet({
      title: "Подробнее",
      body: html`<div class="chips">${chip("Сегодня", { on: !st.date || st.date === today, act: "d", val: today })}${chip("Вчера", { on: st.date === yest, act: "d", val: yest })}</div>
        <div class="form-2"><label class="field"><span class="field-label">Дата</span><input class="input" type="date" name="date" value="${st.date || today}"></label>
        <label class="field"><span class="field-label">Время</span><input class="input" type="time" name="time" value="${st.time || ""}"></label></div>
        <label class="field"><span class="field-label">Где / что</span><input class="input" name="merchant" value="${st.merchant || ""}" placeholder="Кофейня, магазин…" autocomplete="off"></label>
        <label class="field"><span class="field-label">Комментарий</span><input class="input" name="comment" value="${st.comment || ""}" placeholder="за обед с Эрланом" autocomplete="off"></label>
        ${st.type === "expense" ? toggle("one_off", st.one_off, { label: "Разовая трата", sub: "не входит в средние траты" }) : ""}
        ${S.acc.get(st.acc)?.transfer_fee_bp && !creditVisible() ? toggle("fee", !st.feeOff, { label: "Комиссия 3% кредитки", sub: "за переводы людям; покупки и QR — без комиссии" }) : ""}
        ${st.type === "loan_out" ? toggle("ftd", st.feeToDebt ?? S.meta.settings.loan_fee_to_debt, { label: "3% — в долг человека", sub: "как в журнале: займ 3 000 = 3 090" }) : ""}
        <button class="btn btn-primary btn-lg btn-block" data-ok>Готово</button>`,
    });
    on(s.body, "click", "[data-act=d]", b => { s.body.querySelector("[name=date]").value = b.dataset.val; s.body.querySelectorAll("[data-act=d]").forEach(x => x.classList.toggle("on", x === b)); });
    s.body.querySelector("[data-ok]").onclick = () => {
      const g = n => s.body.querySelector(`[name=${n}]`);
      st.date = g("date").value || null; st.time = g("time").value || null;
      st.merchant = g("merchant").value.trim() || null; st.comment = g("comment").value.trim();
      if (g("one_off")) st.one_off = g("one_off").checked;
      if (g("fee")) st.feeOff = !g("fee").checked;
      if (g("ftd")) st.feeToDebt = g("ftd").checked;
      s.close(); draw();
    };
  }

  // ---------------------------------------------------------------- текстом
  async function parse() {
    const ta = $("[data-text]", el);
    st.freeText = ta.value;
    if (!ta.value.trim()) return;
    let res;
    try { res = isMock() || !navigator.onLine ? localParse(ta.value, { account_id: st.acc }) : await apiPost("quick/parse", { text: ta.value }); }
    catch { res = localParse(ta.value, { account_id: st.acc }); }
    // ничего не пропадает молча (Q №17, идея 2): вторая сумма внутри записи и куски, которые ядро не поняло, — на виду
    st.drafts = res.drafts.map(d => ({ ...d, _ok: false, extra: extraPart(d.text) }));
    st.unparsed = res.unparsed || null;
    drawDrafts();
  }
  function drawDrafts() {
    const host = $("[data-drafts]", el);
    render(host, html`${st.unparsed ? html`<div class="note warn" style="margin-bottom:8px">${ico("alert", { size: 18 })}<span>Не разобрал: «${st.unparsed}» — этого нет в записях ниже. Допиши отдельной строкой.</span></div>` : ""}${(st.drafts || []).map((d, i) => draftCard(d, i))}
      ${st.drafts?.filter(d => !d._ok && draftReady(d)).length > 1 ? html`<button class="btn btn-primary btn-lg btn-block" data-dall>${ico("check", { size: 18 })} Записать все (${st.drafts.filter(d => !d._ok && draftReady(d)).length})</button>` : ""}`);
  }
  // черновик можно записать: есть сумма и в missing нет ничего, что не закрыто на карточке. Одна проверка для «Записать»,
  // «Записать все (N)» и самой записи (T6-R1: «Записать все» раньше обходила метки bad_date / too_large / рубли)
  // «куда» у перевода/«Отложил» не блокирует: без него «Записать» откроет клавиатуру с уже набранным;
  // новый человек из текста («дал Саше») добавится при «Записать»
  function draftReady(d) {
    return !!d && !!d.amount && Math.abs(d.amount) <= MAX_UNITS * 100 && !(d.missing || []).filter(m => m !== "counter_account_id"
      && !(m === "category_id" && d.category_id) && !(m === "person_id" && (d.person_id || d.new_person)) && !(m === "account_id" && d.account_id)).length;
  }
  // почему черновик не записать — те же метки, что у ядра и бота (drafts[].missing): рубли, > 10 млн, несуществующая дата
  function draftWhy(d) {
    const m = d.missing || [], out = [];
    if (m.includes("unsupported_currency")) out.push("Рубли не поддерживаю — напиши в сомах или $ и разбери ещё раз.");
    if (m.includes("too_large")) out.push("Слишком большая сумма — проверь, не лишние ли цифры, и разбери ещё раз.");
    if (m.includes("bad_date")) { const b = badDates(d.text); out.push(`Нет такой даты${b.length ? ` — «${b.join("», «")}»` : ""}: проверь число и разбери ещё раз. Сегодняшней датой молча не запишу.`); }
    return out;
  }
  function draftCard(d, i) {
    if (d._ok) return html`<div class="card draft done">${ico("checkCircle", { size: 20, cls: "pos" })} <span>${d._label}</span></div>`;
    const c = S.cat.get(d.category_id), g = c ? S.catGroup.get(c.id) : null;
    const p = allPeople().find(x => x.id === d.person_id);
    const a = S.acc.get(d.account_id);
    const ok = draftReady(d);
    return html`<div class="card draft" data-i="${i}">
      <div class="draft-top">${catIco(c?.code, g?.code, { size: 40, emoji: c ? undefined : TYPE_VIEW[d.type].emoji, color: c ? undefined : TYPE_VIEW[d.type].color })}
        <div class="row-main"><div class="row-title">${TYPE_VIEW[d.type].short}${p ? ` · ${p.display_name}` : ""}</div><div class="row-sub">«${d.text}»</div></div>
        ${d.amount ? amt(d.amount, { cur: d.currency }) : html`<span class="badge warn">нет суммы</span>`}</div>
      ${d.fee ? html`<div class="row-sub" style="margin:6px 0 0 52px">+3% = ${money(d.fee)}${freeAccount() ? ` · с «${freeAccount().name}» бесплатно` : ""}</div>` : ""}
      ${draftWhy(d).map(t => html`<div class="note warn draft-why" style="margin-top:8px">${ico("alert", { size: 18 })}<span>${t}</span></div>`)}
      ${d.extra ? html`<div class="note warn draft-extra" style="margin-top:8px">${ico("alert", { size: 18 })}<span>Не разобрал: «${d.extra}» — вторая сумма в этой записи не учтена.</span><button class="btn btn-sm" data-dsplit="${i}">Отдельной записью</button></div>` : ""}
      <div class="chips wrap draft-chips">
        ${d.type === "expense" || d.type === "income" ? html`${[d.category_id, ...(d.category_alternatives || [])].filter(Boolean).slice(0, 4).map(id => chip(S.cat.get(id)?.name, { on: id === d.category_id, act: "dcat", val: `${i}:${id}`, emoji: catEmoji(S.cat.get(id)?.code) }))}${chip("другая…", { act: "dcatmore", val: i, cls: "dashed" })}` : ""}
        ${(d.person_candidates || []).length ? d.person_candidates.map(id => chip(allPeople().find(x => x.id === id)?.display_name, { on: id === d.person_id, act: "dp", val: `${i}:${id}` })) : ""}
        ${["loan_out", "loan_back", "for_other", "my_debt"].includes(d.type) && !d.person_id && d.new_person ? chip(`+ ${d.new_person} (новый)`, { on: true, act: "dpmore", val: i }) : ""}
        ${["loan_out", "loan_back", "for_other", "my_debt"].includes(d.type) && !d.person_id && !d.new_person && !(d.person_candidates || []).length ? chip("кто?", { act: "dpmore", val: i, cls: "dashed" }) : ""}
        ${d.ts && d.ts.slice(0, 16) !== nowTs().slice(0, 16) ? chip(`${d.ts.slice(0, 10) === todayStr() ? "сегодня" : `${d.ts.slice(8, 10)}.${d.ts.slice(5, 7)}`}${/T12:00/.test(d.ts) ? "" : ` ${d.ts.slice(11, 16)}`}`, { on: true, cls: "draft-when" }) : ""}
        ${chip(a ? accShort(a) : "какой счёт?", { act: "dacc", val: i, cls: a ? "" : "dashed" })}
        ${["transfer", "saving"].includes(d.type) ? (() => { const t = S.acc.get(draftTo(d)); return chip(t ? `→ ${accShort(t)}` : "куда?", { act: "dto", val: i, cls: t ? "" : "dashed" }); })() : ""}
      </div>
      <div class="btn-row" style="margin-top:10px"><button class="btn" data-dno="${i}">${ico("x", { size: 18 })} Убрать</button><button class="btn btn-primary" data-dok="${i}" ${ok ? "" : raw("disabled")}>${ico("check", { size: 18 })} Записать</button></div>
    </div>`;
  }
  on(el, "click", "[data-act=dcat]", b => { const [i, id] = b.dataset.val.split(":").map(Number); st.drafts[i].category_id = id; drawDrafts(); });
  on(el, "click", "[data-act=dcatmore]", async b => { const i = Number(b.dataset.val); const id = await pickCategory({ kind: st.drafts[i].type === "income" ? "income" : "expense" }); if (id) { st.drafts[i].category_id = id; drawDrafts(); } });
  on(el, "click", "[data-act=dp]", b => { const [i, id] = b.dataset.val.split(":").map(Number); st.drafts[i].person_id = id; drawDrafts(); });
  on(el, "click", "[data-act=dpmore]", async b => { const i = Number(b.dataset.val); const id = await pickPerson({}); if (id) { st.drafts[i].person_id = id; drawDrafts(); } });
  on(el, "click", "[data-act=dacc]", async b => { const i = Number(b.dataset.val); const id = await pickAccount({ selected: st.drafts[i].account_id }); if (id) { st.drafts[i].account_id = id; drawDrafts(); } });
  on(el, "click", "[data-act=dto]", async b => { const i = Number(b.dataset.val); const id = await pickAccount({ selected: draftTo(st.drafts[i]), exclude: st.drafts[i].account_id, title: "Куда" }); if (id) { st.drafts[i].counter_account_id = id; delete st.drafts[i].counter_amount; drawDrafts(); } });
  on(el, "click", "[data-dno]", b => { st.drafts.splice(Number(b.dataset.dno), 1); drawDrafts(); });
  // «Отдельной записью»: неразобранную часть разобрать как новую запись сразу после этой, из исходной убрать
  on(el, "click", "[data-dsplit]", async b => {
    const i = Number(b.dataset.dsplit), d = st.drafts[i];
    if (!d?.extra) return;
    const part = d.extra;
    let more;
    try { more = isMock() || !navigator.onLine ? localParse(part, { account_id: st.acc }) : await apiPost("quick/parse", { text: part }); }
    catch { more = localParse(part, { account_id: st.acc }); }
    const first = String(d.text).indexOf(part);
    d.text = (first > 0 ? String(d.text).slice(0, first) : d.text).replace(/[,;\s]+$/, "");
    if (d.comment && d.comment.includes(part)) d.comment = d.comment.replace(part, "").replace(/[,;\s]+$/, "").trim() || null;
    d.extra = null;
    st.drafts.splice(i + 1, 0, ...more.drafts.map(x => ({ ...x, _ok: false, extra: extraPart(x.text) })));
    drawDrafts();
  });
  on(el, "click", "[data-dok]", b => commitDraft(Number(b.dataset.dok)));
  // «Записать все» — только готовые черновики; остальные (нет даты «31.02», рубли, > 10 млн, не выбран человек…) остаются
  // на экране с причиной, и тост говорит, сколько не записано (T6-R1)
  on(el, "click", "[data-dall]", async () => {
    let skipped = 0;
    for (let i = 0; i < st.drafts.length; i++) {
      const d = st.drafts[i];
      if (d._ok) continue;
      if (!draftReady(d)) { skipped++; continue; }
      await commitDraft(i, true);
    }
    if (skipped) toast(`${skipped} не записал — исправь текст и разбери ещё раз`, { kind: "err", timeout: 4000 });
  });
  async function commitDraft(i, quiet) {
    const d = st.drafts[i];
    if (!d || !d.amount || d._ok || d._busy) return; // двойной тап по «Записать» — одна запись
    if (!draftReady(d)) { if (!quiet) toast(draftWhy(d)[0] || "Черновик не готов — проверь его", { kind: "err" }); return; } // T6-R1
    const body = { type: d.type, amount: d.amount, account_id: d.account_id };
    if (d.currency) body.currency = d.currency; // черновик — всегда со своей валютой («$20 мбанк» не станет 20 сом)
    ["category_id", "person_id", "merchant", "comment"].forEach(k => { if (d[k] != null) body[k] = d[k]; });
    if (d.type === "income" || d.type === "expense") { if (!body.category_id) return toast("Выбери категорию", { kind: "err" }); }
    if (d.ts) body.ts = d.ts; // «вчера», «05.12», «в 12:30» — время из текста (ядро, T1-6)
    // «дал Саше 3000», а Саши нет в людях: карточка уже сказала «новый человек» — добавляем и пишем на него
    if (!body.person_id && d.new_person && ["loan_out", "loan_back", "for_other", "my_debt"].includes(d.type)) {
      d._busy = true;
      try {
        const pb = { display_name: d.new_person, full_name: null, relation: "friend", phone: null, aliases: [] };
        const p = await entityCreate("person", "people", pb, { ...pb, telegram: null, notes: null, photo_url: null, is_archived: false, owed_to_me: 0, i_owe: 0, version: 1 }, { label: "новый человек" });
        d.person_id = body.person_id = p.id; d.new_person = null;
      } finally { d._busy = false; }
    }
    // «отложил 1000», «перевод 500 на мбанк» (T1-5): нужны оба счёта; не хватает — открываем клавиатуру с уже набранным
    if (["transfer", "saving"].includes(d.type)) {
      const from = d.account_id ?? S.meta.settings.default_account_id, to = draftTo(d);
      if (!to || to === from) return toKeys(d, from, to);
      const A = S.acc.get(from), B = S.acc.get(to), cur = d.currency || A?.currency || "KGS", abs = Math.abs(d.amount), r = S.meta.rate.rate_e4;
      Object.assign(body, { account_id: from, counter_account_id: to, amount: -abs, currency: cur });
      // сколько придёт на счёт «куда» — из черновика ядра (FP: counter_amount по курсу дня), пока «куда» не меняли; иначе — по курсу здесь
      body.counter_amount = d.counter_amount != null && to === d.counter_account_id ? Math.abs(d.counter_amount)
        : B.currency === cur ? abs : B.currency === "KGS" ? Math.round(abs * r / 10000) : Math.round(abs * 10000 / r);
      if (A?.transfer_fee_bp) { if (hasFeature("credit_fee")) body.credit_fee = !!d.fee; else body.fee = d.fee || 0; }
      delete body.category_id; delete body.person_id;
    }
    const label = d.text;
    d._busy = true;
    let r;
    try { r = await createOp(body, { label }); } finally { d._busy = false; }
    d._ok = true; d._label = `Записал: ${d.text}`; d._key = r.key;
    tg.haptic("success");
    if (!quiet) toast(`Записал · ${d.text}`, { action: "Отменить", timeout: 5000, onAction: async () => { await undoCreate(r.key); d._ok = false; drawDrafts(); } });
    drawDrafts();
    if (st.drafts.every(x => x._ok)) { st.freeText = ""; const ta = $("[data-text]", el); if (ta) ta.value = ""; }
  }

  // куда переводим: из черновика ядра (если оно его дало), иначе для «Отложил» — копилка
  function draftTo(d) { return d.counter_account_id ?? (d.type === "saving" ? savingsAccount()?.id ?? null : null); }
  function toKeys(d, from, to) {
    Object.assign(st, { mode: "keys", type: d.type, text: toInput(Math.abs(d.amount)), acc: from, to: to && to !== from ? to : null, cur: d.currency || "KGS", credit: null });
    if (st.type === "saving" && !st.to) st.to = savingsAccount()?.id !== from ? savingsAccount()?.id : null;
    draw();
    toast(st.to ? "Проверь счета и нажми «Сохранить»" : "Выбери счёт «Куда» и нажми «Сохранить»", { timeout: 2500 });
  }
  draw();
  const off = onChange(() => { if (!panel) drawToday(); });
  // клавиатура компьютера: цифры, запятая, Backspace, Enter
  const onKey = e => {
    if (st.mode !== "keys" || e.target.closest?.("input,textarea,select") || document.querySelector(".sheet-wrap")) return;
    // клавиатура компьютера: печатает открытый «Ввод»; правая панель — только когда «Ввода» на экране нет (не печатать дважды)
    if (panel && document.querySelector("#main .screen.quick")) return;
    let k = null;
    if (/^[0-9]$/.test(e.key)) k = e.key; else if (e.key === "," || e.key === ".") k = ","; else if (e.key === "Backspace") k = "back";
    if (k) { st.text = pressKey(st.text, k); updateAmountOnly(); e.preventDefault(); }
    // Enter: зажатая клавиша (автоповтор) — не новая запись (T6-2); повторный вход в save() отсекает сам save
    if (e.key === "Enter") { e.preventDefault(); if (e.repeat) return; save(); }
  };
  document.addEventListener("keydown", onKey);
  return () => { off(); document.removeEventListener("keydown", onKey); removeEventListener("resize", onVp); removeEventListener("budget:viewport", onVp); wideMQ.removeEventListener?.("change", onWide); if (!panel) tg.main(null); };
}

// группа «близкий человек» названа по имени: «Квартира Имя» → «Квартира И.», «Имя прочее» → «Имя»
function personShort(name) {
  const flat = /^Квартира (\S)\S*$/.exec(name); if (flat) return `Квартира ${flat[1]}.`;
  const other = /^(\S+) прочее$/.exec(name); return other ? other[1] : "";
}
function shortCat(name) {
  return ({ "Кафе и рестораны": "Кафе", "Кофе и перекусы": "Кофе", "Угощения и переводы друзьям": "Угостил", "Родители и дом": "Семья", "Компьютерный клуб": "Комп. клуб", "Прочие развлечения": "Развлеч.", "Одежда и парфюм": "Одежда", "Прочие покупки": "Покупки", "Уход за собой": "Уход", "Мобильная связь": "Связь", "Налоги и полис ИП": "Налоги ИП", "Госуслуги и прочее": "Госуслуги", "Комиссия 3% за переводы": "Комиссия", "Прочие сервисы": "Сервисы", "Микропроекты": "Проекты", "Проценты банка": "Проценты", "Прочие доходы": "Прочее", "От семьи": "От семьи", "Билеты и поездки": "Поездки", "Врачи и медцентры": "Врачи", "Не разобрано": "Уточнить" })[name] || personShort(name) || name;
}
function escH(s) { return String(s).replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]); }
