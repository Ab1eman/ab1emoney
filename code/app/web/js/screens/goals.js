// Цели накоплений (волна 6, п. 1; контракт §4.20): список с прогрессом, добавить / изменить / «Готово» / «Бросить» / удалить.
// Источник накопленного: «Отложил» с даты начала (source=savings) или остаток выбранного счёта (balance).
// Цели с «учитывать в прогнозе» уменьшают «Можно тратить» на «На руках» (ядро вычитает per_month текущего месяца).
import { html, render, ico, row, badge, seg, on, toast, openSheet, confirmSheet, empty, bar, toggle } from "../ui.js";
import { money, fmtNum, fmtDate, parseAmount, toInput, todayStr, uuid, days } from "../format.js";
import { accounts, S } from "../store.js";
import { apiGet, apiDirect, isMock, invalidate } from "../api.js";
import { topbar, accIcon } from "./common.js";
import { readOnly } from "../accounts.js";
import { tg } from "../tg.js";

const why = e => e?.details?.fields ? Object.values(e.details.fields)[0] : e?.status === 0 ? "Нет связи — ничего не отправлено" : e?.message || "Не получилось";

export async function mount(el, params, ctx) {
  let items = null, err = null, showDone = false;
  async function load() {
    try { items = (await apiGet("goals", {}, { fresh: true })).items || []; err = null; }
    catch (e) { err = e; }
    draw();
  }
  async function write(method, path, body, okMsg) {
    if (isMock()) { toast("На моках цели не сохраняются — нужно ядро", { kind: "err" }); return null; }
    try {
      const r = await apiDirect(method, path, body);
      invalidate("goals", "forecast");
      if (okMsg) toast(okMsg, { timeout: 1800 });
      tg.haptic?.("success");
      await load();
      return r ?? {};
    } catch (e) { toast(why(e), { kind: "err", timeout: 4500 }); throw e; }
  }

  function card(g) {
    const done = g.status !== "active";
    const sub = done ? (g.status === "done" ? "достигнута" : "брошена")
      : g.reached ? "собрано — можно отметить «Готово»"
      : g.due_date ? `до ${fmtDate(g.due_date)} · ${days(Math.max(0, g.days_left ?? 0))}${g.per_month ? ` · ≈ ${money(g.per_month, { round: true })} в месяц` : ""}`
      : "без срока";
    return html`<button class="card goal ${done ? "done" : ""}" data-act="edit" data-id="${g.id}" style="text-align:left">
      <div class="goal-head"><span class="goal-ico">${ico(g.reached || g.status === "done" ? "checkCircle" : "target", { size: 20 })}</span>
        <span class="goal-title">${g.title}</span>
        ${g.include_in_forecast && !done ? badge("в прогнозе", "accent") : ""}</div>
      <div class="goal-sum"><b>${fmtNum(g.saved, { decimals: 0 })}</b> из ${money(g.amount, { round: true })} <span class="muted">· ${g.percent}%</span></div>
      ${bar(Math.min(100, g.percent), { state: g.reached || g.status === "done" ? "ok" : "accent" })}
      <div class="row-sub goal-sub">${sub}${g.source === "balance" ? ` · остаток «${S.acc.get(g.account_id)?.name || "счёта"}»` : ""}</div>
    </button>`;
  }
  function view() {
    const act = (items || []).filter(g => g.status === "active"), old = (items || []).filter(g => g.status !== "active");
    return html`${topbar({ title: "Цели", back: true, actions: readOnly() ? "" : html`<button class="icon-btn" data-act="add" aria-label="Новая цель">${ico("plus")}</button>` })}<div class="screen goals">
      ${err ? html`<div class="card">${empty({ emoji: "📡", title: err.status === 404 ? "Цели пока недоступны" : "Не загрузилось", text: err.status === 404 ? "Нужна новая версия сервера." : why(err), action: html`<button class="btn" data-act="reload">Повторить</button>` })}</div>`
        : items === null ? html`<div class="card"><p class="muted">Загружаю…</p></div>`
        : !items.length ? html`<div class="card">${empty({ emoji: "🎯", title: "Целей пока нет", text: "Например: ноутбук 60 000 к февралю — приложение посчитает, сколько откладывать в месяц.", action: readOnly() ? "" : html`<button class="btn btn-primary" data-act="add">Добавить цель</button>` })}</div>`
        : html`${act.map(card)}
          ${old.length ? html`<button class="link-btn" data-act="toggle-done" style="align-self:flex-start">${showDone ? "Скрыть" : "Показать"} завершённые · ${old.length}</button>${showDone ? old.map(card) : ""}` : ""}`}
      <p class="field-hint" style="padding:0 4px">Цели «в прогнозе» уменьшают «Можно тратить» на «На руках»: в этом месяце нужно отложить столько, чтобы успеть к сроку.</p>
    </div>`;
  }
  function draw() { render(el, view()); }

  function goalSheet(g) {
    const isNew = !g;
    const accs = accounts();
    const st = { source: g?.source || "savings", acc: g?.account_id || accs.find(a => a.kind === "savings" || a.kind === "crypto")?.id || accs[0]?.id || null, inf: g ? !!g.include_in_forecast : true };
    const s = openSheet({
      title: isNew ? "Новая цель" : g.title, full: !isNew,
      body: html`<label class="field"><span class="field-label">Цель</span><input class="input input-lg" name="title" maxlength="80" value="${g?.title || ""}" placeholder="Ноутбук, подушка, поездка…" autocomplete="off"></label>
        <div class="form-2"><label class="field"><span class="field-label">Сумма, сом</span><input class="input input-lg" name="amount" inputmode="decimal" value="${g ? toInput(g.amount) : ""}"></label>
          <label class="field"><span class="field-label">К дате (необязательно)</span><input class="input" type="date" name="due" value="${g?.due_date || ""}" min="${todayStr()}"></label></div>
        <div class="field"><span class="field-label">Сколько уже собрано — считать по</span>${seg("source", [{ value: "savings", label: "«Отложил»" }, { value: "balance", label: "остатку счёта" }], st.source)}</div>
        <div data-src></div>
        ${toggle("inf", st.inf, { label: "Учитывать в прогнозе", sub: "откладывать в месяц — минус из «Можно тратить»" })}
        <label class="field"><span class="field-label">Заметка</span><input class="input" name="note" value="${g?.note || ""}" autocomplete="off"></label>
        ${readOnly() ? "" : html`<button class="btn btn-primary btn-lg btn-block" data-ok>${isNew ? "Добавить" : "Сохранить"}</button>`}
        ${!isNew && !readOnly() ? html`${g.status === "active" ? html`<div class="btn-row"><button class="btn btn-soft" data-status="done">${ico("check", { size: 18 })} Готово</button><button class="btn" data-status="dropped">Бросить</button></div>`
          : html`<button class="btn btn-block" data-status="active">${ico("undo", { size: 18 })} Вернуть в активные</button>`}
          <button class="btn btn-danger-soft btn-block" data-del>${ico("trash", { size: 18 })} Удалить</button>` : ""}`,
    });
    const src = () => render(s.body.querySelector("[data-src]"), st.source === "balance"
      ? html`<div class="field"><span class="field-label">Счёт</span><div class="chips wrap">${accs.map(a => html`<button type="button" class="chip ${st.acc === a.id ? "on" : ""}" data-acc="${a.id}"><span class="chip-emoji">${accIcon(a.kind)}</span><span class="chip-l">${a.name}</span></button>`)}</div></div>`
      : html`<label class="field"><span class="field-label">Считать «Отложил» с</span><input class="input" type="date" name="start" value="${g?.start_date || todayStr().slice(0, 8) + "01"}"></label>`);
    src();
    on(s.body, "click", "[data-seg=source] .seg-btn", b => { st.source = b.dataset.val; s.body.querySelectorAll("[data-seg=source] .seg-btn").forEach(x => x.classList.toggle("on", x === b)); src(); });
    on(s.body, "click", "[data-acc]", b => { st.acc = Number(b.dataset.acc); src(); });
    s.body.querySelector("[name=inf]")?.addEventListener("change", e => { st.inf = e.target.checked; });
    s.body.querySelector("[data-ok]")?.addEventListener("click", async () => {
      const title = s.body.querySelector("[name=title]").value.trim();
      const amount = parseAmount(s.body.querySelector("[name=amount]").value);
      if (!title) { toast("Как назвать цель?", { kind: "err" }); return; }
      if (!amount || amount <= 0) { toast("Нужна сумма цели", { kind: "err" }); return; }
      if (st.source === "balance" && !st.acc) { toast("Выбери счёт", { kind: "err" }); return; }
      const body = { title, amount, due_date: s.body.querySelector("[name=due]").value || null, source: st.source, include_in_forecast: st.inf,
        note: s.body.querySelector("[name=note]").value.trim() || null };
      if (st.source === "balance") body.account_id = st.acc; else { body.account_id = null; body.start_date = s.body.querySelector("[name=start]")?.value || null; }
      try {
        if (isNew) await write("POST", "goals", { client_id: uuid(), ...body }, "Цель добавлена");
        else await write("PATCH", `goals/${g.id}`, { version: g.version, ...body }, "Сохранил");
        s.close();
      } catch {}
    });
    on(s.body, "click", "[data-status]", async b => {
      try { await write("PATCH", `goals/${g.id}`, { version: g.version, status: b.dataset.status }, b.dataset.status === "done" ? "Цель достигнута 🎉" : b.dataset.status === "dropped" ? "Цель брошена" : "Цель снова активна"); s.close(); } catch {}
    });
    s.body.querySelector("[data-del]")?.addEventListener("click", async () => {
      if (!(await confirmSheet({ title: `Удалить цель «${g.title}»?`, text: "Отложенные деньги и записи не трогаются — удаляется только цель.", ok: "Удалить", danger: true }))) return;
      try { await write("DELETE", `goals/${g.id}`, null, "Цель удалена"); s.close(); } catch {}
    });
  }

  on(el, "click", "[data-act]", b => {
    const a = b.dataset.act;
    if (a === "reload") { items = null; draw(); load(); }
    if (a === "add") goalSheet(null);
    if (a === "toggle-done") { showDone = !showDone; draw(); }
    if (a === "edit") { const g = (items || []).find(x => x.id === Number(b.dataset.id)); if (g) goalSheet(g); }
  });
  draw();
  load();
}
