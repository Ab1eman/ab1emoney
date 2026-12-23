// План (обязательные, годовые, ожидаемые доходы, покупки; отметки «оплачено / пришло»), Календарь, Лимиты.
import { html, raw, render, ico, amt, row, badge, chip, toggle, bar, on, $, empty, skeletonRows, toast, openSheet, promptSheet, confirmSheet, seg, catIco } from "../ui.js";
import { money, fmtNum, fmtDate, fmtWindow, fmtMonth, parseAmount, toInput, todayStr, thisMonth, addMonths, MONTHS_GEN, WD, uuid } from "../format.js";
import { S, entityPatch, entityCreate, entityLocal, entityValue, newEntities, applyEntity, accounts, accShort, onChange, catByCode } from "../store.js";
import { apiGet, apiSend } from "../api.js";
import { topbar, pickAccount, pickCategory, monthFrom } from "./common.js";
import { obligationSheet, incomeSheet, receiveSheet, purchaseSheet, incomePlanSheet, KIND_LABEL } from "./planforms.js";
import { catEmoji, groupColor } from "../cats.js";
import { glyph } from "../icons.js";
import { loadGroupPlan, groupPlanCard, groupPlanSheet } from "../groupplan.js";
import { tg } from "../tg.js";

const usd = (a, c) => (c === "USD" ? `$${fmtNum(a)}` : money(a));

export async function mount(el, params, ctx) {
  const month = thisMonth();
  let ob = null, inc = null, pur = null, plans = [], err = null, gp = null;
  async function load() {
    loadGroupPlan(month).then(g => { gp = g; if (ob) draw(); }).catch(() => {});
    try {
      const [o, i, p, ip] = await Promise.all([apiGet("obligations"), apiGet("incomes", { month }), apiGet("purchases"), apiGet("income-plans").catch(() => ({ items: [] }))]);
      plans = [...(ip.items || []), ...newEntities("income_plan")].map(x => applyEntity("income_plan", x)).filter(x => !x._deleted);
      ob = [...o.items, ...newEntities("obligation")].map(x => applyEntity("obligation", x)).filter(x => !x._deleted && !(x.active_to && x.active_to < todayStr()));
      inc = [...i.items, ...newEntities("income")].map(x => applyEntity("expected_income", x)).filter(x => !x._deleted);
      pur = [...p.items, ...newEntities("purchase")].map(x => applyEntity("purchase", x)).filter(x => !x._deleted);
    } catch (e) { err = e; }
    draw();
  }
  function view() {
    const head = topbar({ title: "План", back: true, actions: html`<a class="icon-btn" href="#/calendar" aria-label="Календарь">${ico("calendar")}</a>` });
    if (err) return html`${head}<div class="screen">${empty({ emoji: "📡", title: "Не загрузилось", text: err.message })}</div>`;
    if (!ob) return html`${head}<div class="screen">${skeletonRows(6)}</div>`;
    const monthly = ob.filter(o => o.kind === "monthly"), other = ob.filter(o => o.kind !== "monthly");
    const totalOb = monthly.filter(o => o.mandatory).reduce((s, o) => s + (o.amount_kgs || 0), 0);
    const totalInc = inc.filter(i => i.status === "expected").reduce((s, i) => s + i.amount_kgs, 0);
    const obRow = o => {
      const paid = o.paid_this_period;
      const c = S.cat.get(o.category_id);
      return row({
        lead: catIco(c?.code, S.catGroup.get(o.category_id)?.code, { size: 40 }), title: o.title,
        sub: html`${o.kind === "monthly" ? `${o.day_of_month}-го` : o.kind === "yearly" ? `${o.day_of_month || ""} ${MONTHS_GEN[(o.month_of_year || 1) - 1]}` : fmtDate(o.due_date)} · ${KIND_LABEL[o.kind]}${o.next_due && !paid ? ` · след. ${fmtDate(o.next_due)}` : ""}${o._pending ? html` ${badge("не отпр.", "pending")}` : ""}`,
        side: html`${o.amount != null ? amt(-(o.amount), { cur: o.currency, color: false }) : html`<span class="badge warn">сумма?</span>`}${o.currency === "USD" && o.amount_kgs ? html`<div class="row-sub">${money(o.amount_kgs, { round: true })}</div>` : ""}`,
        act: "ob", attrs: `data-id="${o.id}"`, cls: paid ? "paid" : "",
      });
    };
    return html`${head}<div class="screen">
      <div class="stats">
        <div class="stat"><div class="k">Обязательные в месяц</div><div class="v">${fmtNum(totalOb, { decimals: 0 })} <small>сом</small></div><div class="d dim">${monthly.length} в месяц</div></div>
        <div class="stat"><div class="k">Ждём в ${MONTHS_GEN[Number(month.slice(5)) - 1].replace(/я$/, "е").replace(/а$/, "е")}</div><div class="v pos">${fmtNum(totalInc, { decimals: 0 })} <small>сом</small></div><div class="d dim">${inc.filter(i => i.status === "expected").length} поступления</div></div>
      </div>
      <div class="sec-title"><span>Обязательные</span><button class="link-btn" data-act="add-ob">+ добавить</button></div>
      ${monthly.length ? html`<div class="card list">${monthly.map(o => obRow(o))}</div>` : html`<div class="card">${empty({ emoji: "🗓️", title: "Обязательных нет", text: "Добавь подписку или платёж — попадёт в «На руках»." })}</div>`}
      ${other.length ? html`<div class="sec-title"><span>Годовые и разовые</span></div><div class="card list">${other.map(obRow)}</div>` : ""}
      <div class="sec-title"><span>Доходы · ${fmtMonth(month).split(" ")[0].toLowerCase()}</span><button class="link-btn" data-act="add-inc">+ добавить</button></div>
      ${inc.length ? html`<div class="card list">${inc.map(i => row({
        lead: catIco(sourceCat(i.source), null, { size: 40 }), title: i.title,
        sub: html`${fmtWindow(i.window_from, i.window_to)}${i.account_id ? ` · ${accShort(i.account_id)}` : ""}${i.note ? ` · ${i.note}` : ""}`,
        side: html`${amt(i.amount, { cur: i.currency })}${i.status === "received" ? html`<div class="row-sub pos">пришло ✓</div>` : html`<button class="btn btn-sm btn-pos" data-act="recv" data-id="${i.id}">Пришло</button>`}`,
        act: "inc", attrs: `data-id="${i.id}"`,
      }))}</div>` : html`<div class="card">${empty({ emoji: "💸", title: "Доходов не ждём", text: "Добавь зарплату или выплату — появится в «На руках»." })}</div>`}
      <div class="sec-title"><span>Постоянные доходы</span><button class="link-btn" data-act="add-plan">+ добавить</button></div>
      ${plans.length ? html`<div class="card list">${plans.map(pl => row({
        lead: catIco(sourceCat(pl.source), null, { size: 40 }), title: pl.title,
        sub: `каждый месяц ${pl.day_from}${pl.day_to && pl.day_to !== pl.day_from ? `–${pl.day_to}` : ""}-го${pl.account_id ? ` · ${accShort(pl.account_id)}` : ""}${pl.note ? ` · ${pl.note}` : ""}`,
        side: amt(pl.amount, { cur: pl.currency }), act: "plan", attrs: `data-id="${pl.id}"`,
      }))}</div>` : html`<div class="card"><p class="field-hint" style="margin:0">Зарплата, выплаты каждый месяц — добавь, и ожидание будет появляться само.</p></div>`}
      ${gp ? html`<div class="sec-title"><span>Бюджет по группам · ${fmtMonth(month).split(" ")[0].toLowerCase()}</span></div>${groupPlanCard(gp, { title: "План против факта" })}` : ""}
      <div class="sec-title"><span>Планируемые покупки</span><button class="link-btn" data-act="add-pur">+ добавить</button></div>
      ${pur.length ? html`<div class="card list">${pur.map(p => row({
        lead: catIco(S.cat.get(p.category_id)?.code || "shop.other", S.catGroup.get(p.category_id)?.code || "shop", { size: 40 }), title: p.title,
        sub: html`${p.target_month ? fmtMonth(p.target_month) : "когда-нибудь"}${p.person_id ? ` · ${S.people.get(p.person_id)?.display_name || ""}` : ""} · ${({ planned: "в плане", bought: "куплено", dropped: "передумал" })[p.status]}${p.include_in_forecast && p.status === "planned" ? " · в прогнозе" : ""}`,
        side: p.amount != null ? amt(-p.amount, { color: false }) : html`<button class="btn btn-sm btn-soft" data-act="pur-amt" data-id="${p.id}">сумма?</button>`,
        act: "pur", attrs: `data-id="${p.id}"`,
      }))}</div>` : html`<div class="card">${empty({ emoji: "🛍️", title: "Покупок в плане нет" })}</div>`}
      <div class="card list">${row({ lead: html`<span class="more-ico">${ico("calendar")}</span>`, title: "Календарь", sub: "зарплаты, подписки, обещания на месяц", act: "nav", attrs: 'data-href="#/calendar"', chevron: true })}
        ${row({ lead: html`<span class="more-ico">${ico("gauge")}</span>`, title: "Лимиты", sub: "мягкие — только предупреждение", act: "nav", attrs: 'data-href="#/limits"', chevron: true })}</div>
    </div>`;
  }
  function draw() { render(el, view()); }

  on(el, "click", "[data-act]", async b => {
    if (b.dataset.act === "gp-edit") { groupPlanSheet(month, gp).then(g => { if (g) { gp = g; draw(); } }); return; }
    const a = b.dataset.act, id = Number(b.dataset.id);
    if (a === "nav") ctx.go(b.dataset.href);
    const done = { onDone: () => load(), month };
    if (a === "ob") obligationSheet(ob.find(o => o.id === id), done);
    if (a === "recv") receiveSheet(inc.find(i => i.id === id), done);
    if (a === "inc") incomeSheet(inc.find(i => i.id === id), done);
    if (a === "pur" || a === "pur-amt") purchaseSheet(pur.find(p => p.id === id), done);
    if (a === "add-ob") obligationSheet(null, done);
    if (a === "add-pur") purchaseSheet(null, done);
    if (a === "add-inc") incomeSheet(null, done);
    if (a === "add-plan") incomePlanSheet(null, done);
    if (a === "plan") incomePlanSheet(plans.find(x => x.id === id), done);
  });

  const off = onChange(() => ob && load());
  load();
  return off;
}
// источник плана дохода → его категория из базы (код «income.<источник>»), иначе — прочие доходы
// source ожидаемого дохода: код категории без «income.» (группа по умолчанию) или целиком, с точкой (своя группа доходов)
function sourceCat(src) { const code = !src ? "" : src.includes(".") ? src : `income.${src}`; return code && catByCode(code) ? code : "income.other"; }

// ------------------------------------------------------------------ календарь
const CAL_COLORS = { income: "var(--pos)", obligation: "var(--neg)", promise: "var(--accent)", purchase: "var(--warn)", limit: "var(--warn)" };
const CAL_EMOJI = { income: "coins", obligation: "repeat", promise: "handCoins", purchase: "bag" };
export async function mountCalendar(el, params, ctx) {
  let month = monthFrom(params, thisMonth(), { max: addMonths(thisMonth(), 24) }); // T6-R5
  let data = null, err = null, sel = null;
  async function load() {
    data = null; err = null; draw();
    const last = new Date(Number(month.slice(0, 4)), Number(month.slice(5)), 0).getDate();
    try { data = await apiGet("calendar", { from: `${month}-01`, to: `${month}-${last}` }); if (data.date_from.slice(0, 7) !== month) data = { ...data, items: [], other: true }; }
    catch (e) { err = e; }
    draw();
  }
  function view() {
    const head = topbar({ title: "Календарь", back: true });
    const y = Number(month.slice(0, 4)), m = Number(month.slice(5)) - 1;
    const first = new Date(y, m, 1), lastD = new Date(y, m + 1, 0).getDate();
    const shift = (first.getDay() + 6) % 7;
    const items = data?.items || [];
    const onDay = d => items.filter(it => { const a = it.date, b = it.date_to || it.date; return d >= a && d <= b && (it.date_to ? it.date_to !== it.date : true); });
    const starts = d => items.filter(it => it.date === d && (!it.date_to || daySpan(it) < 20));
    const cells = [];
    for (let i = 0; i < shift; i++) cells.push(html`<div class="d out"></div>`);
    for (let d = 1; d <= lastD; d++) {
      const ds = `${month}-${String(d).padStart(2, "0")}`;
      const its = onDay(ds).filter(it => daySpan(it) < 20);
      const dots = [...new Set(its.map(it => it.kind))];
      cells.push(html`<button class="d ${ds === todayStr() ? "today" : ""} ${sel === ds ? "sel" : ""} ${its.some(it => it.kind === "income") ? "win" : ""}" data-day="${ds}">${d}<span class="dots">${dots.map(k => html`<i style="background:${CAL_COLORS[k] || "var(--text-3)"}"></i>`)}</span></button>`);
    }
    const list = sel ? onDay(sel) : items;
    return html`${head}<div class="screen">
      <div class="month-nav"><button class="icon-btn" data-act="prev">${ico("chevL")}</button><div class="m">${fmtMonth(month)}</div><button class="icon-btn" data-act="next">${ico("chevR")}</button></div>
      <div class="card"><div class="cal">${["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"].map(w => html`<div class="wd">${w}</div>`)}${cells}</div>
        <div class="legend" style="margin-top:10px"><span><i style="background:var(--pos)"></i>доходы</span><span><i style="background:var(--neg)"></i>платежи</span><span><i style="background:var(--accent)"></i>обещания</span><span><i style="background:var(--warn)"></i>покупки</span></div></div>
      ${err ? empty({ emoji: "📡", title: "Не загрузилось", text: err.message }) : !data ? skeletonRows(4) : data.other ? html`<div class="card">${empty({ emoji: "🗓️", title: "Событий нет", text: "Календарь заполняется на текущий месяц." })}</div>` : html`
      <div class="sec-title"><span>${sel ? fmtDate(sel) : "Весь месяц"}</span>${sel ? html`<button class="link-btn" data-act="all">весь месяц</button>` : ""}</div>
      ${list.length ? html`<div class="card list">${list.map(it => row({
        lead: html`<span class="cal-kind" style="background:color-mix(in srgb, ${CAL_COLORS[it.kind]} 14%, transparent)">${glyph(CAL_EMOJI[it.kind] || "dot")}</span>`,
        title: it.title, sub: `${it.date_to && it.date_to !== it.date ? fmtWindow(it.date, it.date_to) : fmtDate(it.date)} · ${({ expected: "ждём", received: "пришло", paid: "оплачено", due: "к оплате", open: "обещано", overdue: "просрочено", planned: "в плане" })[it.status] || it.status}`,
        side: it.amount != null ? html`${amt((it.kind === "income" || it.kind === "promise" ? 1 : -1) * it.amount, { cur: it.currency })}${it.currency === "USD" ? html`<div class="row-sub">${money(it.amount_kgs, { round: true })}</div>` : ""}` : html`<span class="badge warn">сумма?</span>`,
        act: "it", attrs: `data-e="${it.ref.entity}" data-id="${it.ref.id}"`,
      }))}</div>` : html`<div class="card">${empty({ emoji: "☕", title: "В этот день ничего", text: "Свободный день." })}</div>`}`}
    </div>`;
  }
  const daySpan = it => (it.date_to ? (new Date(it.date_to) - new Date(it.date)) / 86400000 : 0);
  function draw() { render(el, view()); }
  on(el, "click", "[data-day]", b => { sel = sel === b.dataset.day ? null : b.dataset.day; tg.haptic("select"); draw(); });
  on(el, "click", "[data-act]", b => {
    const a = b.dataset.act;
    if (a === "prev") { month = addMonths(month, -1); sel = null; ctx.setParams?.({ month }); load(); }
    if (a === "next") { month = addMonths(month, 1); sel = null; ctx.setParams?.({ month }); load(); }
    if (a === "all") { sel = null; draw(); }
    if (a === "it") {
      const e = b.dataset.e;
      if (e === "promise") apiGet("promises", { status: "open" }).then(r => { const p = r.items.find(x => x.id === Number(b.dataset.id)); if (p) ctx.go(`#/person/${p.person_id}`); });
      else ctx.go("#/plan");
    }
  });
  load();
}

// ------------------------------------------------------------------ лимиты
export async function mountLimits(el, params, ctx) {
  const month = thisMonth();
  let limits = null, rep = null, err = null;
  async function load() {
    try {
      const [l, r] = await Promise.all([apiGet("limits"), apiGet("reports/month", { month }).catch(() => null)]);
      limits = [...l.items, ...newEntities("limit")].map(x => applyEntity("limit", x)).filter(x => !x._deleted);
      rep = r && r.month === month ? r : null;
    } catch (e) { err = e; }
    draw();
  }
  const spentOf = l => {
    if (!rep) return 0;
    if (l.scope === "group") return rep.groups.find(g => g.code === l.code)?.total || 0;
    return rep.groups.flatMap(g => g.categories).find(c => c.code === l.code)?.total || 0;
  };
  function view() {
    const head = topbar({ title: "Лимиты", back: true, actions: html`<button class="icon-btn" data-act="add" aria-label="Добавить">${ico("plus")}</button>` });
    if (err) return html`${head}<div class="screen">${empty({ emoji: "📡", title: "Не загрузилось", text: err.message })}</div>`;
    if (!limits) return html`${head}<div class="screen">${skeletonRows(3)}</div>`;
    return html`${head}<div class="screen">
      <div class="note info">${ico("info", { size: 18 })}<span>Лимиты мягкие: запись никогда не блокируется, просто придёт предупреждение — при записи и в подсказках.</span></div>
      ${limits.length ? html`<div class="card form-grid">${limits.map(l => {
        const sp = spentOf(l), p = Math.round(sp / l.amount * 100), stt = p >= 100 ? "over" : p >= l.warn_pct ? "warn" : "ok";
        const code = l.scope === "group" ? S.meta.groups.find(g => g.code === l.code)?.categories[0]?.code : l.code;
        return html`<div data-act="edit" data-id="${l.id}" role="button">
          <div class="card-head" style="margin:0 0 6px"><span>${catEmoji(code)} <b>${l.name}</b> <span class="muted" style="font-size:13px">${l.month ? fmtMonth(l.month) : "каждый месяц"} · предупредить с ${l.warn_pct}%</span></span></div>
          ${bar(p, { state: stt })}
          <div class="card-head" style="margin:6px 0 0;font-size:13.5px"><span class="${stt === "over" ? "neg" : "dim"}">${stt === "over" ? `сверх на ${money(sp - l.amount, { round: true })}` : `осталось ${money(l.amount - sp, { round: true })}`}</span><span class="amt">${fmtNum(sp, { decimals: 0 })} <small>/ ${fmtNum(l.amount, { decimals: 0 })}</small></span></div>
        </div>`;
      })}</div>` : html`<div class="card">${empty({ emoji: "🎯", title: "Лимитов нет", text: "Например: Еда — 30 000 в месяц.", action: html`<button class="btn btn-primary" data-act="add">Добавить лимит</button>` })}</div>`}
      <p class="muted" style="font-size:12.5px;text-align:center">Потрачено — за ${fmtMonth(month).toLowerCase()}${rep ? "" : " (данных пока нет)"}.</p>
    </div>`;
  }
  function draw() { render(el, view()); }
  on(el, "click", "[data-act]", b => {
    if (b.dataset.act === "add") limitSheet(null);
    if (b.dataset.act === "edit") limitSheet(limits.find(l => String(l.id) === b.dataset.id));
  });
  function limitSheet(l) {
    const isNew = !l;
    const st = { scope: l?.scope || "group", group: l?.group_id || S.meta.groups[0].id, cat: l?.category_id || null };
    const s = openSheet({ title: isNew ? "Новый лимит" : `Лимит: ${l.name}`, body: () => v() });
    function v() {
      return html`${seg("scope", [{ value: "group", label: "На группу" }, { value: "category", label: "На категорию" }], st.scope)}
        ${st.scope === "group" ? html`<div class="chips wrap">${S.meta.groups.filter(g => g.kind === "expense").map(g => chip(g.name, { on: st.group === g.id, act: "g", val: g.id, emoji: catEmoji(g.categories[0]?.code) }))}</div>`
          : html`<button class="pick" data-act="cat">${ico("grid", { size: 20 })}<span class="pick-main"><small>Категория</small>${S.cat.get(st.cat)?.name || "выбрать"}</span>${ico("chevR", { size: 18 })}</button>`}
        <label class="field"><span class="field-label">Сумма в месяц, сом</span><input class="input input-lg" name="amount" inputmode="decimal" value="${l ? toInput(l.amount) : ""}"></label>
        <label class="field"><span class="field-label">Предупредить с, %</span><input class="input" name="warn" inputmode="numeric" value="${l?.warn_pct || 80}"></label>
        <button class="btn btn-primary btn-lg btn-block" data-ok>Сохранить</button>
        ${!isNew ? html`<button class="btn btn-danger-soft btn-block" data-del>Удалить лимит</button>` : ""}`;
    }
    const sync = () => { st.amount = s.body.querySelector("[name=amount]")?.value; st.warn = s.body.querySelector("[name=warn]")?.value; };
    on(s.body, "click", "[data-seg] .seg-btn", b => { sync(); st.scope = b.dataset.val; s.render(v()); });
    on(s.body, "click", "[data-act=g]", b => { st.group = Number(b.dataset.val); s.body.querySelectorAll("[data-act=g]").forEach(x => x.classList.toggle("on", x === b)); });
    on(s.body, "click", "[data-act=cat]", async () => { sync(); const id = await pickCategory({ selected: st.cat }); if (id) { st.cat = id; s.render(v()); } });
    on(s.body, "click", "[data-ok]", async () => {
      sync();
      const amount = parseAmount(st.amount);
      if (!amount) return toast("Впиши сумму", { kind: "err" });
      const body = { group_id: st.scope === "group" ? st.group : null, category_id: st.scope === "category" ? st.cat : null, month: null, amount, warn_pct: Number(st.warn) || 80 };
      const g = st.scope === "group" ? S.meta.groups.find(x => x.id === st.group) : null, c = S.cat.get(st.cat);
      const view = { scope: st.scope, code: g?.code || c?.code, name: g?.name || c?.name, ...body };
      if (isNew) await entityCreate("limit", "limits", body, view, { label: "лимит", clientId: false });
      else await entityPatch("limit", l.id, view, { method: "PATCH", path: `limits/${l.id}`, body });
      toast("Сохранил"); s.close(); load();
    });
    on(s.body, "click", "[data-del]", async () => {
      await entityPatch("limit", l.id, { _deleted: true }, { method: "DELETE", path: `limits/${l.id}`, body: null, label: "удалить лимит" });
      s.close(); load();
    });
  }
  const off = onChange(() => limits && load());
  load();
  return off;
}
