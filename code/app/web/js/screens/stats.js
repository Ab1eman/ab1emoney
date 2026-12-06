// Разбивка трат (отзыв владельца №20): один экран для группы, категории, места и человека.
// #/stats?g=food — группа · ?c=food.coffee — категория · ?p=азия — место · ?person=8 — человек · без них — все расходы.
// month — фокусный месяц, n — окно (6/12 мес), list — вкладка нижнего списка. Всё в адресе → «Назад» возвращает сюда же.
import { html, raw, render, ico, amt, bar, catIco, avatar, on, empty, skeletonHero, skeletonRows, chip, openSheet, toast, confirmSheet } from "../ui.js";
import { money, fmtNum, fmtMonth, fmtDate, addMonths, thisMonth, defaultMonth, plural, MONTHS_GEN } from "../format.js";
import { S, onChange, allPeople, hasFeature } from "../store.js";
import { apiSend, invalidate, dequeue } from "../api.js";
import { topbar, opRow, opSheet, monthFrom } from "./common.js";
import { breakdown, firstMonth, merchants } from "../breakdown.js";
import { barsMonths, barsSimple, lineDaily, spark, som } from "../charts.js";
import { groupColor, catEmoji, GROUP_EMOJI } from "../cats.js";
import { tg } from "../tg.js";

const WD = ["пн", "вт", "ср", "чт", "пт", "сб", "вс"];
const WD_FULL = ["понедельникам", "вторникам", "средам", "четвергам", "пятницам", "субботам", "воскресеньям"];
const times = n => `${n} ${plural(n, "раз", "раза", "раз")}`;

export function scopeFrom(params) {
  if (params.g) return { kind: "group", key: params.g };
  if (params.c) return { kind: "category", key: params.c };
  if (params.p) return { kind: "place", key: params.p };
  if (params.person) return { kind: "person", key: String(params.person) };
  return null;
}
export function statsHref(scope, extra = {}) {
  const q = new URLSearchParams();
  if (scope) q.set({ group: "g", category: "c", place: "p", person: "person" }[scope.kind], scope.key);
  Object.entries(extra).forEach(([k, v]) => v != null && v !== "" && q.set(k, v));
  return `#/stats?${q}`;
}

export async function mount(el, params, ctx) {
  const scope = scopeFrom(params);
  const urlMonth = monthFrom(params, null); // T6-R5: битый месяц в ссылке — месяц по умолчанию, без «Не загрузилось»
  const st = { month: urlMonth || defaultMonth(), n: Number(params.n) || 6, list: params.list || null, more: 0 };
  let d = null, err = null, fm = null, seq = 0;
  const groups = S.meta?.groups || [];
  const cat = code => groups.flatMap(g => g.categories.map(c => ({ ...c, group_code: g.code }))).find(c => c.code === code);
  const grp = code => groups.find(g => g.code === code);

  function title() {
    if (!scope) return { t: "Все расходы", s: "" };
    if (scope.kind === "group") { const g = grp(scope.key); return g || !groups.length ? { t: g?.name || scope.key, s: "группа" } : { t: "Нет такой группы", s: "" }; } // T6-7
    if (scope.kind === "category") { const c = cat(scope.key); if (!c && groups.length) return { t: "Нет такой категории", s: "" }; return { t: c?.name || scope.key, s: grp(c?.group_code)?.name || "категория" }; }
    if (scope.kind === "person") return { t: allPeople().find(p => String(p.id) === scope.key)?.display_name || d?.ops?.[0]?.person_name || "Человек", s: "траты на человека" };
    return { t: (d && (placeName(d) || d.place_title || d.ops?.find(o => o.place_key === scope.key)?.place_name)) || (/^[mr]\w+$|^none$/.test(scope.key) ? "Место" : scope.key.charAt(0).toUpperCase() + scope.key.slice(1)), s: "место" };
  }
  const placeName = x => x.places?.find(p => p.key === scope.key)?.name;
  const color = () => {
    if (scope?.kind === "group") return groupColor(scope.key, grp(scope.key)?.color);
    if (scope?.kind === "category") return groupColor(cat(scope.key)?.group_code);
    return "var(--accent)";
  };
  const lead = (size = 40) => {
    if (!scope) return catIco(null, null, { size, emoji: ico("chart", { size: size * 0.5 }) });
    if (scope.kind === "group") return catIco(grp(scope.key)?.categories?.[0]?.code, scope.key, { size, emoji: GROUP_EMOJI[scope.key] });
    if (scope.kind === "category") return catIco(scope.key, cat(scope.key)?.group_code, { size });
    if (scope.kind === "person") { const p = allPeople().find(x => String(x.id) === scope.key); return avatar(p?.display_name || "?", p?.photo_url, { size }); }
    const p = d?.places?.find(x => x.key === scope.key);
    return catIco(p?.category_code, p?.group_code, { size });
  };

  async function load({ silent = false } = {}) {
    const my = ++seq;
    if (!silent) { d = null; err = null; draw(); }
    try {
      fm ||= await firstMonth();
      const r = await breakdown(scope, { month: st.month, n: st.n });
      if (scope?.kind === "place" && !r.places?.some(x => x.key === scope.key) && /^m\d+$/.test(scope.key)) {
        r.place_title = (await merchants()).find(m => m.key === scope.key)?.name; // в этом месяце трат нет — имя из справочника мест
      }
      if (my !== seq) return;
      d = r; err = null;
    } catch (e) { if (my !== seq) return; if (!silent || !d) err = e; }
    draw();
  }
  function sync() { ctx.setParams?.({ month: st.month === defaultMonth() && !urlMonth ? null : st.month, /* месяц из адреса (клик по графику) не теряем */ n: st.n === 6 ? null : st.n, list: st.list }); }
  function draw() { sync(); render(el, view()); }

  function view() {
    const { t, s } = title();
    const head = topbar({ title: t, sub: s, back: true, actions: scope ? html`<a class="icon-btn" href="${feedHref()}" aria-label="В ленте">${ico("list")}</a>` : "" });
    if (err) return html`${head}<div class="screen">${empty({ emoji: "📡", title: "Не загрузилось", text: err.message, action: html`<button class="btn btn-primary" data-act="reload">Повторить</button>` })}</div>`;
    if (!d) return html`${head}<div class="screen">${periodBar()}${skeletonHero()}${skeletonRows(5)}</div>`;
    const col = color();
    const prevM = addMonths(st.month, -1);
    const delta = d.prev_month_total != null && d.prev_month_total !== 0 ? d.month_total - d.prev_month_total : null;
    const daysVals = d.days.map(x => ({ day: x.day, value: x.total, count: x.count }));
    const wdTot = d.by_weekday.reduce((a, x) => a + x.total, 0) || 1;
    const WD_CAP = ["Понедельник", "Вторник", "Среда", "Четверг", "Пятница", "Суббота", "Воскресенье"];
    const wdTips = d.by_weekday.map((x, i) => [WD_CAP[i], ["Потрачено", som(x.total)], ["Сколько раз", String(x.count)],
      ["Доля", `${Math.round((100 * x.total) / wdTot)} %`], x.count ? ["Средний чек", som(x.total / x.count)] : null]);
    const hTips = d.by_hour.map((x, i) => [`${i}:00–${i + 1}:00`, ["Сколько раз", String(x.count)], ["Потрачено", som(x.total)], x.count ? ["Средний чек", som(x.total / x.count)] : null]);
    const nonzeroDays = d.days.filter(x => x.total > 0).length;
    const hasData = d.total !== 0 || d.month_total !== 0;
    const wdPeak = d.by_weekday.reduce((a, x, i) => (x.total > a.v ? { v: x.total, i } : a), { v: 0, i: -1 });
    const hPeak = d.by_hour.reduce((a, x, i) => (x.count > a.v ? { v: x.count, i } : a), { v: 0, i: -1 });
    const lists = listTabs();
    const curList = lists.find(x => x.k === st.list) || lists[0];

    return html`${head}<div class="screen">
      ${periodBar()}
      ${!hasData ? empty({ emoji: "🌱", title: "Трат нет", text: `За ${st.n} мес. по «${t}» ничего не нашлось.` }) : html`
      <div class="two-col"><div>
      <div class="card stats-hero" style="--c:${col}">
        <div class="stats-hero-top">${lead(44)}<div><div class="k">${fmtMonth(st.month)}</div>
          <div class="amt big" data-tween data-val="${d.month_total}">${fmtNum(d.month_total, { decimals: 0 })}<small>&nbsp;сом</small></div></div></div>
        <div class="stats-cmp">${delta === null ? html`<span class="muted">в прошлом месяце трат не было</span>`
          : html`<span class="cmp ${delta > 0 ? "up" : "down"}">${delta > 0 ? "+" : "−"}${fmtNum(Math.abs(delta), { decimals: 0 })} сом${d.delta_pct != null ? ` · ${delta > 0 ? "+" : "−"}${Math.abs(d.delta_pct)}%` : ""}</span> <span class="muted">против ${MONTHS_GEN[Number(prevM.slice(5)) - 1]}${d.prev_to_date ? " к этому же дню" : ""}</span>`}</div>
        <div class="stats-grid">
          <div><div class="k">В среднем в месяц</div><div class="v">${d.avg_month == null ? "—" : money(d.avg_month, { round: true })}</div></div>
          <div><div class="k">В день · ${fmtMonth(st.month, { short: true })}</div><div class="v">${money(d.avg_day, { round: true })}</div></div>
          <div><div class="k">Покупок за ${st.n} мес</div><div class="v">${fmtNum(d.count * 100, { decimals: 0 })}</div></div>
          <div><div class="k">Средний чек</div><div class="v">${money(d.avg_check, { round: true })}</div></div>
        </div>
        <div class="stats-foot muted">за ${st.n} мес: ${money(d.total, { round: true })}${d.first_day ? ` · с ${fmtDate(d.first_day)}` : ""}${d.last_day ? ` · последняя ${fmtDate(d.last_day)}` : ""}${d.returns ? ` · возвраты ${money(d.returns, { round: true })}` : ""}${scope?.kind === "person" ? html` · <a class="link-btn" href="#/person/${scope.key}">досье</a>` : ""}</div>
        ${scope?.kind === "place" && d.source === "core" ? placeActions() : ""}
      </div>

      <div class="card"><div class="card-head"><span class="card-title">По месяцам</span><span class="card-sub">${d.avg_month ? `пунктир — среднее ${money(d.avg_month, { round: true })}` : ""}</span></div>
        ${raw(barsMonths(d.by_month, { current: st.month, color: col, avg: d.avg_month }))}
        <div class="chart-tip">наведи — суммы, тап — открыть месяц</div></div>

      ${nonzeroDays ? html`<div class="card"><div class="card-head"><span class="card-title">По дням · ${fmtMonth(st.month)}</span><span class="card-sub">${nonzeroDays} ${plural(nonzeroDays, "день", "дня", "дней")} с тратами</span></div>
        ${raw(lineDaily(daysVals, { avg: d.avg_day, color: col, href: p => `${feedHref()}&day=${p.day}` }))}</div>` : ""}

      ${d.count >= 3 ? html`<div class="card"><div class="card-head"><span class="card-title">Когда тратишь</span><span class="card-sub">${st.n} мес</span></div>
        <div class="stats-when">${wdPeak.i >= 0 ? html`Больше всего — по <b>${WD_FULL[wdPeak.i]}</b>` : ""}${hPeak.i >= 0 ? html`, чаще всего около <b>${hPeak.i}:00–${hPeak.i + 1}:00</b>` : ""}</div>
        <div class="stats-sub-k">дни недели, сом</div>${raw(barsSimple(d.by_weekday.map(x => x.total), WD, { color: col, height: 96, tips: wdTips, label: "Траты по дням недели" }))}
        <div class="stats-sub-k">часы, сколько раз</div>${raw(barsSimple(d.by_hour.map(x => x.count), d.by_hour.map((_, i) => String(i)), { color: col, height: 84, every: 3, tips: hTips, label: "Траты по часам" }))}
      </div>` : ""}
      ${d.largest?.length > 1 ? html`<div class="card list flush"><div class="card-head pad"><span class="card-title">Самые крупные · за ${st.n} мес</span></div>${d.largest.map(o => opRow(o, { date: true }))}</div>` : ""}
      </div><div>

      ${lists.length > 1 ? html`<div class="chips stats-tabs">${lists.map(x => chip(`${x.label} · ${x.n ?? x.items.length}`, { on: x === curList, act: "list", val: x.k }))}</div>` : ""}
      ${curList && curList.k !== "history" ? html`<div class="stats-sub-k">${d.list_period === "month" ? `за ${fmtMonth(st.month).toLowerCase()} · мини-график — 6 мес` : `за ${st.n} мес · мини-график по месяцам`}</div>` : ""}
      ${curList ? curList.render() : ""}
      </div></div>`}
    </div>`;
  }

  function periodBar() {
    const first = fm || "2000-01";
    return html`<div class="stats-period">
      <div class="month-nav">
        <button class="icon-btn" data-act="prev" ${st.month <= first ? raw("disabled") : ""} aria-label="Раньше">${ico("chevL")}</button>
        <span class="m">${fmtMonth(st.month)}</span>
        <button class="icon-btn" data-act="next" ${st.month >= thisMonth() ? raw("disabled") : ""} aria-label="Позже">${ico("chevR")}</button>
      </div>
      <div class="seg sm">${[6, 12].map(n => html`<button type="button" class="seg-btn ${st.n === n ? "on" : ""}" data-act="n" data-val="${n}">${n} мес</button>`)}</div>
    </div>`;
  }

  function listTabs() {
    const out = [];
    const total = d.list_total || d.total || 1;
    const showCats = !scope || scope.kind === "group" || scope.kind === "place" || scope.kind === "person";
    if (showCats && d.categories.length > (scope?.kind === "group" ? 0 : 1)) out.push({ k: "cats", label: "Категории", items: d.categories, render: () => cardList("Категории", d.categories, c => ({
      href: statsHref({ kind: "category", key: c.code }, { month: st.month }),
      lead: catIco(c.code, c.group_code, { size: 38 }), title: c.name || c.code,
      sub: html`${bar((100 * c.total) / total, { color: groupColor(c.group_code) })}`, side: c.total, sideSub: `${c.share_pct ?? Math.round((100 * c.total) / total)}% · ${times(c.count)}`, series: c.series,
    })) });
    if (scope?.kind !== "place" && scope?.kind !== "person" && d.places.length) out.push({ k: "places", label: "Места", n: d.places_count, items: d.places, render: () => cardList("Места", d.places, p => ({
      href: statsHref({ kind: "place", key: p.key }, { month: st.month }),
      lead: catIco(p.category_code, p.group_code, { size: 38 }), title: p.name,
      sub: `${times(p.count)} · чек ${money(p.avg, { round: true })}${p.last_day ? ` · ${fmtDate(p.last_day)}` : ""}`, side: p.total, series: p.series,
    })) });
    if (scope?.kind !== "person" && d.people.length) out.push({ k: "people", label: "Люди", items: d.people, render: () => cardList("Люди", d.people, p => ({
      href: statsHref({ kind: "person", key: String(p.person_id) }, { month: st.month }),
      lead: avatar(p.name || "?", allPeople().find(x => x.id === p.person_id)?.photo_url, { size: 38 }), title: p.name,
      sub: `${times(p.count)} · ${fmtDate(p.last_day)}`, side: p.total, series: p.series,
    })) });
    if (d.ops) out.push({ k: "history", label: "История", items: d.ops, render: history });
    return out;
  }
  function cardList(name, items, map) {
    const lim = 12 + st.more;
    return html`<div class="card list flush">${items.slice(0, lim).map(x => {
      const r = map(x);
      return html`<a class="row stats-row" href="${r.href}">
        <div class="row-lead">${r.lead}</div>
        <div class="row-main"><div class="row-title">${r.title}</div><div class="row-sub">${r.sub}</div></div>
        <div class="row-spark">${raw(spark(r.series, { color: color(), months: d.months }))}</div>
        <div class="row-side">${amt(r.side, { sign: false, color: false, round: true })}${r.sideSub ? html`<div class="row-sub">${r.sideSub}</div>` : ""}</div></a>`;
    })}</div>
    ${items.length > lim ? html`<button class="btn btn-soft load-more" data-act="more">Показать ещё ${Math.min(12, items.length - lim)}</button>` : ""}`;
  }
  function history() {
    const lim = 30 + st.more * 2;
    const list = d.ops.slice(0, lim);
    const byDay = [];
    list.forEach(o => { const g = byDay[byDay.length - 1]; if (g && g.day === o.day) g.ops.push(o); else byDay.push({ day: o.day, ops: [o] }); });
    return html`${byDay.map(g => html`<div class="day-head"><span>${fmtDate(g.day)}</span></div><div class="card list flush">${g.ops.map(o => opRow(o))}</div>`)}
      ${d.ops.length > lim ? html`<button class="btn btn-soft load-more" data-act="more">Показать ещё</button>` : ""}
      <a class="btn btn-block" href="${feedHref()}">${ico("list", { size: 18 })} Открыть в ленте</a>`;
  }
  function feedHref() {
    const q = new URLSearchParams({ month: st.month, type: "expense" });
    if (scope?.kind === "group") q.set("group", scope.key);
    if (scope?.kind === "category") { const c = cat(scope.key); if (c) q.set("category", c.id); }
    if (scope?.kind === "person") q.set("person", scope.key);
    if (scope?.kind === "place") q.set("q", title().t);
    return `#/feed?${q}`;
  }

  // ---------------- справочник мест (contract.md §4.15): свести несведённое написание, переименовать, разобрать
  const thisPlace = () => d?.places?.find(x => x.key === scope.key);
  const spellings = () => {
    const p = thisPlace();
    const fromOps = [...new Set((d?.ops || []).map(o => o.merchant).filter(Boolean))];
    return p?.spellings?.length ? p.spellings : fromOps;
  };
  function placeActions() {
    const m = /^m\d+$/.test(scope.key);
    return html`<div class="btn-row stats-place-act">
      ${m ? html`<button class="btn btn-sm" data-act="place-edit">${ico("edit", { size: 16 })} Название и написания</button>`
        : html`<button class="btn btn-sm btn-soft" data-act="place-merge">${ico("repeat", { size: 16 })} Это одно место с…</button>`}
    </div>`;
  }
  async function afterPlaceChange(newKey) {
    invalidate("analytics", "operations", "merchants", "reports");
    await merchants({ fresh: true });
    const href = `#/stats?p=${encodeURIComponent(newKey)}&month=${st.month}`;
    if (newKey !== scope.key) location.replace(location.pathname + location.search + href); // старый ключ больше не живёт
    else load({ silent: true });
  }
  // правки справочника мест — не оптимистичные: ждём ответа; отказ (409 и т.п.) не оставляем висеть в очереди «отклонено»
  async function send(method, path, body, label) {
    const r = await apiSend(method, path, body, { label });
    try { return await r.done; } catch (e) { dequeue(r.key).catch(() => {}); throw e; }
  }
  const errText = e => (e?.code === "in_use" || e?.status === 409 ? "Это написание уже у другого места" : e?.message || "Не получилось");
  async function placeMergeSheet() {
    const all = (await merchants()).slice().sort((a, b) => (b.count || 0) - (a.count || 0));
    const sp = spellings();
    const st2 = { q: "" };
    const list = () => all.filter(m => !st2.q || m.name.toLowerCase().includes(st2.q)).slice(0, 40);
    const s = openSheet({
      title: "Одно место",
      body: html`<p class="muted" style="margin:0 0 8px">${sp.length ? html`Написание «<b>${sp[0]}</b>»${sp.length > 1 ? ` и ещё ${sp.length - 1}` : ""} — это…` : "Это место — то же, что…"}</p>
        <input class="input" data-mq placeholder="Найти место: кофейня, магазин…" autocomplete="off">
        <div class="card list flush" data-ml style="margin-top:8px"></div>
        <div class="form-grid" style="margin-top:12px"><label class="field"><span>Или новое место</span><input class="input" data-mn placeholder="Название, как тебе удобно" value="${thisPlace()?.name || sp[0] || ""}"></label>
        <button class="btn btn-primary btn-block" data-mnew>${ico("plus", { size: 18 })} Создать место</button></div>
        <p class="muted" style="font-size:12.5px;margin-top:8px">Правило сработает и для прошлых трат — история и итоги пересчитаются.</p>`,
    });
    const paint = () => render(s.body.querySelector("[data-ml]"), html`${list().map(m => html`<div class="row" data-mid="${m.id}" role="button" tabindex="0">
      <div class="row-main"><div class="row-title">${m.name}</div><div class="row-sub">${times(m.count || 0)} · ${(m.spellings || []).length} ${plural((m.spellings || []).length, "написание", "написания", "написаний")}</div></div>
      <div class="row-side">${amt(m.total || 0, { sign: false, color: false, round: true })}</div></div>`)}
      ${!list().length ? html`<div class="row"><div class="row-main muted">Не нашлось — создай новое ниже</div></div>` : ""}`);
    paint();
    s.body.querySelector("[data-mq]").addEventListener("input", e => { st2.q = e.target.value.trim().toLowerCase(); paint(); });
    s.body.addEventListener("click", async e => {
      const row = e.target.closest("[data-mid]");
      const isNew = e.target.closest("[data-mnew]");
      if (!row && !isNew) return;
      try {
        let key;
        if (row) {
          const id = Number(row.dataset.mid);
          for (const pattern of sp) {
            // написания, отличающиеся только регистром, ядро сравнивает как одно — «уже у этого места» не ошибка
            try { await send("POST", `merchants/${id}/aliases`, { pattern, match: "exact" }, "свести место"); }
            catch (e) { if (!(e.status === 409 && Number(e.details?.merchant_id) === id)) throw e; }
          }
          key = "m" + id;
        } else {
          const name = s.body.querySelector("[data-mn]").value.trim();
          if (!name) return toast("Напиши название");
          const r = await send("POST", "merchants", { name, aliases: sp.map(pattern => ({ pattern, match: "exact" })) }, "новое место");
          key = r?.data?.key || r?.key || (r?.data?.id ? "m" + r.data.id : null);
        }
        s.close(); toast("Готово — траты сведены"); tg.haptic("success");
        if (key) afterPlaceChange(key);
      } catch (err2) { toast(errText(err2), { kind: "error" }); }
    });
  }
  async function placeEditSheet() {
    const id = Number(scope.key.slice(1));
    const m = (await merchants({ fresh: true })).find(x => x.id === id);
    if (!m) return toast("Место не нашлось — обнови экран");
    const s = openSheet({
      title: m.name,
      body: html`<label class="field"><span>Название</span><input class="input" data-mn value="${m.name}"></label>
        <div class="stats-sub-k" style="margin-top:12px">Как пишет банк</div>
        <div class="card list flush">${(m.spellings || []).map(x => html`<div class="row"><div class="row-main"><div class="row-title" style="font-size:14px">${x}</div></div></div>`)}</div>
        <div class="stats-sub-k" style="margin-top:12px">Правила</div>
        <div class="card list flush">${(m.aliases || []).map(a => html`<div class="row"><div class="row-main"><div class="row-title" style="font-size:14px">${a.pattern}</div><div class="row-sub">${a.match === "exact" ? "название целиком" : "начало слова"}${a.source === "seed" ? " · заведено сразу" : ""}</div></div>
          <button class="icon-btn" data-adel="${a.id}" aria-label="Убрать правило">${ico("x", { size: 18 })}</button></div>`)}</div>
        <button class="btn btn-primary btn-block" data-ok style="margin-top:12px">Сохранить</button>
        <button class="btn btn-danger-soft btn-block" data-del>${ico("trash", { size: 18 })} Разобрать место</button>
        <p class="muted" style="font-size:12.5px;margin-top:6px">«Разобрать» — написания снова станут отдельными строками; сами траты не удаляются.</p>`,
    });
    s.body.addEventListener("click", async e => {
      try {
        const del = e.target.closest("[data-adel]");
        if (del) { await send("DELETE", `merchants/${id}/aliases/${del.dataset.adel}`, null, "правило места"); s.close(); toast("Правило убрано"); return afterPlaceChange(scope.key); }
        if (e.target.closest("[data-ok]")) {
          const name = s.body.querySelector("[data-mn]").value.trim();
          if (name && name !== m.name) await send("PATCH", `merchants/${id}`, { version: m.version, name }, "название места");
          s.close(); toast("Сохранено"); return afterPlaceChange(scope.key);
        }
        if (e.target.closest("[data-del]")) {
          if (!(await confirmSheet({ title: `Разобрать «${m.name}»?`, text: "Траты останутся, но снова будут по отдельным написаниям банка.", ok: "Разобрать", danger: true }))) return;
          await send("DELETE", `merchants/${id}`, null, "разобрать место");
          s.close(); toast("Место разобрано");
          invalidate("analytics", "operations", "merchants"); await merchants({ fresh: true });
          ctx.back ? ctx.back() : history.back();
        }
      } catch (err2) { toast(errText(err2), { kind: "error" }); }
    });
  }

  on(el, "click", "[data-act]", b => {
    const a = b.dataset.act;
    if (a === "reload") load();
    if (a === "prev" || a === "next") { st.month = addMonths(st.month, a === "prev" ? -1 : 1); tg.haptic("select"); load({ silent: true }); }
    if (a === "n") { st.n = Number(b.dataset.val); tg.haptic("select"); load({ silent: true }); }
    if (a === "list") { st.list = b.dataset.val; st.more = 0; tg.haptic("select"); draw(); }
    if (a === "more") { st.more += 12; draw(); }
    if (a === "op") { const o = [...(d?.ops || []), ...(d?.largest || [])].find(x => String(x.id) === b.dataset.id || x.client_id === b.dataset.cid); if (o) opSheet(o, { onChanged: () => load({ silent: true }) }); }
    if (a === "place-merge") placeMergeSheet();
    if (a === "place-edit") placeEditSheet();
  });
  on(el, "click", "[data-month]", g => { if (g.dataset.month !== st.month) { st.month = g.dataset.month; tg.haptic("select"); load({ silent: true }); } });

  let t = 0;
  const off = onChange(() => { clearTimeout(t); t = setTimeout(() => d && load({ silent: true }), 400); });
  load();
  return () => { off(); clearTimeout(t); seq++; };
}
