// Лента (contract.md §1.1): операции по дням, шапка дня — сумма расходов. Фильтры: месяц, тип, группа/категория,
// счёт, человек, поиск, «только непонятные». Тап → карточка. Свайп влево — удалить, вправо — сменить категорию.
import { html, raw, render, ico, amt, chip, toggle, openSheet, toast, on, $, $$, empty, skeletonRows, seg, bar, catIco, avatar } from "../ui.js";
import { money, fmtMonth, fmtDay, fmtDate, addMonths, thisMonth, plural } from "../format.js";
import { S, applyOps, onChange, accounts, deleteOp, restoreOp, patchOp, allPeople, accShort } from "../store.js";
import { apiGet } from "../api.js";
import { opsOfMonth, placeOf, breakdown } from "../breakdown.js";
import { spark, kfmt } from "../charts.js";
import { topbar, monthFrom, opRow, opSheet, pickCategory, opTitle, collapseTransfers, transferSheet } from "./common.js";
import { TYPE_VIEW, catEmoji, groupColor } from "../cats.js";
import { tg } from "../tg.js";

const PAGE = 80;
// T2-11: от миллиона сом в плитке — «130 млн», полная сумма в подсказке (как в «Месяце»)
const tileSum = n => (Math.abs(n) >= 1e8 ? html`<span title="${money(n, { round: true })}">${kfmt(n)}</span>` : money(n, { round: true }));
let monthsRange = null;
async function range() {
  if (monthsRange) return monthsRange;
  try { const r = await apiGet("reports/months"); monthsRange = r.items.map(x => x.month); } catch { monthsRange = []; }
  if (!monthsRange.includes(thisMonth())) monthsRange.push(thisMonth());
  monthsRange.sort();
  return monthsRange;
}

export async function mount(el, params, ctx) {
  const panel = !!ctx.panel;
  const st = {
    month: monthFrom(params, thisMonth()), q: params.q || "", types: params.type ? params.type.split(",") : [], group: params.group || null,
    category: params.category ? Number(params.category) : null, account: params.account ? Number(params.account) : null,
    person: params.person ? Number(params.person) : null, review: params.status === "review", deleted: false, all: params.all === "1", shown: PAGE,
    view: ["cat", "place", "person"].includes(params.view) ? params.view : "all",
    day: /^\d{4}-\d{2}-\d{2}$/.test(params.day || "") ? params.day : null, // тап по дню на графике (отзыв №22) // вкладки-группировки (отзыв №20)
  };
  let bd = null, bdKey = ""; // ряды по 6 месяцам для мини-графиков (только для вкладок-группировок)
  const months = await range();
  let ops = [], loading = true, err = null;

  async function load({ silent = false } = {}) {
    if (!silent) { loading = true; err = null; draw(); }
    try {
      const list = st.all ? months : [st.month];
      const res = await Promise.all(list.map(m => opsOfMonth(m))); // все страницы, не первые 100
      ops = res.flatMap((items, i) => applyOps(items, { month: list[i] }));
      ops.sort((a, b) => (a.ts < b.ts ? 1 : -1));
    } catch (e) { err = e; }
    loading = false; draw();
  }
  const filtersOn = () => st.types.length + (st.day ? 1 : 0) + (st.group ? 1 : 0) + (st.category ? 1 : 0) + (st.account ? 1 : 0) + (st.person ? 1 : 0) + (st.review ? 1 : 0) + (st.deleted ? 1 : 0);
  function filtered() {
    const q = st.q.trim().toLowerCase();
    const num = q.replace(/\s/g, "").replace(",", ".");
    return ops.filter(o => {
      if (o.deleted_at && !st.deleted) return false;
      if (st.types.length && !st.types.includes(o.type)) return false;
      if (st.group && o.group_code !== st.group) return false;
      if (st.category && o.category_id !== st.category) return false;
      if (st.account && o.account_id !== st.account) return false;
      if (st.person && o.person_id !== st.person) return false;
      if (st.day && o.day !== st.day) return false;
      if (st.review && o.status !== "review") return false;
      if (q) {
        const hay = `${o.merchant || ""} ${o.comment || ""} ${o.person_name || ""} ${o.category_name || ""} ${TYPE_VIEW[o.type]?.short || ""}`.toLowerCase();
        const amtHit = /^\d+([.]\d+)?$/.test(num) && String(Math.abs(o.amount) / 100).startsWith(num);
        if (!hay.includes(q) && !amtHit) return false;
      }
      return true;
    });
  }

  const VIEWS = [{ k: "all", label: "Все" }, { k: "cat", label: "Категории" }, { k: "place", label: "Места" }, { k: "person", label: "Люди" }];
  const KEY = {
    cat: o => (o.category_code ? { key: o.category_code, name: o.category_name, code: o.category_code, group_code: o.group_code } : null),
    place: o => { const p = placeOf(o); return p && { ...p, code: o.category_code, group_code: o.group_code }; },
    person: o => (o.person_id ? { key: String(o.person_id), name: o.person_name, person_id: o.person_id } : null),
  };
  /** Итоги вкладки по расходам периода (с учётом фильтров и поиска) + мини-график по 6 месяцам. */
  function grouped(list) {
    const exp = list.filter(o => o.type === "expense" && !o.deleted_at);
    const map = new Map();
    let total = 0, rest = 0;
    exp.forEach(o => {
      const v = -o.amount_kgs; total += v;
      const k = KEY[st.view](o);
      if (!k) { rest += v; return; }
      const e = map.get(k.key) || { ...k, total: 0, count: 0, last: null };
      e.total += v; if (v > 0) e.count++; if (!e.last || o.day > e.last) e.last = o.day;
      map.set(k.key, e);
    });
    const items = [...map.values()].filter(x => x.total).sort((a, b) => b.total - a.total);
    ensureSeries();
    const ser = x => {
      if (st.all) return months.map(m => exp.filter(o => o.month === m && KEY[st.view](o)?.key === x.key).reduce((s, o) => s - o.amount_kgs, 0));
      const src = !bd ? null : st.view === "cat" ? bd.categories : st.view === "place" ? bd.places : bd.people;
      return src?.find(y => (y.key ?? y.code) === x.key)?.series || null;
    };
    const kind = { cat: "category", place: "place", person: "person" }[st.view];
    const times = n => `${n}\u00A0${plural(n, "раз", "раза", "раз")}`;
    if (!items.length) return empty({ emoji: "🔍", title: "Нет расходов", text: st.view === "person" ? "Трат на людей за этот период нет." : "За этот период расходов нет." });
    return html`<div class="card list flush">${items.map(x => {
      const href = `#/stats?${new URLSearchParams({ [{ category: "c", place: "p", person: "person" }[kind]]: x.key, ...(st.all ? {} : { month: st.month }) })}`;
      const lead = st.view === "person" ? avatar(x.name || "?", allPeople().find(p => p.id === x.person_id)?.photo_url, { size: 38 }) : catIco(x.code, x.group_code, { size: 38 });
      const s = ser(x);
      return html`<a class="row stats-row" href="${href}">
        <div class="row-lead">${lead}</div>
        <div class="row-main"><div class="row-title">${x.name || "—"}</div>
          <div class="row-sub">${times(x.count)}${x.count ? ` · чек ${money(Math.round(x.total / x.count), { round: true })}` : ""}${x.last ? ` · ${fmtDate(x.last)}` : ""}</div>
          ${bar((100 * x.total) / (items[0].total || 1), { color: groupColor(x.group_code) })}</div>
        ${s ? html`<div class="row-spark">${raw(spark(s, { color: groupColor(x.group_code, "var(--accent)"), months: st.all ? months : bd?.months }))}</div>` : ""}
        <div class="row-side">${amt(x.total, { sign: false, color: false, round: true })}<div class="row-sub">${total ? Math.round((100 * x.total) / total) : 0}%</div></div></a>`;
    })}</div>
    ${rest > 0 ? html`<p class="muted feed-rest">Без ${st.view === "place" ? "места (переводы людям, комиссии)" : st.view === "person" ? "человека" : "категории"}: ${money(rest, { round: true })}</p>` : ""}
    <p class="muted" style="text-align:center;font-size:12.5px;padding:4px 8px 8px">Мини-график — 6 месяцев, справа текущий. Тап — разбивка: по месяцам, дням, когда тратишь.</p>`;
  }
  function ensureSeries() {
    if (st.all) return;
    const key = st.month;
    if (bdKey === key) return;
    bdKey = key; bd = null;
    breakdown(null, { month: st.month, n: 6 }).then(r => { if (bdKey === key) { bd = r; draw(); } }).catch(() => {});
  }

  function view() {
    const list = filtered();
    const exp = list.filter(o => o.type === "expense").reduce((s, o) => s + o.amount_kgs, 0);
    const inc = list.filter(o => o.type === "income").reduce((s, o) => s + o.amount_kgs, 0);
    // перевод между своими — одной строкой (обе ноги + комиссия мелко); суммы дня считаем по всем строкам
    const shown = collapseTransfers(list, ops).slice(0, st.shown);
    const days = [];
    shown.forEach(o => { const d = days[days.length - 1]; if (d && d.day === o.day) d.ops.push(o); else days.push({ day: o.day, ops: [o] }); });
    const daySum = d => list.filter(o => o.day === d && o.type === "expense").reduce((s, o) => s + o.amount_kgs, 0);
    const mi = months.indexOf(st.month);
    const chips = [];
    if (st.day) chips.push(chip(fmtDay(st.day), { on: true, act: "rm", val: "day", cls: "accent" }));
    st.types.forEach(t => chips.push(chip(TYPE_VIEW[t].short, { on: true, act: "rm", val: "type:" + t, cls: "accent" })));
    if (st.group) chips.push(chip(S.meta.groups.find(g => g.code === st.group)?.name, { on: true, act: "rm", val: "group", cls: "accent" }));
    if (st.category) chips.push(chip(S.cat.get(st.category)?.name, { on: true, act: "rm", val: "category", cls: "accent" }));
    if (st.account) chips.push(chip(accShort(st.account), { on: true, act: "rm", val: "account", cls: "accent" }));
    if (st.person) chips.push(chip(allPeople().find(p => p.id === st.person)?.display_name, { on: true, act: "rm", val: "person", cls: "accent" }));
    if (st.review) chips.push(chip("непонятные", { on: true, act: "rm", val: "review", cls: "accent" }));
    if (st.deleted) chips.push(chip("с удалёнными", { on: true, act: "rm", val: "deleted", cls: "accent" }));
    return html`
      ${panel ? "" : topbar({ title: "Лента", actions: html`<button class="icon-btn" data-act="filters" aria-label="Фильтры">${ico("filter")}${filtersOn() ? html`<span class="dot" style="background:var(--accent)"></span>` : ""}</button>` })}
      <div class="screen tight">
        ${panel ? html`<div class="panel-head"><b>Лента · ${fmtMonth(st.month)}</b><a class="link-btn" href="#/feed">Вся лента</a></div>` : html`
        <div class="feed-tools">
          <div class="month-nav">
            <button class="icon-btn" data-act="prev" ${mi <= 0 || st.all ? raw("disabled") : ""} aria-label="Раньше">${ico("chevL")}</button>
            <button class="m" data-act="all">${st.all ? "Все месяцы" : fmtMonth(st.month)} ${ico("chevD", { size: 16 })}</button>
            <button class="icon-btn" data-act="next" ${mi >= months.length - 1 || st.all ? raw("disabled") : ""} aria-label="Позже">${ico("chevR")}</button>
          </div>
          <div class="search">${ico("search", { size: 18 })}<input class="input" data-q placeholder="Поиск: кофе, Бакыт, 350…" value="${st.q}" autocomplete="off" enterkeyhint="search"></div>
          ${chips.length ? html`<div class="chips">${chips}${chip("сбросить", { act: "reset", cls: "dashed" })}</div>` : ""}
        </div>
        <div class="feed-sum">
          <div class="stat"><div class="k">Расходы</div><div class="v">${tileSum(-exp)}</div></div>
          <div class="stat"><div class="k">Доход</div><div class="v pos">${tileSum(inc)}</div></div>
          <div class="stat"><div class="k">Операций</div><div class="v">${list.length}</div></div>
        </div>
        <div class="seg feed-views" role="tablist">${VIEWS.map(v => html`<button type="button" class="seg-btn ${st.view === v.k ? "on" : ""}" data-act="view" data-val="${v.k}" role="tab" aria-selected="${st.view === v.k}">${v.label}</button>`)}</div>`}
        ${!loading && !err && st.view !== "all" && !panel ? grouped(list) : loading ? skeletonRows(8) : err ? empty({ emoji: "📡", title: "Не загрузилось", text: err.message, action: html`<button class="btn btn-primary" data-act="reload">Повторить</button>` })
          : !list.length ? empty({ emoji: st.q || filtersOn() ? "🔍" : "🗒️", title: st.q || filtersOn() ? "Ничего не нашлось" : "Пока пусто", text: st.q || filtersOn() ? "Попробуй другой запрос или сбрось фильтры." : "Записи этого месяца появятся здесь." })
          : html`${days.map(d => html`<div class="day-head"><span>${fmtDay(d.day)}</span><span class="amt">${daySum(d.day) ? money(daySum(d.day)) : ""}</span></div>
              <div class="card list flush">${d.ops.map(o => html`<div class="swipe-wrap"><div class="swipe-bg"><span class="l">${ico("grid", { size: 18 })} Категория</span><span class="l">Удалить ${ico("trash", { size: 18 })}</span></div>${opRow(o)}</div>`)}</div>`)}
            ${list.length > st.shown ? html`<button class="btn btn-soft load-more" data-act="more">Показать ещё ${Math.min(PAGE, list.length - st.shown)}</button>` : ""}
            ${!panel ? html`<p class="muted" style="text-align:center;font-size:12.5px;padding:8px">Свайп влево — удалить, вправо — категория</p>` : ""}`}
      </div>`;
  }
  function syncUrl() {
    if (panel || !ctx.setParams) return;
    ctx.setParams({ month: st.all ? null : st.month, all: st.all ? 1 : null, q: st.q, type: st.types.join(","), group: st.group, category: st.category,
      account: st.account, person: st.person, status: st.review ? "review" : null, view: st.view === "all" ? null : st.view, day: st.day });
  }
  function draw() {
    syncUrl();
    const focus = document.activeElement?.matches?.("[data-q]");
    const pos = focus ? document.activeElement.selectionStart : 0;
    render(el, view());
    if (focus) { const i = $("[data-q]", el); i.focus(); i.setSelectionRange(pos, pos); }
  }

  on(el, "input", "[data-q]", i => { st.q = i.value; st.shown = PAGE; clearTimeout(st.t); st.t = setTimeout(draw, 120); });
  on(el, "click", "[data-act]", async b => {
    const a = b.dataset.act;
    if (a === "prev") { st.month = addMonths(st.month, -1); st.day = null; st.shown = PAGE; load(); }
    if (a === "next") { st.month = addMonths(st.month, 1); st.day = null; st.shown = PAGE; load(); }
    if (a === "all") monthSheet();
    if (a === "more") { st.shown += PAGE; draw(); }
    if (a === "view") { st.view = b.dataset.val; tg.haptic("select"); draw(); }
    if (a === "reload") load();
    if (a === "filters") filterSheet();
    if (a === "reset") { Object.assign(st, { day: null, types: [], group: null, category: null, account: null, person: null, review: false, deleted: false }); draw(); }
    if (a === "rm") {
      const [k, v] = b.dataset.val.split(":");
      if (k === "type") st.types = st.types.filter(t => t !== v); else st[k] = k === "review" || k === "deleted" ? false : null;
      draw();
    }
    if (a === "op") {
      if (b.dataset.swiped) { delete b.dataset.swiped; return; }
      const op = ops.find(o => String(o.id) === b.dataset.id || (b.dataset.cid && o.client_id === b.dataset.cid));
      if (op) opSheet(op, { onChanged: () => load({ silent: true }) });
    }
    if (a === "xfer") {
      if (b.dataset.swiped) { delete b.dataset.swiped; return; }
      const x = collapseTransfers(ops, ops).find(o => o._xfer && (String(o.id) === b.dataset.id || o.client_id === b.dataset.cid));
      if (x) transferSheet(x, { onChanged: () => load({ silent: true }) });
    }
  });

  function monthSheet() {
    const s = openSheet({ roOk: true,
      title: "Месяц",
      body: html`<div class="chips wrap">${chip("Все месяцы", { on: st.all, act: "m", val: "all" })}${[...months].reverse().map(m => chip(fmtMonth(m), { on: !st.all && m === st.month, act: "m", val: m }))}</div>`,
    });
    on(s.body, "click", "[data-act=m]", b => { if (b.dataset.val === "all") st.all = true; else { st.all = false; st.month = b.dataset.val; } st.shown = PAGE; s.close(); load(); });
  }

  function filterSheet() {
    const tmp = { ...st, types: [...st.types] };
    const s = openSheet({ roOk: true, title: "Фильтры", full: true, body: () => fview(), footer: html`<button class="btn btn-lg" data-f="reset">Сбросить</button><button class="btn btn-lg btn-primary" data-f="ok">Показать</button>` });
    function fview() {
      const ppl = allPeople().filter(p => ops.some(o => o.person_id === p.id));
      return html`
        <div class="field"><span class="field-label">Тип</span><div class="chips wrap">${Object.keys(TYPE_VIEW).map(t => chip(TYPE_VIEW[t].short, { on: tmp.types.includes(t), act: "ft", val: t, emoji: TYPE_VIEW[t].emoji }))}</div></div>
        <div class="field"><span class="field-label">Группа</span><div class="chips wrap">${S.meta.groups.map(g => chip(g.name, { on: tmp.group === g.code, act: "fg", val: g.code, emoji: catEmoji(g.categories[0]?.code) }))}</div></div>
        <div class="field"><span class="field-label">Категория</span><button class="pick" data-f="cat">${ico("grid", { size: 20 })}<span class="pick-main">${tmp.category ? S.cat.get(tmp.category)?.name : "любая"}</span>${ico("chevR", { size: 18 })}</button></div>
        <div class="field"><span class="field-label">Счёт</span><div class="chips wrap">${accounts().map(a => chip(accShort(a), { on: tmp.account === a.id, act: "fa", val: a.id }))}</div></div>
        ${ppl.length ? html`<div class="field"><span class="field-label">Человек</span><div class="chips wrap">${ppl.map(p => chip(p.display_name, { on: tmp.person === p.id, act: "fp", val: p.id }))}</div></div>` : ""}
        ${toggle("review", tmp.review, { label: "Только непонятные", sub: "операции с вопросом после импорта" })}
        ${toggle("deleted", tmp.deleted, { label: "Показывать удалённые", sub: "чтобы восстановить" })}`;
    }
    const redraw = () => s.render(fview());
    on(s.body, "click", "[data-act]", b => {
      const a = b.dataset.act, v = b.dataset.val;
      if (a === "ft") tmp.types = tmp.types.includes(v) ? tmp.types.filter(x => x !== v) : [...tmp.types, v];
      if (a === "fg") { tmp.group = tmp.group === v ? null : v; tmp.category = null; }
      if (a === "fa") tmp.account = tmp.account === Number(v) ? null : Number(v);
      if (a === "fp") tmp.person = tmp.person === Number(v) ? null : Number(v);
      redraw();
    });
    on(s.body, "change", "input[type=checkbox]", i => { tmp[i.name] = i.checked; });
    on(s.body, "click", "[data-f=cat]", async () => { const id = await pickCategory({ selected: tmp.category }); if (id) { tmp.category = id; tmp.group = null; redraw(); } });
    on(s.el, "click", "[data-f=reset]", () => { Object.assign(tmp, { types: [], group: null, category: null, account: null, person: null, review: false, deleted: false }); redraw(); });
    on(s.el, "click", "[data-f=ok]", () => { Object.assign(st, tmp, { shown: PAGE }); s.close(); draw(); });
  }

  // ---------------------------------------------------------------- свайпы
  let sw = null;
  el.addEventListener("pointerdown", e => {
    const r = e.target.closest(".row.swipe");
    if (!r || panel || e.button > 0) return;
    if (document.documentElement.classList.contains("ro")) return; // режим просмотра: свайп «удалить / категория» — запись
    sw = { r, x0: e.clientX, y0: e.clientY, dx: 0, active: false, bg: r.parentElement.querySelector(".swipe-bg") };
  });
  el.addEventListener("pointermove", e => {
    if (!sw) return;
    const dx = e.clientX - sw.x0, dy = e.clientY - sw.y0;
    if (!sw.active) { if (Math.abs(dx) > 12 && Math.abs(dx) > Math.abs(dy) * 1.5) { sw.active = true; sw.r.style.transition = "none"; try { sw.r.setPointerCapture(e.pointerId); } catch {} } else if (Math.abs(dy) > 10) { sw = null; return; } else return; }
    sw.dx = Math.max(-140, Math.min(140, dx));
    sw.r.style.transform = `translateX(${sw.dx}px)`;
    sw.bg.className = "swipe-bg " + (sw.dx < 0 ? "del" : "cat");
    sw.bg.querySelectorAll(".l")[0].style.visibility = sw.dx > 0 ? "visible" : "hidden";
    sw.bg.querySelectorAll(".l")[1].style.visibility = sw.dx < 0 ? "visible" : "hidden";
  });
  const end = async () => {
    if (!sw) return;
    const { r, dx, active } = sw; sw = null;
    r.style.transition = ""; r.style.transform = "";
    if (!active) return;
    r.dataset.swiped = "1"; setTimeout(() => delete r.dataset.swiped, 400);
    const op = ops.find(o => String(o.id) === r.dataset.id || (r.dataset.cid && o.client_id === r.dataset.cid));
    if (!op) return;
    if (dx < -90 && !op.deleted_at) {
      tg.haptic("warning");
      await deleteOp(op);
      toast(`Удалил · ${opTitle(op)}`, { action: "Вернуть", timeout: 5000, onAction: async () => { await restoreOp(op); load({ silent: true }); } });
      load({ silent: true });
    } else if (dx > 90 && !op.transfer_group) {
      tg.haptic("select");
      const id = await pickCategory({ kind: op.type === "income" ? "income" : "expense", selected: op.category_id, title: `Категория · ${opTitle(op)}` });
      if (id && id !== op.category_id) {
        const patch = { category_id: id };
        if (op.type !== "expense" && op.type !== "income") patch.type = S.catGroup.get(id).kind === "income" ? "income" : "expense";
        if (op.status === "review") patch.status = "ok";
        await patchOp(op, patch);
        toast(`${S.cat.get(id).name}${op.source === "import" ? " · запомню на будущее" : ""}`);
        load({ silent: true });
      }
    }
  };
  el.addEventListener("pointerup", end);
  el.addEventListener("pointercancel", end);

  const off = onChange(() => load({ silent: true }));
  load();
  return off;
}
