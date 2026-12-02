// Бюджет по группам «план против факта» (волна 6, п. 3; контракт §4.22): карточка для «Месяца» и «Плана»,
// шторка правки сумм по группам и «как в прошлом месяце». Мягко: перерасход — предупреждение, запись не блокируется.
import { html, ico, bar, toast, openSheet, on } from "./ui.js";
import { money, fmtNum, parseAmount, toInput, fmtMonth } from "./format.js";
import { expenseGroups } from "./store.js";
import { apiGet, apiDirect, invalidate, isMock } from "./api.js";
import { groupColor } from "./cats.js";
import { readOnly } from "./accounts.js";
import { tg } from "./tg.js";

/** План месяца или null (ядро без плана по группам — 404). */
export async function loadGroupPlan(month) {
  try { return await apiGet("group-plan", { month }, { fresh: true }); }
  catch (e) { if (e.status === 404) return null; throw e; }
}

const STATE = { ok: "ok", warn: "warn", over: "over", none: "accent" };
/** Карточка «Бюджет по группам». Действие правки — data-act="gp-edit". */
export function groupPlanCard(gp, { title = "Бюджет по группам" } = {}) {
  if (!gp) return "";
  const planned = (gp.items || []).filter(i => i.planned != null).sort((a, b) => (b.pct ?? 0) - (a.pct ?? 0));
  if (!planned.length) {
    return html`<div class="card gp-card"><div class="card-head"><span class="card-title">${title}</span></div>
      <p class="field-hint" style="margin:0 0 10px">Задай, сколько готов тратить на группы в месяц — приложение мягко предупредит при 80% и перерасходе.</p>
      ${readOnly() ? "" : html`<button class="btn btn-soft btn-block" data-act="gp-edit">${ico("target", { size: 18 })} Задать бюджет</button>`}</div>`;
  }
  return html`<div class="card gp-card"><div class="card-head"><span class="card-title">${title}</span>${readOnly() ? "" : html`<button class="link-btn" data-act="gp-edit">изменить</button>`}</div>
    <div class="gp-sum">Потрачено <b>${fmtNum(gp.total_spent_planned, { decimals: 0 })}</b> из ${money(gp.total_planned, { round: true })} · ${gp.total_left >= 0 ? `осталось ${money(gp.total_left, { round: true })}` : html`<span class="neg">сверх на ${money(-gp.total_left, { round: true })}</span>`}</div>
    <div class="form-grid" style="gap:10px">${planned.map(i => html`<div class="gp-row">
      <div class="card-head" style="margin:0 0 4px;font-size:14.5px"><span><i class="dot" style="background:${groupColor(i.code)}"></i>${i.name}</span>
        <span class="amt ${i.state === "over" ? "neg" : ""}">${fmtNum(i.spent, { decimals: 0 })} <small>/ ${fmtNum(i.planned, { decimals: 0 })}</small></span></div>
      ${bar(Math.min(100, i.pct ?? 0), { state: STATE[i.state] || "accent" })}
      ${i.state === "over" ? html`<div class="row-sub neg" style="margin-top:4px">сверх плана на ${money(-i.left, { round: true })}</div>` : ""}</div>`)}</div>
    ${gp.unplanned_spent ? html`<p class="field-hint" style="margin:10px 0 0">Без плана потрачено ${money(gp.unplanned_spent, { round: true })}.</p>` : ""}</div>`;
}

/** Шторка: суммы по группам на месяц. → Promise<GroupPlanOut|null> */
export function groupPlanSheet(month, gp) {
  return new Promise(res => {
    let done = false, cur = gp;
    const byId = () => new Map((cur?.items || []).map(i => [i.group_id, i]));
    const groups = expenseGroups();
    const s = openSheet({ title: `Бюджет на ${fmtMonth(month).toLowerCase()}`, full: true, onClose: () => { if (!done) res(null); } });
    const draw = () => {
      const m = byId();
      s.render(html`<p class="field-hint">Сколько готов тратить на группу в месяц. Пусто — без плана. Потрачено — по факту месяца.</p>
        <button class="btn btn-soft btn-block" data-copy>${ico("history", { size: 18 })} Как в прошлом месяце</button>
        <div class="card list gp-edit">${groups.map(g => { const i = m.get(g.id); return html`<label class="gp-edit-row">
          <span class="gp-name"><i class="dot" style="background:${groupColor(g.code, g.color)}"></i>${g.name}<small>${i?.spent ? `потрачено ${money(i.spent, { round: true })}` : "трат нет"}</small></span>
          <input class="input gp-amt" inputmode="decimal" data-gid="${g.id}" value="${i?.planned != null ? toInput(i.planned) : ""}" placeholder="—"></label>`; })}</div>
        <button class="btn btn-primary btn-lg btn-block" data-ok>Сохранить</button>`);
    };
    draw();
    on(s.body, "click", "[data-copy]", async () => {
      if (isMock()) { toast("На моках план не меняется — нужно ядро", { kind: "err" }); return; }
      try { cur = await apiDirect("POST", `group-plan/${month}/copy-previous`); draw(); toast("Взял суммы прошлого месяца — проверь и сохрани", { timeout: 2500 }); }
      catch (e) { toast(e.message || "Не получилось", { kind: "err" }); }
    });
    on(s.body, "click", "[data-ok]", async () => {
      if (isMock()) { toast("На моках план не меняется — нужно ядро", { kind: "err" }); return; }
      const m = byId(), items = [];
      s.body.querySelectorAll("[data-gid]").forEach(inp => {
        const id = Number(inp.dataset.gid), v = inp.value.trim() === "" ? null : parseAmount(inp.value);
        const was = m.get(id)?.planned ?? null;
        if (v !== was && !(v === null && was === null)) items.push({ group_id: id, amount: v && v > 0 ? v : null });
      });
      if (!items.length) { done = true; s.close(); res(cur); return; }
      try {
        const r = await apiDirect("PUT", `group-plan/${month}`, { items });
        invalidate("group-plan", "reports");
        done = true; s.close(); tg.haptic?.("success"); toast("Бюджет сохранён", { timeout: 1800 }); res(r);
      } catch (e) { toast(e?.details?.fields ? Object.values(e.details.fields)[0] : e.message || "Не получилось", { kind: "err", timeout: 4000 }); }
    });
  });
}
