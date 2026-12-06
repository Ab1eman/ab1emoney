// Первый запуск (отзыв владельца №26 — приложение будут разворачивать друзья): мастер «счета → бот → курс» при пустой
// базе. Ядро само заводит категории и «Наличные» (§4.18) и говорит в meta.setup: needed — пока нет ни остатков, ни записей;
// accounts / bot / rate — что уже сделано. Мастер можно пропустить; открыть снова — Настройки → «Первый запуск».
import { html, render, ico, row, badge, seg, on, toast, openSheet, promptSheet } from "../ui.js";
import { fmtRate, money, parseAmount, todayStr } from "../format.js";
import { S, accounts, loadMeta } from "../store.js";
import { apiDirect, invalidate, isMock } from "../api.js";
import { accIcon } from "./common.js";
import { tg } from "../tg.js";

const KINDS = [
  { value: "debit_card", label: "Карта" }, { value: "credit_card", label: "Кредитка" }, { value: "bank", label: "Банк" },
  { value: "cash", label: "Наличные" }, { value: "crypto", label: "Крипто" }, { value: "savings", label: "Копилка" },
];
const STEPS = ["Счета", "Бот", "Курс"];
const why = e => (e?.status === 0 ? "Нет связи — ничего не сохранено" : e?.status === 403 ? "Из Телеграма это менять нельзя — откройте в браузере" : e?.message || "Не получилось");

/** Нужно ли показать мастер при запуске (зовёт app.js). */
export function setupNeeded() {
  return !!S.meta?.setup?.needed && !isMock() && localStorage.getItem("setup_skipped") !== "1";
}

export async function mount(el, params, ctx) {
  let step = Math.min(2, Number(params.step) || 0);
  const done = () => S.meta?.setup || {};

  function view() {
    return html`<div class="screen setup">
      <div class="setup-head">
        <img src="icons/icon.svg" alt="" width="44" height="44">
        <div><div class="setup-title">Добро пожаловать в Абли Мани</div><div class="row-sub">Три коротких шага — потом сразу можно записывать траты</div></div>
      </div>
      <ol class="setup-steps">${STEPS.map((s, i) => html`<li class="${i === step ? "on" : ""} ${(i === 0 && done().accounts) || (i === 1 && done().bot) || (i === 2 && done().rate) ? "ok" : ""}">
        <button type="button" data-step="${i}"><span class="n">${(i === 0 && done().accounts) || (i === 1 && done().bot) || (i === 2 && done().rate) ? ico("check", { size: 14 }) : i + 1}</span>${s}</button></li>`)}</ol>
      ${step === 0 ? stepAccounts() : step === 1 ? stepBot() : stepRate()}
      <div class="setup-nav">
        ${step > 0 ? html`<button class="btn" data-act="prev">${ico("chevL", { size: 18 })} Назад</button>` : html`<button class="btn btn-ghost" data-act="skip">Пропустить</button>`}
        ${step < 2 ? html`<button class="btn btn-primary" data-act="next">Дальше ${ico("chevR", { size: 18 })}</button>` : html`<button class="btn btn-primary" data-act="finish">${ico("check", { size: 18 })} Готово</button>`}
      </div>
    </div>`;
  }
  function stepAccounts() {
    return html`<div class="card">
      <div class="card-head"><span class="card-title">Где лежат деньги</span></div>
      <p class="field-hint" style="margin:0 0 8px">Добавьте карты, кредитку, банк, криптосчёт — и сколько на них сейчас. Остаток можно поправить потом в Настройках.</p>
      <div class="list">${accounts().map(a => row({ lead: html`<span class="acc-ico acc-${a.kind}">${accIcon(a.kind)}</span>`, title: a.name,
        sub: a.kind === "credit_card" ? `Кредитка · использовано ${money(Math.abs(a.balance || 0), { round: true })}${a.credit_limit ? ` из ${money(a.credit_limit, { round: true })}` : ""}` : `${KINDS.find(k => k.value === a.kind)?.label || a.kind} · ${a.currency === "USD" ? "$" : "сом"}${a.balance_as_of ? ` · ${money(a.balance, { cur: a.currency })}` : " · остаток не задан"}`,
        side: a.balance_as_of ? "" : html`<button class="btn btn-sm btn-soft" data-act="bal" data-id="${a.id}">Остаток</button>` }))}</div>
      <button class="btn btn-block btn-soft" data-act="add-acc" style="margin-top:10px">${ico("plus", { size: 18 })} Добавить счёт</button>
    </div>`;
  }
  function stepBot() {
    return html`<div class="card">
      <div class="card-head"><span class="card-title">Телеграм-бот</span>${done().bot ? badge("подключён", "pos") : ""}</div>
      <p class="field-hint" style="margin:0 0 8px">Бот принимает траты сообщением («350 кофе»), присылает сводку и открывает приложение прямо в Телеграме. Нужен токен от @BotFather и ваш Telegram id (@userinfobot).</p>
      <button class="btn btn-block" data-act="bot">${ico("bot", { size: 18 })} ${done().bot ? "Открыть настройки бота" : "Подключить бота"}</button>
      <p class="field-hint" style="margin:8px 0 0">Можно позже: Настройки → Телеграм.</p>
    </div>`;
  }
  function stepRate() {
    const r = S.meta?.rate || {};
    return html`<div class="card">
      <div class="card-head"><span class="card-title">Курс доллара</span>${done().rate ? badge("есть", "pos") : ""}</div>
      <p class="field-hint" style="margin:0 0 8px">Нужен для трат и доходов в $. Берётся из Нацбанка КР каждый день; можно поставить свой.</p>
      <div class="setup-rate"><b>$1 = ${fmtRate(r.rate_e4 || S.meta?.settings?.fallback_rate_e4 || 873000)}</b><span class="row-sub">${r.source === "nbkr" ? "НБКР" : r.source === "manual" ? "ручной" : "по умолчанию"}</span></div>
      <div class="btn-row" style="margin-top:10px"><button class="btn btn-sm" data-act="nbkr">${ico("refresh", { size: 16 })} Взять у НБКР</button>
        <button class="btn btn-sm btn-soft" data-act="manual">Поставить свой</button></div>
    </div>`;
  }
  function draw() { render(el, view()); }
  async function refresh() { invalidate(); await loadMeta({ fresh: true }); draw(); }

  function addAccountSheet() {
    const st = { kind: "debit_card", cur: "KGS" };
    const s = openSheet({
      title: "Новый счёт",
      body: html`<label class="field"><span class="field-label">Название</span><input class="input" data-n placeholder="Например: Карта банка, Кредитка, Копилка" maxlength="40"></label>
        <div class="field"><span class="field-label">Вид</span><div data-kinds class="kinds-grid"></div></div>
        <div class="field"><span class="field-label">Валюта</span><div data-cur></div></div>
        <label class="field"><span class="field-label">Сколько на счёте сейчас</span><input class="input" data-b inputmode="decimal" placeholder="0"></label>
        <div data-credit></div>
        <button class="btn btn-primary btn-block" data-ok>Добавить</button>`,
    });
    const paint = () => {
      render(s.body.querySelector("[data-kinds]"), seg("kind", KINDS, st.kind));
      render(s.body.querySelector("[data-cur]"), seg("cur", [{ value: "KGS", label: "сом" }, { value: "USD", label: "$" }], st.cur));
      render(s.body.querySelector("[data-credit]"), st.kind === "credit_card" ? html`
        <label class="field"><span class="field-label">Кредитный лимит</span><input class="input" data-lim inputmode="decimal" placeholder="100 000"></label>
        <label class="field"><span class="field-label">Сколько из лимита использовано сейчас</span><input class="input" data-used inputmode="decimal" placeholder="0"></label>
        <label class="field"><span class="field-label">Комиссия за перевод с кредитки, %</span><input class="input" data-fee inputmode="decimal" value="3"></label>` : "");
      const b = s.body.querySelector("[data-b]").closest(".field");
      b.hidden = st.kind === "credit_card";
    };
    paint();
    on(s.body, "click", "[data-seg=kind] .seg-btn", b => { st.kind = b.dataset.val; if (st.kind === "crypto") st.cur = "USD"; paint(); });
    on(s.body, "click", "[data-seg=cur] .seg-btn", b => { st.cur = b.dataset.val; paint(); });
    s.body.querySelector("[data-ok]").onclick = async () => {
      const name = s.body.querySelector("[data-n]").value.trim();
      if (!name) return toast("Напишите название", { kind: "err" });
      const credit = st.kind === "credit_card";
      const lim = credit ? parseAmount(s.body.querySelector("[data-lim]").value) : null;
      const used = credit ? parseAmount(s.body.querySelector("[data-used]").value) || 0 : 0;
      const fee = credit ? Number(String(s.body.querySelector("[data-fee]").value || "0").replace(",", ".")) : 0;
      const bal = credit ? -used : parseAmount(s.body.querySelector("[data-b]").value);
      const body = { code: `acc_${Date.now().toString(36)}`, name, kind: st.kind, currency: st.cur, ...(credit ? { credit_limit: lim || null, transfer_fee_bp: Math.round((Number.isFinite(fee) ? fee : 0) * 100) } : {}) };
      const btn = s.body.querySelector("[data-ok]"); btn.disabled = true;
      try {
        const r = await apiDirect("POST", "accounts", body);
        const acc = r?.data ?? r;
        if (acc?.id && bal !== null && bal !== undefined) await apiDirect("POST", `accounts/${acc.id}/snapshots`, { balance: bal });
        s.close(); toast(`«${name}» добавлен`); tg.haptic?.("success");
        await refresh();
      } catch (e) { toast(why(e), { kind: "err" }); btn.disabled = false; }
    };
  }

  on(el, "click", "[data-step]", b => { step = Number(b.dataset.step); ctx.setParams?.({ step }); draw(); });
  on(el, "click", "[data-act]", async b => {
    const a = b.dataset.act;
    if (a === "next" || a === "prev") { step += a === "next" ? 1 : -1; ctx.setParams?.({ step }); draw(); }
    if (a === "skip") { localStorage.setItem("setup_skipped", "1"); ctx.go("#/quick"); }
    if (a === "finish") { localStorage.setItem("setup_skipped", "1"); toast("Готово — можно записывать"); ctx.go("#/quick"); }
    if (a === "add-acc") addAccountSheet();
    if (a === "bal") {
      const acc = S.acc.get(Number(b.dataset.id));
      const v = await promptSheet({ title: `Остаток: ${acc?.name || ""}`, label: "Сколько на счёте сейчас", value: "", inputmode: "decimal" });
      const n = parseAmount(v);
      if (v === null || v === undefined || (n === null && v !== "0")) return;
      try { await apiDirect("POST", `accounts/${acc.id}/snapshots`, { balance: n || 0 }); toast("Остаток записан"); await refresh(); } catch (e) { toast(why(e), { kind: "err" }); }
    }
    if (a === "bot") ctx.go("#/telegram");
    if (a === "nbkr") { try { await apiDirect("POST", "rates/refresh"); toast("Курс НБКР обновлён"); await refresh(); } catch (e) { toast(why(e), { kind: "err" }); } }
    if (a === "manual") {
      const v = await promptSheet({ title: "Свой курс", label: "Сом за $1, например 87,3", value: "", inputmode: "decimal" });
      const n = Number(String(v || "").replace(",", "."));
      if (!v || !Number.isFinite(n) || n <= 0) return;
      try { await apiDirect("PUT", "rates/manual", { date: todayStr(), currency: "USD", rate_e4: Math.round(n * 10000) }); toast("Курс записан"); await refresh(); } catch (e) { toast(why(e), { kind: "err" }); }
    }
  });
  draw();
}
