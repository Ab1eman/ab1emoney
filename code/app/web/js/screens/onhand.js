// «На руках» (contract.md §1.1, §6.4): прогноз конца месяца по ответу владельца №4 — (а) и (б), «отложил»,
// «можно тратить», «в день». Блоки раскрываются: остатки, ожидаемые доходы, возвраты, обязательные, кредитка,
// покупки — у каждой строки галочка «учитывать» (пересчёт сразу, на клиенте, по тем же формулам).
// Курс $ с пометкой НБКР/ручной и кнопкой «задать вручную».
import { html, raw, render, ico, amt, badge, openSheet, toast, on, $, empty, skeletonHero, skeletonRows, promptSheet, row } from "../ui.js";
import { fmtRate, money, fmtNum, fmtMonth, fmtWindow, fmtDate, parseAmount, toInput, todayStr, days, thisMonth, addMonths, MONTHS_GEN } from "../format.js";
import { savingsAccount } from "../store.js";
import { S, entityPatch, entityValue, applyEntity, onChange, onStale } from "../store.js";
import { obligationSheet, incomeSheet, purchaseSheet, unreceiveIncome, linkReceived, receiveSheet } from "./planforms.js";
import { apiGet, apiSend, invalidate, isMock } from "../api.js";
import { topbar, monthFrom } from "./common.js";
import { tg } from "../tg.js";

// T2-11: сумма от миллиона сом (минорные единицы) — шапке блока можно перенести её на вторую строку
const wideAmt = v => (Math.abs(v || 0) >= 1e8 ? "wide" : "");
const BAL_OFF_CODES = new Set(["balances_all_off", "balances_off", "accounts_all_off"]);
const BLOCKS = [
  { k: "balances", title: "Остатки", sign: 1, sub: "без кредитки; счета в $ — в сомах по курсу", ico: "wallet" },
  { k: "incomes", title: "Ждём доходы", sign: 1, sub: "зарплаты и выплаты месяца", ico: "arrowDown" },
  { k: "returns", title: "Вернут долги", sign: 1, sub: "отметь, кого ждёшь", ico: "handCoins" },
  { k: "obligations", title: "Обязательные", sign: -1, sub: "ещё не оплаченные", ico: "calendar" },
  { k: "credit_payoff", title: "Кредитка", sign: -1, sub: "гасится сразу целиком", ico: "card" },
  { k: "purchases", title: "Планируемые покупки", sign: -1, sub: "крупное, ещё не куплено", ico: "shop" },
];

export async function mount(el, params, ctx) {
  const month = monthFrom(params, thisMonth(), { max: addMonths(thisMonth(), 24) }); // T6-R5: прогноз бывает и на будущий месяц
  const st = { open: new Set(["incomes", "returns"]), variant: localStorage.getItem("onhand_variant") || "a", local: {} };
  let fc = null, err = null, vers = {};

  let seq = 0;
  async function load({ silent = false } = {}) {
    const my = ++seq;
    if (!silent) { fc = null; err = null; draw(); }
    try {
      const [f, inc, pr, pu, rt, ob, pe] = await Promise.all([
        apiGet("forecast", { month }), apiGet("incomes", { month }).catch(() => ({ items: [] })),
        apiGet("promises", { status: "open" }).catch(() => ({ items: [] })), apiGet("purchases").catch(() => ({ items: [] })),
        apiGet("rates", { date: todayStr() }).catch(() => null), apiGet("obligations").catch(() => ({ items: [] })),
        apiGet("people", { include_archived: true }).catch(() => ({ items: [] })),
      ]);
      if (my !== seq) return; // пришёл ответ на старый запрос — более свежий уже в пути
      fc = f; vers = { rates: rt };
      ob.items.forEach(x => (vers["obligation:" + x.id] = x));
      inc.items.forEach(x => (vers["expected_income:" + x.id] = x));
      pr.items.forEach(x => (vers["promise:" + x.id] = x));
      pu.items.forEach(x => (vers["purchase:" + x.id] = x));
      pe.items.forEach(x => (vers["person:" + x.id] = x));
      S.meta.accounts.forEach(a => (vers["account:" + a.id] = a));
    } catch (e) { if (my !== seq) return; if (silent && fc) return; err = e; }
    draw();
  }

  const field = { expected_income: "include_in_forecast", promise: "include_in_forecast", purchase: "include_in_forecast", obligation: "include_in_forecast", account: "in_forecast", person: "in_forecast" };
  const gone = it => entityValue(it.ref.entity, it.ref.id, "_deleted", false);
  // S3: у кредитки две строки — «погасить» (долг, всегда в расчёте) и «свои деньги» (остаток, флаг счёта) — разные ключи
  const keyOf = it => (fc.credit_payoff?.items || []).includes(it) ? `credit:${it.ref.id}` : `${it.ref.entity}:${it.ref.id}`;
  const included = it => {
    if (gone(it)) return false;
    const lk = keyOf(it);
    if (lk in st.local) return st.local[lk];
    if (lk.startsWith("credit:")) return it.included;
    const f = field[it.ref.entity];
    // S2: доход на копилку — «Отложено»: пришёл → уже в её остатке; ждём → в сумме только с галочкой
    if (it.ref.entity === "expected_income" && it.status === "received") return it.included; // пришло — решает ядро
    if (it.to_savings) {
      const raw = vers[lk]?.include_in_forecast ?? it.included;
      return !!entityValue(it.ref.entity, it.ref.id, f, raw) && savingsOn();
    }
    return f ? entityValue(it.ref.entity, it.ref.id, f, it.included) : it.included;
  };
  const amountOf = it => {
    if (it.ref.entity === "purchase") {
      const a = entityValue("purchase", it.ref.id, "amount", it.amount);
      return a == null ? 0 : a;
    }
    return it.amount_kgs || 0;
  };
  function calc() {
    const tot = {};
    BLOCKS.forEach(b => { tot[b.k] = (fc[b.k]?.items || []).filter(included).reduce((s, it) => s + amountOf(it), 0); });
    // S1/S2: галочка «в общей сумме» — + весь остаток копилок вне прогноза (доход на копилку в «Ждём» не входит)
    const savOn = savingsOn(), savAdd = savOn ? (fc.savings?.added_kgs || 0) : 0;
    const a = tot.balances + tot.incomes + tot.returns - tot.obligations - tot.credit_payoff - tot.purchases + savAdd;
    const sv = entityValue("month_plan", month, "saved_amount", undefined);
    const saved = sv === undefined ? fc.saved : sv === null ? savedDefault() : sv;
    const remaining = fc.avg_spend.remaining;
    // сколько ещё прибавится, если вернут все, кого сейчас не считаем
    const owedAll = (fc.returns?.items || []).filter(it => !gone(it)).reduce((s, it) => s + amountOf(it), 0);
    const notCounted = owedAll - tot.returns;
    const b = a - remaining;
    const dl = Math.max(1, fc.days_left);
    const goals = fc.goals || 0;              // цели «в прогнозе»: отложить в этом месяце (волна 6), ядро вычитает так же
    const spendable = a - saved - goals, after = b - saved - goals;
    return { tot, a, b, owedAll, notCounted, saved, goals, spendable, spd: Math.floor(spendable / dl), after, apd: Math.floor(after / dl), savOn, savAdd };
  }
  /** S1: включена ли галочка (оптимистично — до ответа сервера); прошедший месяц — никогда. */
  function savingsOn() {
    if (!fc.savings || month < thisMonth()) return false;
    const v = entityValue("settings", 1, "forecast_include_savings", undefined);
    return v === undefined ? !!fc.savings.included : !!v;
  }
  function savingsCard(c) {
    const sv = fc.savings, mGen = MONTHS_GEN[Number(month.slice(5)) - 1];
    const mIn = mGen.replace(/я$/, "е").replace(/а$/, "е");
    const usd = sv.items.filter(it => it.currency === "USD").reduce((s, it) => s + it.balance, 0);
    const names = sv.items.map(it => it.name).join(", ");
    const d = sv.this_month_kgs;
    const delta = d ? `из них в ${mIn} ${money(d, { sign: true, round: true })}` : `в ${mIn} без изменений`;
    return html`<div class="card saved-box sav-box">
      <span class="acc-ico acc-crypto">${ico("piggy", { size: 20 })}</span>
      <span class="pick-main"><small>Отложено${names ? ` · ${names}` : ""}</small>${money(sv.total_kgs, { round: true })}${usd && sv.items.every(it => it.currency === "USD") ? html` <span class="sav-usd">${money(usd, { cur: "USD", round: true })}</span>` : ""}
        <span class="sav-sub">${delta}</span>
        <button type="button" class="link-btn sav-keep" data-act="saved">не трогаю в ${mIn}: ${money(c.saved, { round: true })}${savedIsDefault() ? "" : " · вручную"}</button></span>
      ${month < thisMonth() ? "" : html`<button type="button" class="sav-toggle" data-act="sav-inc" aria-pressed="${c.savOn ? "true" : "false"}">
        <span class="check ${c.savOn ? "on" : ""}">${ico("check", { size: 16, stroke: 3 })}</span><span>в общей сумме</span></button>`}
    </div>`;
  }

  function view() {
    const head = topbar({ title: "На руках", sub: fmtMonth(month) });
    if (err) return html`${head}<div class="screen">${empty({ emoji: "📡", title: "Прогноз не загрузился", text: err.message, action: html`<button class="btn btn-primary" data-act="reload">Повторить</button>` })}</div>`;
    if (!fc) return html`${head}<div class="screen">${skeletonHero()}${skeletonRows(4)}</div>`;
    const c = calc();
    const endDay = new Date(Number(month.slice(0, 4)), Number(month.slice(5, 7)), 0).getDate();
    const big = st.variant === "a" ? c.a : c.b;
    const rate = fc.rate;
    const rateTxt = `$1 = ${fmtRate(rate.rate_e4)}`;
    return html`${head}<div class="screen">
      <div class="two-col"><div>
      <div class="hero">
        <div class="hero-top"><div class="hero-label">${ico("wallet", { size: 16 })} На руках к ${endDay} ${MONTHS_GEN[Number(month.slice(5)) - 1]}</div>
          <button class="hero-pill" data-act="rate">${rateTxt} · ${rate.source === "manual" ? "ручной" : rate.source === "nbkr" ? "НБКР" : "авто"}</button></div>
        <div class="amt big ${fmtNum(Math.round(big / 100) * 100, { decimals: 0 }).length > 9 ? "long" : ""}" data-big data-tween data-val="${Math.round(big / 100) * 100}">${fmtNum(Math.round(big / 100) * 100, { decimals: 0 })}<small>&nbsp;сом</small></div>
        <div class="hero-sub">${st.variant === "a" ? (c.savOn ? "деньги месяца и отложенное, минус обязательные и кредитка" : fc.savings ? "деньги месяца без отложенного, минус обязательные и кредитка" : "все деньги месяца минус обязательные и кредитка") : `и это после обычных трат ≈ ${money(fc.avg_spend.per_day, { round: true })} в день`}</div>
        ${c.notCounted > 0 ? html`<div class="hero-note hero-debts">Если вернут все долги: <b>${money(big + c.notCounted, { round: true })}</b> (ещё ${money(c.notCounted, { sign: true, round: true })})</div>` : ""}
        ${balancesNote() ? html`<div class="hero-note">${balancesNote()}</div>` : ""}
        <div class="hero-variants">
          <button class="hero-cell ${st.variant === "a" ? "sel" : ""}" data-act="variant" data-v="a"><div class="k">(а) все деньги</div><div class="v" data-tween data-val="${c.a}">${fmtNum(c.a, { decimals: 0 })} <small>сом</small></div></button>
          <button class="hero-cell ${st.variant === "b" ? "sel" : ""}" data-act="variant" data-v="b"><div class="k">(б) после трат</div><div class="v" data-tween data-val="${c.b}">${fmtNum(c.b, { decimals: 0 })} <small>сом</small></div></button>
        </div>
        <div class="hero-grid">
          <div class="hero-cell"><div class="k">Можно тратить</div><div class="v" data-tween data-val="${c.spendable}">${fmtNum(c.spendable, { decimals: 0 })} <small>сом</small></div></div>
          <div class="hero-cell"><div class="k">В день · ${days(fc.days_left)}</div><div class="v" data-tween data-val="${c.spd}">${fmtNum(c.spd, { decimals: 0 })} <small>сом</small></div></div>
        </div>
      </div>
      ${fc.savings ? savingsCard(c) : html`<button class="card saved-box" data-act="saved" style="text-align:left">
        <span class="acc-ico acc-crypto">${ico("piggy", { size: 20 })}</span>
        <span class="pick-main"><small>Отложил в ${MONTHS_GEN[Number(month.slice(5)) - 1].replace(/я$/, "е").replace(/а$/, "е")}${savedIsDefault() ? ` · остаток «${savingsAccount()?.name || "копилки"}»` : " · вручную"}</small>${money(c.saved, { round: true })}</span>
        <span class="link-btn">изменить</span>
      </button>`}
      ${fc.goals != null ? html`<a class="card saved-box goals-box" href="#/goals">
        <span class="acc-ico">${ico("target", { size: 20 })}</span>
        <span class="pick-main"><small>Цели · отложить в этом месяце</small>${c.goals ? money(c.goals, { round: true }) : html`<span class="pick-none">нет целей в прогнозе</span>`}</span>
        <span class="link-btn">${c.goals ? "цели" : "добавить"}</span>
      </a>` : ""}
      <div class="stats">
        <div class="stat"><div class="k">После обычных трат</div><div class="v ${c.after < 0 ? "neg" : ""}" data-tween data-val="${c.after}">${fmtNum(c.after, { decimals: 0 })} <small>сом</small></div><div class="d dim">${fmtNum(c.apd, { decimals: 0 })} сом в день</div></div>
        <div class="stat"><div class="k">Обычные траты</div><div class="v">${fmtNum(fc.avg_spend.per_day, { decimals: 0 })} <small>/день</small></div><div class="d dim">≈ ${money(fc.avg_spend.per_month, { round: true })} в месяц</div></div>
      </div>
      ${(fc.warnings || []).filter(w => !BAL_OFF_CODES.has(w.code)).map(w => html`<div class="note warn">${ico("alert", { size: 18 })}<span>${w.text}${w.ref?.entity === "purchase" ? html` <button class="link-btn" data-act="purchase-amount" data-id="${w.ref.id}">вписать сумму</button>` : ""}${w.code === "income_maybe_received" && w.ref?.entity === "expected_income" && w.ref.operation_id ? html` <button class="link-btn" data-act="recv" data-id="${w.ref.id}" data-op="${w.ref.operation_id}" data-day="${w.ref.day || ""}">отметить «пришло»</button>` : ""}</span></div>`)}
      </div><div>
      ${BLOCKS.map(b => block(b, c))}
      <div class="card fc-block ${st.open.has("avg") ? "open" : ""}">
        <div class="fc-head ${wideAmt(fc.avg_spend.remaining)}" data-act="toggle" data-k="avg"><span class="sign-ico n">≈</span><span class="t">Обычные траты<small>${fc.avg_spend.excluded_note}</small></span><span class="fc-tail">${amt(-fc.avg_spend.remaining, { round: true })}<span class="chev">${ico("chevD", { size: 18 })}</span></span></div>
        <div class="fc-body"><div style="padding:12px 16px" class="formula">Среднее за ${fc.avg_spend.months.map(m => fmtMonth(m).split(" ")[0].toLowerCase()).join(", ")}: <b>${money(fc.avg_spend.per_month, { round: true })}</b> в месяц,
          <b>${money(fc.avg_spend.per_day)}</b> в день × ${days(fc.days_left)} = <b>${money(fc.avg_spend.remaining, { round: true })}</b>. Это разница между (а) и (б).</div></div>
      </div>
      <div class="card formula">
        <b>(а)</b> = ${fmtNum(c.tot.balances, { decimals: 0 })} + ${fmtNum(c.tot.incomes, { decimals: 0 })} + ${fmtNum(c.tot.returns, { decimals: 0 })} − ${fmtNum(c.tot.obligations, { decimals: 0 })} − ${fmtNum(c.tot.credit_payoff, { decimals: 0 })} − ${fmtNum(c.tot.purchases, { decimals: 0 })}${c.savOn ? ` + отложено ${fmtNum(c.savAdd, { decimals: 0 })}` : ""} = <b>${fmtNum(c.a)}</b><br>
        <b>(б)</b> = (а) − ${fmtNum(fc.avg_spend.remaining, { decimals: 0 })} = <b>${fmtNum(c.b)}</b><br>
        Можно тратить = (а) − отложил ${fmtNum(c.saved, { decimals: 0 })}${c.goals ? ` − цели ${fmtNum(c.goals, { decimals: 0 })}` : ""} = <b>${fmtNum(c.spendable)}</b>; в день — ÷ ${fc.days_left}.<br>
        <span class="muted">Посчитано на ${fmtDate(fc.as_of.slice(0, 10), { year: true })} ${fc.as_of.slice(11, 16)}. Не записанные траты прогноз не видит — при сомнении поставь фактический остаток счёта в Настройках.</span>
      </div>
      </div></div>
    </div>`;
  }
  function block(b, c) {
    const items = (fc[b.k]?.items || []).filter(it => !gone(it));
    const addable = { incomes: "доход", obligations: "платёж", purchases: "покупку" }[b.k];
    if (!items.length && (!addable || b.k === "purchases")) return ""; // покупок нет — нечего и показывать, добавить можно в «Плане»
    const open = st.open.has(b.k);
    return html`<div class="card flush fc-block ${open ? "open" : ""}">
      <div class="fc-head ${wideAmt(c.tot[b.k])}" data-act="toggle" data-k="${b.k}" role="button"><span class="sign-ico ${b.sign > 0 ? "p" : "m"}">${b.sign > 0 ? "+" : "−"}</span>
        <span class="t">${b.title}<small>${items.length} · ${b.sub}</small></span><span class="fc-tail">${amt(b.sign * c.tot[b.k], { round: true })}${addable ? html`<button class="icon-btn fc-add" data-act="add" data-k="${b.k}" aria-label="Добавить ${addable}">${ico("plus", { size: 20 })}</button>` : ""}<span class="chev">${ico("chevD", { size: 18 })}</span></span></div>
      <div class="fc-body">${!items.length ? html`<div class="row no-lead fc-empty"><div class="row-main"><div class="row-sub">Пока пусто — «+» добавит ${addable}</div></div></div>` : ""}${items.map(it => {
        const on = included(it);
        const unknown = it.ref.entity === "purchase" && amountOf(it) === 0;
        // «Асанов Бакыт — вернёт около 5-го, вместе с зарплатой» → имя в заголовок, слова — в подпись
        const [title, ...restT] = it.ref.entity === "promise" ? it.title.split(" — ") : [it.title];
        const sub = [restT.join(" — ") || null, it.date ? (it.status === "expected" || it.status === "open" ? fmtWindowFor(it) : fmtDate(it.date)) : null,
          it.currency === "USD" ? `$${fmtNum(it.amount)}` : null, unknown ? "сумма неизвестна" : null].filter(Boolean).join(" · ");
        const editable = ["expected_income", "obligation", "purchase"].includes(it.ref.entity) || ["promise", "person"].includes(it.ref.entity);
        // доход уже пришёл: он в остатках счетов, а не в «ждём» — не пустая галочка (выглядело как «снялась»), а «✓ пришло» и «вернуть»
        // S2: у доходов одна логика — кружок «ждём» → нажал → «пришло» (куда, сколько) → зелёная галочка;
        // нажал галочку → «вернуть в ожидаемые». «Учитывать в прогнозе» — внутри карточки дохода.
        if (it.ref.entity === "expected_income") {
          const got = it.status === "received";
          const counted = entityValue("expected_income", it.ref.id, "include_in_forecast", vers[`expected_income:${it.ref.id}`]?.include_in_forecast ?? true);
          const where = it.to_savings ? (got ? "в отложенном" : "→ в отложенное") : got ? (on ? "в сумме месяца" : "учтено в остатках") : counted ? null : "не в прогнозе";
          const cap = [got ? "пришло" : null, where, sub || null].filter(Boolean).join(" · ");
          return html`<div class="row fc-item ${got ? "got" : ""} ${!got && !counted ? "off" : ""} ${it.to_savings ? "to-sav" : ""}" data-act="edit" data-key="${it.ref.entity}:${it.ref.id}" role="button">
            <div class="row-lead">${got
              ? html`<button type="button" class="check-btn" data-act="unreceive" data-id="${it.ref.id}" aria-label="Пришло — вернуть в ожидаемые"><span class="check-got">${ico("check", { size: 16, stroke: 3 })}</span></button>`
              : html`<button type="button" class="check-btn" data-act="got" data-id="${it.ref.id}" aria-label="Отметить «пришло»"><span class="check-wait"></span></button>`}</div>
            <div class="row-main"><div class="row-title">${title}</div>${cap ? html`<div class="row-sub">${cap}</div>` : ""}</div>
            <div class="row-side">${amt(b.sign * amountOf(it), { color: b.sign > 0 && (on || (got && !it.to_savings)) })}</div></div>`;
        }
        return html`<div class="row fc-item ${on ? "" : "off"} ${it.ref.entity === "person" ? "debtor" : ""}" ${editable ? raw(`data-act="edit" data-key="${it.ref.entity}:${it.ref.id}" role="button"`) : ""}>
          <div class="row-lead"><button type="button" class="check-btn" data-act="inc" data-key="${keyOf(it)}" aria-pressed="${on ? "true" : "false"}" aria-label="Учитывать в прогнозе"><span class="check ${on ? "on" : ""}">${ico("check", { size: 16, stroke: 3 })}</span></button></div>
          <div class="row-main"><div class="row-title">${title}</div>${sub ? html`<div class="row-sub">${sub}</div>` : ""}</div>
          <div class="row-side">${unknown ? html`<button class="btn btn-sm btn-soft" data-act="purchase-amount" data-id="${it.ref.id}">сумма</button>` : amt(b.sign * amountOf(it), { color: b.sign > 0 })}</div></div>`;
      })}${b.k === "returns" ? html`<div class="row no-lead fc-all"><div class="row-main"><div class="row-title">Всего ${money(c.owedAll, { round: true })}</div>
        <div class="row-sub">${c.notCounted > 0 ? html`сейчас учтено ${money(c.tot.returns, { round: true })}` : "учтены все"}</div></div>
        <button type="button" class="btn btn-sm btn-soft" data-act="debts-all">${c.notCounted > 0 ? "Отметить всех" : "Снять всех"}</button></div>` : ""}${addable ? html`<button type="button" class="fc-add-row" data-act="add" data-k="${b.k}">${ico("plus", { size: 18 })} Добавить ${addable}</button>` : ""}</div></div>`;
  }
  // Решение 9 (владелец 2026-12-06): остатки счетов выключены из прогноза специально — тихая серая строка, без
  // призыва включить. Текст даёт ядро (FM: fc.balances_note); на старом ядре считаем сами по счетам.
  function balancesNote() {
    if ("balances_note" in fc) return fc.balances_note || "";
    if ((fc.warnings || []).some(w => BAL_OFF_CODES.has(w.code))) return "Остатки счетов не учитываются";
    const accs = (S.meta?.accounts || []).filter(a => !a.is_archived && a.kind !== "credit_card");
    return accs.length > 0 && accs.every(a => !entityValue("account", a.id, "in_forecast", a.in_forecast)) ? "Остатки счетов не учитываются" : "";
  }
  function fmtWindowFor(it) {
    const cal = { expected_income: "income", promise: "promise" }[it.ref.entity];
    const src = vers[`${it.ref.entity}:${it.ref.id}`];
    if (src?.window_from) return fmtWindow(src.window_from, src.window_to);
    if (src?.due_from) return fmtWindow(src.due_from, src.due_to);
    return fmtDate(it.date);
  }
  function draw() { render(el, view()); }
  // после правки из листа — пересчитать прогноз с сервера (с ядром) и сразу показать оверлей
  // тихо сверить прогноз с сервером: одна перезагрузка на серию изменений, экран меняется точечно (render → morph)
  let syncT = 0;
  function syncSoon(ms = 500) { clearTimeout(syncT); syncT = setTimeout(() => load({ silent: true }), ms); }
  function reloadSoon() { draw(); invalidate("forecast", "incomes", "purchases", "obligations"); syncSoon(700); }
  /** «Отложил» по умолчанию = остаток счёта-копилки (копилка, иначе крипто — по виду счёта из базы). */
  function savedDefault() {
    if (fc.saved_source === "savings_balance") return fc.saved;
    const sa = savingsAccount();
    const by = sa && (fc.balances?.items || []).find(it => it.ref.entity === "account" && it.ref.id === sa.id);
    return by ? by.amount_kgs : 0;
  }
  function savedIsDefault() {
    const sv = entityValue("month_plan", month, "saved_amount", undefined);
    return sv === null || (sv === undefined && fc.saved_source === "savings_balance");
  }
  function savedSheet() {
    const c = calc();
    const s = openSheet({
      title: fc.savings ? "Не трогаю в этом месяце" : "Сколько отложил",
      body: html`<label class="field"><span class="field-label">Из денег ${fmtMonth(month).toLowerCase()} — не трогаю</span>
          <input class="input input-lg" name="v" inputmode="decimal" value="${c.saved ? toInput(c.saved) : ""}"></label>
        <p class="field-hint">«Можно тратить» = (а) − отложил. По умолчанию отложенное = остаток «${savingsAccount()?.name || "копилки"}» (${money(savedDefault(), { round: true })}).</p>
        <button class="btn btn-primary btn-lg btn-block" data-ok>Сохранить</button>
        ${savedIsDefault() ? "" : html`<button class="btn btn-block" data-reset>${ico("refresh", { size: 18 })} Сбросить к остатку «${savingsAccount()?.name || "копилки"}»</button>`}`,
    });
    const put = async (val, msg) => {
      await entityPatch("month_plan", month, { saved_amount: val }, { method: "PUT", path: `months/${month}/plan`, body: { saved_amount: val }, label: "отложил" });
      tg.haptic("success"); toast(msg); s.close(); draw();
    };
    s.body.querySelector("[data-ok]").onclick = () => { const v = parseAmount(s.body.querySelector("[name=v]").value) || 0; put(v, `Отложил ${money(v, { round: true })}`); };
    s.body.querySelector("[data-reset]")?.addEventListener("click", () => put(null, `Отложенное = остаток «${savingsAccount()?.name || "копилки"}»`));
  }

  /** Галочка «учитывать»: сразу на экране, сервер — через очередь. */
  function setIncluded(ent, id, now) {
    const f = field[ent];
    const path = { expected_income: "incomes", promise: "promises", purchase: "purchases", obligation: "obligations", account: "accounts", person: "people" }[ent];
    return entityPatch(ent, id, { [f]: now }, { path: `${path}/${id}`, body: { version: vers[`${ent}:${id}`].version, [f]: now }, label: now ? "учитывать в прогнозе" : "не учитывать в прогнозе" });
  }

  on(el, "click", "[data-act]", async (b, e) => {
    const a = b.dataset.act;
    if (a === "reload") load();
    if (a === "toggle") { const k = b.dataset.k; st.open.has(k) ? st.open.delete(k) : st.open.add(k); tg.haptic("select"); draw(); }
    if (a === "variant") { st.variant = b.dataset.v; localStorage.setItem("onhand_variant", st.variant); tg.haptic("select"); draw(); }
    if (a === "add") {
      const k = b.dataset.k, done = { onDone: reloadSoon, month };
      if (k === "incomes") incomeSheet(null, done);
      if (k === "obligations") obligationSheet(null, done);
      if (k === "purchases") purchaseSheet(null, done);
      return;
    }
    if (a === "recv") { // FM T4-4: доход уже записан — привязать его к ожиданию (новую запись не создаём)
      const src = vers["expected_income:" + b.dataset.id];
      if (src) await linkReceived(applyEntity("expected_income", src), Number(b.dataset.op), b.dataset.day ? fmtDate(b.dataset.day) : "", { onDone: reloadSoon });
      return;
    }
    if (a === "got") {
      const src = vers["expected_income:" + b.dataset.id];
      if (src) receiveSheet(applyEntity("expected_income", src), { onDone: reloadSoon });
      return;
    }
    if (a === "unreceive") {
      const src = vers["expected_income:" + b.dataset.id];
      if (src) await unreceiveIncome(applyEntity("expected_income", src), { onDone: reloadSoon });
      return;
    }
    if (a === "edit") {
      const [ent, idS] = b.dataset.key.split(":"); const src = vers[b.dataset.key]; const done = { onDone: reloadSoon, month };
      if (ent === "expected_income" && src) return incomeSheet(applyEntity("expected_income", src), done);
      if (ent === "obligation" && src) return obligationSheet(applyEntity("obligation", src), done);
      if (ent === "purchase" && src) return purchaseSheet(applyEntity("purchase", src), done);
      if (ent === "person") return ctx.go(`#/person/${idS}`);
      if (ent === "promise" && src) return ctx.go(`#/person/${src.person_id}`);
      return;
    }
    if (a === "inc") {
      if (e.target.closest("[data-act=purchase-amount]")) return;
      const [ent, idS] = b.dataset.key.split(":"); const id = Number(idS);
      const item = BLOCKS.flatMap(x => fc[x.k]?.items || []).find(it => keyOf(it) === b.dataset.key);
      const now = !included(item);
      tg.haptic("select");
      if (field[ent] && vers[b.dataset.key]) await setIncluded(ent, id, now);
      else {
        st.local[b.dataset.key] = now; // обязательные и кредитка — только в этом расчёте
        if (!now) toast(ent === "obligation" ? "Не учитываю в этом расчёте. Оплачено — отметь в Плане." : "Не учитываю в этом расчёте", { timeout: 3000 });
      }
      draw();
    }
    if (a === "debts-all") {
      const items = (fc.returns?.items || []).filter(it => !gone(it) && vers[`${it.ref.entity}:${it.ref.id}`]);
      const now = items.some(it => !included(it));
      tg.haptic("select");
      for (const it of items) if (included(it) !== now) await setIncluded(it.ref.entity, it.ref.id, now);
      draw();
    }
    if (a === "saved") savedSheet();
    if (a === "sav-inc") {                    // S1: настройка ядра; экран меняется сразу (оверлей), прогноз — тихо
      const v = !savingsOn();
      await entityPatch("settings", 1, { forecast_include_savings: v }, { path: "settings", label: "отложенное в сумме" });
      if (S.meta?.settings) S.meta.settings.forecast_include_savings = v;
      tg.haptic("select"); toast(v ? "Отложенное учитывается в сумме" : "Отложенное не входит в сумму");
      draw(); invalidate("forecast"); syncSoon(700);
    }
    if (a === "purchase-amount") {
      const id = Number(b.dataset.id);
      const src = vers["purchase:" + id];
      const v = await promptSheet({ title: src?.title || "Покупка", label: "Сколько примерно стоит, сом", value: "", hint: "Попадёт в прогноз как расход этого месяца." });
      const amtV = parseAmount(v);
      if (!amtV) return;
      await entityPatch("purchase", id, { amount: amtV }, { path: `purchases/${id}`, body: { version: src?.version || 1, amount: amtV }, label: "сумма покупки" });
      fc.warnings = (fc.warnings || []).filter(w => !(w.ref?.entity === "purchase" && w.ref.id === id));
      toast("Сумма записана"); draw();
    }
    if (a === "rate") rateSheet();
  });

  function rateSheet() {
    const r = vers.rates;
    const s = openSheet({
      title: "Курс доллара",
      body: html`<div class="card list flush">
          ${row({ title: "Действует сейчас", side: html`<b>${fmtRate(fc.rate.rate_e4)}</b>`, sub: fc.rate.source === "manual" ? `ручной с ${fmtDate(fc.rate.date)}` : fc.rate.source === "nbkr" ? `НБКР на ${fmtDate(fc.rate.date)}` : "по умолчанию", cls: "no-lead" })}
          ${row({ title: "Нацбанк (НБКР)", side: r?.nbkr ? html`<b>${fmtRate(r.nbkr.rate_e4)}</b>` : html`<span class="muted">нет данных</span>`, sub: r?.nbkr ? `на ${fmtDate(r.nbkr.date)}` : "обновится автоматически", cls: "no-lead" })}
        </div>
        <label class="field"><span class="field-label">Задать вручную (перекрывает НБКР с сегодняшнего дня)</span><input class="input input-lg" name="rate" inputmode="decimal" placeholder="87,3" value="${fc.rate.source === "manual" ? fmtRate(fc.rate.rate_e4) : ""}"></label>
        <button class="btn btn-primary btn-lg btn-block" data-r="set">Сохранить курс</button>
        <div class="btn-row"><button class="btn" data-r="refresh">${ico("refresh", { size: 18 })} Обновить НБКР</button>${fc.rate.source === "manual" ? html`<button class="btn btn-danger-soft" data-r="off">Вернуть НБКР</button>` : ""}</div>`,
    });
    on(s.body, "click", "[data-r]", async b => {
      const k = b.dataset.r;
      if (k === "set") {
        const v = parseAmount(s.body.querySelector("[name=rate]").value);
        if (!v || v < 1000 || v > 100000) { toast("Курс выглядит странно", { kind: "err" }); return; }
        const e4 = v * 100;
        await apiSend("PUT", "rates/manual", { date: todayStr(), currency: "USD", rate_e4: e4 }, { label: "ручной курс" });
        fc.rate = { date: todayStr(), currency: "USD", rate_e4: e4, source: "manual" };
        rescaleUsd(e4);
        toast(`Курс ${fmtRate(e4)} — ручной`); s.close(); draw();
      }
      if (k === "off") { await apiSend("DELETE", `rates/manual?date=${fc.rate.date}`, null, { label: "вернуть НБКР" }); toast("Ручной курс выключен — пересчитаю"); s.close(); invalidate("forecast", "rates", "meta"); load(); }
      if (k === "refresh") { await apiSend("POST", "rates/refresh", null, { label: "обновить курс" }); toast("Запросил курс НБКР"); s.close(); invalidate("forecast", "rates"); setTimeout(load, 600); }
    });
  }
  /** Пересчитать строки в $ по новому курсу (до ответа сервера). */
  function rescaleUsd(e4) {
    BLOCKS.forEach(b => (fc[b.k]?.items || []).forEach(it => { if (it.currency === "USD" && it.amount != null) it.amount_kgs = Math.round(it.amount * e4 / 10000); }));
    if (S.meta) S.meta.rate = { ...S.meta.rate, rate_e4: e4, source: "manual" };
  }

  // изменение в очереди/оверлее (отправлено, ответ сервера, откат) — сразу рисуем оверлей и тихо подтягиваем свежий прогноз,
  // чтобы к моменту, когда оверлей уберут, в fc уже было то же значение (раньше через ~4 с галочка «отскакивала»)
  const offCh = onChange(() => { if (!fc) return; draw(); syncSoon(); });
  // вернулся на вкладку / очередь опустела / прошло 5 минут — прогноз перечитывается (кэш сброшен store.staleNow)
  const offStale = onStale(() => load({ silent: true }));
  load();
  return () => { offCh(); offStale(); clearTimeout(syncT); seq++; };
}
