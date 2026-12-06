// Месяц (contract.md §1.1): доход, реальные расходы, отложил, дал/вернули; кольцо по группам → категории;
// столбики «доход против расходов» по месяцам; линия по дням; топ-10 мест; лимиты; строка «нетто близкого человека»;
// сравнение с прошлым месяцем.
import { html, raw, render, ico, amt, bar, badge, on, $, empty, skeletonHero, skeletonRows, sectionTitle } from "../ui.js";
import { money, fmtMonth, fmtNum, addMonths, thisMonth, defaultMonth, pct, MONTHS_GEN, plural } from "../format.js";
import { S, hasFeature, onStale } from "../store.js";
import { apiGet } from "../api.js";
import { topbar, dropParam } from "./common.js";
import { donut, barsIncomeExpense, lineDaily, kfmt } from "../charts.js";

// Q идея 7: от миллиона в плитке — «2,6 млн», полная сумма — в подсказке (title)
const big = n => Math.abs(n) >= 1e8 ? html`<span title="${fmtNum(n, { decimals: 0 })} сом">${kfmt(n)}</span>` : fmtNum(n, { decimals: 0 });
import { groupColor, catEmoji, GROUP_EMOJI } from "../cats.js";
import { catIco } from "../ui.js";
import { tg } from "../tg.js";
import { loadGroupPlan, groupPlanCard, groupPlanSheet } from "../groupplan.js";
import { placeOf, breakdown } from "../breakdown.js";

// доход на счетах в $ (крипто) — поле ядра on_crypto; старое имя поля берём как «любое on_*, кроме on_accounts»
const onUsd = inc => inc?.on_crypto ?? Object.entries(inc || {}).find(([k]) => k.startsWith("on_") && k !== "on_accounts")?.[1] ?? 0;
export async function mount(el, params, ctx) {
  let months = [];
  try { months = (await apiGet("reports/months")).items; } catch {}
  const ms = months.map(m => m.month);
  // по умолчанию — текущий месяц по Бишкеку (или последний полный — настройка «Месяц открывать»); текущий есть в
  // навигации, даже если записей в нём ещё нет
  const cur = thisMonth();
  if (!ms.includes(cur)) ms.push(cur);
  ms.sort();
  let month = params.month && ms.includes(params.month) ? params.month : defaultMonth();
  if (!ms.includes(month)) month = cur;
  if (params.month && params.month !== month) dropParam("month"); // T6-7: месяца нет в данных — адрес не врёт
  const st = { sel: null, open: new Set() };
  let rep = null, prev = null, limits = [], err = null, tops = null, gp = null;

  // смена месяца — тихо: прежний экран стоит, пока не пришёл новый; графики и числа перетекают (отзыв №22)
  let seq = 0;
  async function load({ silent = false } = {}) {
    const my = ++seq;
    if (!silent) { rep = null; err = null; draw(); }
    try {
      const [r, p, l] = await Promise.all([
        apiGet("reports/month", { month }),
        ms.includes(addMonths(month, -1)) ? apiGet("reports/month", { month: addMonths(month, -1) }).catch(() => null) : null,
        apiGet("limits").catch(() => ({ items: [] })),
      ]);
      if (my !== seq) return;
      rep = r; prev = p && p.month === addMonths(month, -1) ? p : null; limits = l.items || []; err = null;
      // места и люди месяца со сведёнными ключами ядра — топ ведёт в карточку места/человека (отзыв №20)
      tops = null;
      // бюджет по группам «план против факта» (волна 6); на ядре без него — null, карточки нет
      loadGroupPlan(month).then(g => { if (my === seq) { gp = g; draw(); } }).catch(() => {});
      if (hasFeature("breakdown")) breakdown(null, { month, n: 1 }).then(b => { if (rep?.month === month) { tops = [...b.places.map(x => ({ ...x, kind: "p" })), ...b.people.map(x => ({ ...x, kind: "person" }))].sort((x, y) => y.total - x.total).slice(0, 10); draw(); } }).catch(() => {});
    } catch (e) { if (my !== seq) return; err = e; }
    draw();
  }
  const delta = (now, before) => (before ? ((now - before) / Math.abs(before)) * 100 : null);
  function cmp(now, before, { goodDown = true } = {}) {
    const d = delta(now, before);
    if (d === null || !Number.isFinite(d)) return "";
    const up = d > 0;
    return html`<span class="cmp ${up === goodDown ? "up" : "down"}">${up ? "▲" : "▼"} ${pct(Math.abs(d))} к ${fmtMonth(addMonths(month, -1)).split(" ")[0].toLowerCase().replace(/ь$/, "ю").replace(/й$/, "ю").replace(/т$/, "ту")}</span>`;
  }

  function view() {
    const i = ms.indexOf(month);
    const head = html`${topbar({ title: "Месяц" })}<div class="screen">
      <div class="month-nav">
        <button class="icon-btn" data-act="prev" ${i <= 0 ? raw("disabled") : ""} aria-label="Раньше">${ico("chevL")}</button>
        <div class="m">${fmtMonth(month)}${rep && !rep.complete ? html` ${badge("идёт", "accent")}` : ""}</div>
        <button class="icon-btn" data-act="next" ${i >= ms.length - 1 ? raw("disabled") : ""} aria-label="Позже">${ico("chevR")}</button>
      </div>`;
    if (err) return html`${head}${empty({ emoji: "📡", title: "Не загрузилось", text: err.message, action: html`<button class="btn btn-primary" data-act="reload">Повторить</button>` })}</div>`;
    if (!rep) return html`${head}${skeletonHero()}${skeletonRows(5)}</div>`;
    const groups = rep.groups.filter(g => g.total > 0).sort((a, b) => b.total - a.total);
    const pg = new Map((prev?.groups || []).map(g => [g.code, g]));
    const sel = groups.find(g => g.code === st.sel);
    // кольцо: наведение/тап — сегмент выезжает, в центре сумма и название, подсказка с долей и сравнением; второй тап — разбивка группы
    const items = groups.map(g => ({ key: g.code, value: g.total, color: groupColor(g.code, g.color), name: g.name, share: g.share_pct,
      prev: pg.get(g.code)?.total ?? (prev ? 0 : null), avg: g.avg || null, href: `#/stats?g=${g.code}&month=${month}`,
      center: { k: g.name, v: fmtNum(g.total, { decimals: 0 }), s: `${String(g.share_pct).replace(".", ",")} %${g.avg ? ` · обычно ${fmtNum(g.avg, { decimals: 0 })}` : ""}` } }));
    const daily = rep.daily.map(d => ({ day: d.day, value: d.expense }));
    const avgDay = daily.length ? daily.reduce((s, d) => s + d.value, 0) / daily.length : 0;
    const rows = months.map(m => ({ month: m.month, income: m.income, expense: m.real_expenses }));
    const lim = limits.map(l => {
      const spent = l.scope === "group" ? (rep.groups.find(g => g.code === l.code)?.total || 0) : rep.groups.flatMap(g => g.categories).find(c => c.code === l.code)?.total || 0;
      const p = Math.round((spent / l.amount) * 100);
      return { ...l, spent, pct: p, state: p >= 100 ? "over" : p >= l.warn_pct ? "warn" : "ok" };
    });
    const topList = tops ? tops.map(t => ({ merchant: t.name, total: t.total, count: t.count, href: `#/stats?${t.kind}=${encodeURIComponent(t.key)}&month=${month}` }))
      : rep.top_merchants.map(t => ({ ...t, href: placeOf({ merchant: t.merchant }) ? `#/stats?p=${encodeURIComponent(placeOf({ merchant: t.merchant }).key)}&month=${month}` : `#/feed?month=${month}&q=${encodeURIComponent(t.merchant)}` }));
    // Q идея 4: «Без названия» — не место, а остаток; уводим вниз списка и приглушаем
    const isNoName = t => t.merchant === "Без названия";
    topList.sort((a, b) => isNoName(a) - isNoName(b));
    const top = Math.max(...topList.map(t => t.total), 1);
    // текущий месяц только начался — честно говорим, сколько записей, и даём перейти к прошлому
    const nOps = (rep.types || []).reduce((s2, t) => s2 + (t.count || 0), 0);
    const prevM = addMonths(month, -1);
    const early = month === thisMonth() && nOps < 15 && ms.includes(prevM) ? html`<div class="note info month-early">${ico("calendar", { size: 18 })}
      <span>В ${MONTHS_GEN[Number(month.slice(5)) - 1].replace(/я$/, "е").replace(/а$/, "е")} пока ${nOps} ${plural(nOps, "запись", "записи", "записей")} — итоги ещё неполные.</span>
      <button class="btn btn-sm" data-act="to-prev">К ${fmtMonth(prevM).split(" ")[0].toLowerCase().replace(/ь$/, "ю").replace(/й$/, "ю").replace(/т$/, "ту")}</button></div>` : "";
    return html`${head}
      ${early}
      <div class="two-col"><div>
      <div class="stats">
        <div class="stat"><div class="k">${ico("arrowDown", { size: 15 })} Доход</div><div class="v pos">${big(rep.income.total)} <small>сом</small></div>${cmp(rep.income.total, prev?.income?.total, { goodDown: false })}</div>
        <div class="stat"><div class="k">${ico("arrowUp", { size: 15 })} Расходы</div><div class="v">${big(rep.real_expenses)} <small>сом</small></div>${cmp(rep.real_expenses, prev?.real_expenses)}</div>
        <div class="stat"><div class="k">Дал в долг</div><div class="v">${big(rep.lent)} <small>сом</small></div><div class="d dim">вернули ${money(rep.returned, { round: true })}</div></div>
        <div class="stat"><div class="k">${rep.net >= 0 ? "Осталось" : "Ушло в минус"}</div><div class="v ${rep.net >= 0 ? "pos" : "neg"}">${big(Math.abs(rep.net))} <small>сом</small></div><div class="d dim">${rep.saved ? `отложил ${money(rep.saved, { round: true })}` : "доход − расходы − займы"}</div></div>
      </div>
      ${onUsd(rep.income) ? html`<div class="note">${ico("coins", { size: 18 })}<span>Из дохода ${money(onUsd(rep.income), { round: true })} — на счетах в $ (по курсу), ${money(rep.income.on_accounts, { round: true })} — на остальных.</span></div>` : ""}
      <!-- отдельной карточки «нетто близкого человека» больше нет (отзыв владельца №3): она видна группой в «Расходах по группам» -->
      ${rep.review_count ? html`<a class="note warn" href="#/feed?month=${month}&status=review">${ico("alert", { size: 18 })}<span>Непонятных операций: <b>${rep.review_count}</b> — разобрать</span></a>` : ""}

      <div class="card">
        <div class="card-head"><span class="card-title">Расходы по группам</span><span class="card-sub">наведи или тапни — подробнее</span></div>
        ${groups.length ? html`<div class="donut-wrap ${sel ? "has-sel" : ""}">${raw(donut(items))}
          <div class="donut-center">${sel ? html`<div class="k">${GROUP_EMOJI[sel.code] || ""} ${sel.name}</div><div class="v">${fmtNum(sel.total, { decimals: 0 })}</div><div class="s">${sel.share_pct}% · обычно ${fmtNum(sel.avg, { decimals: 0 })}</div>`
            : html`<div class="k">Всего</div><div class="v">${fmtNum(rep.real_expenses, { decimals: 0 })}</div><div class="s">${fmtMonth(month)}</div>`}</div></div>` : empty({ emoji: "🌱", title: "Расходов нет", text: "В этом месяце ещё ничего не потрачено." })}
      </div>
      ${groups.length ? html`<div class="card list flush">${groups.map(g => {
        const open = st.open.has(g.code) || st.sel === g.code;
        const pr = pg.get(g.code);
        const d = pr ? g.total - pr.total : null;
        return html`<div class="row grp-row" data-act="group" data-code="${g.code}" role="button">
            <div class="row-lead">${catIco(g.categories[0]?.code, g.code, { size: 40, emoji: GROUP_EMOJI[g.code] })}</div>
            <div class="row-main"><div class="row-title">${g.name}</div>${bar(g.share_pct * 1.6, { color: groupColor(g.code, g.color) })}</div>
            <div class="row-side">${amt(g.total, { sign: false, color: false })}<div class="row-sub">${d === null ? `${g.share_pct}%` : html`<span class="cmp ${d > 0 ? "up" : "down"}">${d > 0 ? "+" : "−"}${fmtNum(Math.abs(d), { decimals: 0 })}</span>`}</div></div>
            <span class="row-chev">${ico("chevR", { size: 18 })}</span>
          </div>
          ${open ? html`<div class="grp-cats">${g.categories.filter(c => c.total).map(c => html`<a class="c" href="#/stats?c=${c.code}&month=${month}"><span>${catEmoji(c.code)} ${c.name} <span class="muted">· ${c.count}</span></span><b>${fmtNum(c.total)}</b></a>`)}
            ${g.limit ? html`<div class="c"><span>Лимит ${money(g.limit.limit)}</span><b class="${g.limit.state === "over" ? "neg" : ""}">${g.limit.pct}%</b></div>` : ""}</div>` : ""}`;
      })}</div>` : ""}
      </div><div>

      <div class="card"><div class="card-head"><span class="card-title">Доход и расходы</span><span class="legend"><span><i style="background:var(--pos)"></i>доход</span><span><i style="background:var(--accent)"></i>расходы</span></span></div>
        ${raw(barsIncomeExpense(rows, { current: month }))}
        <div class="chart-tip">наведи — суммы, тап — открыть месяц</div></div>
      ${daily.length ? html`<div class="card"><div class="card-head"><span class="card-title">По дням</span><span class="card-sub">пунктир — в среднем ${money(Math.round(avgDay), { round: true })}</span></div>${raw(lineDaily(daily, { avg: avgDay, href: p => `#/feed?month=${month}&day=${p.day}&type=expense` }))}</div>` : ""}
      ${groupPlanCard(gp)}
      ${lim.length ? html`<div class="card"><div class="card-head"><span class="card-title">Лимиты</span><a class="link-btn" href="#/limits">настроить</a></div>
        <div class="form-grid">${lim.map(l => html`<div><div class="card-head" style="margin:0 0 6px"><span>${catEmoji(l.scope === "group" ? S.meta.groups.find(g => g.code === l.code)?.categories[0]?.code : l.code)} ${l.name}</span>
          <span class="amt ${l.state === "over" ? "neg" : ""}">${fmtNum(l.spent, { decimals: 0 })} <small>/ ${fmtNum(l.amount, { decimals: 0 })}</small></span></div>${bar(l.pct, { state: l.state })}
          ${l.state === "over" ? html`<div class="row-sub neg" style="margin-top:4px">сверх лимита на ${money(l.spent - l.amount, { round: true })}</div>` : ""}</div>`)}</div></div>` : ""}
      ${topList.length ? html`<div class="card"><div class="card-head"><span class="card-title">Топ-10 мест и людей</span><a class="link-btn" href="#/feed?month=${month}&view=place">все места</a></div>
        <div class="form-grid top-list" style="gap:0">${topList.map((t, n) => html`<a href="${t.href}" style="color:inherit">
          <div class="card-head" style="margin:0 0 4px;font-size:14.5px"><span><span class="muted">${n + 1}.</span> ${isNoName(t) ? html`<span class="muted">${t.merchant}</span>` : t.merchant} <span class="muted">· ${t.count}${isNoName(t) ? " · подпиши место в записи" : ""}</span></span><b class="num">${fmtNum(t.total, { decimals: 0 })}</b></div>
          ${bar((t.total / top) * 100, { state: "accent" })}</a>`)}</div></div>` : ""}
      ${rep.types?.length ? html`<div class="card"><div class="card-head"><span class="card-title">По типам операций</span></div>
        <div class="form-grid" style="gap:8px">${rep.types.map(t => html`<div class="card-head" style="margin:0;font-size:14.5px"><span>${t.label} <span class="muted">· ${t.count}</span></span>${amt(t.net, { round: true })}</div>`)}</div></div>` : ""}
      </div></div>
    </div>`;
  }
  function draw() { render(el, view()); }

  on(el, "click", "[data-act]", b => {
    const a = b.dataset.act;
    if (a === "to-prev") { month = addMonths(month, -1); st.sel = null; ctx.setParams?.({ month }); load({ silent: true }); }
    if (a === "prev") { month = ms[ms.indexOf(month) - 1]; st.sel = null; ctx.setParams?.({ month }); load({ silent: true }); }
    if (a === "next") { month = ms[ms.indexOf(month) + 1]; st.sel = null; ctx.setParams?.({ month }); load({ silent: true }); }
    if (a === "reload") load();
    if (a === "gp-edit") { groupPlanSheet(month, gp).then(g => { if (g) { gp = g; draw(); } }); }
    // группа → её разбивка: категории, места, люди, графики (отзыв №20); кольцо по-прежнему раскрывает категории на месте
    if (a === "group") { tg.haptic("select"); ctx.go(`#/stats?g=${b.dataset.code}&month=${month}`); }
  });
  on(el, "click", "[data-month]", g => { if (g.dataset.month !== month) { month = g.dataset.month; st.sel = null; ctx.setParams?.({ month }); load({ silent: true }); } });
  // вернулся на вкладку / очередь опустела / прошло 5 минут — отчёт перечитывается тихо (кэш сброшен store.staleNow)
  const offStale = onStale(() => load({ silent: true }));
  load();
  return () => { offStale(); seq++; };
}
// На моках «сегодня» = 01.12 — по умолчанию показываем ноябрь (полный месяц).

