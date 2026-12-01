// Подсказки (contract.md §1.1, §6.11): лента карточек с действием.
import { html, render, ico, on, empty, skeletonRows, toast } from "../ui.js";
import { money } from "../format.js";
import { glyph } from "../icons.js";
import { apiGet } from "../api.js";
import { topbar } from "./common.js";
import { scopedKey } from "../store.js";

const EMOJI = { credit_fee: "percent", duplicate_subscription: "repeat", limit: "target", obligation_due: "calendar", promise_due: "handCoins", promise_overdue: "clock", review_pending: "help", rate_manual: "coins", backup_old: "archive" };
const ACTION = {
  credit_fee: ["Как перевести без комиссии", "#/quick?type=loan_out"], duplicate_subscription: ["Открыть подписки", "#/feed?group=subs"],
  limit: ["Лимиты", "#/limits"], obligation_due: ["План", "#/plan"], promise_due: ["Кто вернёт", "#/people"], promise_overdue: ["Кто просрочил", "#/people"],
  review_pending: ["Разобрать", "#/feed?status=review"], rate_manual: ["Курс", "#/onhand"], backup_old: ["Сделать копию", "#/settings"],
};
const DISMISS_BASE = "budget_hints_hidden";
const DISMISS = scopedKey(DISMISS_BASE);

export async function mount(el, params, ctx) {
  let items = null, err = null;
  const hidden = new Set(JSON.parse(localStorage.getItem(DISMISS) || "[]"));
  try { items = (await apiGet("hints")).items; } catch (e) { err = e; }
  function draw() {
    const list = (items || []).filter(h => !hidden.has(key(h)));
    render(el, html`${topbar({ title: "Подсказки", back: true })}<div class="screen">
      ${err ? empty({ emoji: "📡", title: "Не загрузилось", text: err.message }) : !items ? skeletonRows(4)
        : !list.length ? html`<div class="card">${empty({ emoji: "✨", title: "Всё под контролем", text: "Новых подсказок нет." })}</div>`
        : list.map(h => html`<div class="card hint ${h.level}">
            <span class="hint-ico">${glyph(EMOJI[h.code] || "bulb")}</span>
            <div class="row-main"><div class="hint-title">${h.title}</div><div class="hint-text">${h.text}</div>
              <div class="btn-row" style="margin-top:10px;justify-content:flex-start">
                ${ACTION[h.code] ? html`<a class="btn btn-sm btn-soft" href="${ACTION[h.code][1]}" style="flex:none">${ACTION[h.code][0]}</a>` : ""}
                <button class="btn btn-sm" data-hide="${key(h)}" style="flex:none">Понятно</button></div></div>
            ${h.amount ? html`<div class="row-side"><span class="amt">${money(h.amount, { round: true })}</span></div>` : ""}
          </div>`)}
      ${hidden.size ? html`<button class="btn btn-ghost" data-reset>Показать скрытые (${hidden.size})</button>` : ""}
    </div>`);
  }
  const key = h => `${h.code}:${h.ref?.entity || ""}:${h.ref?.id || ""}:${h.amount || ""}`;
  on(el, "click", "[data-hide]", b => { hidden.add(b.dataset.hide); localStorage.setItem(DISMISS, JSON.stringify([...hidden])); toast("Скрыл"); draw(); });
  on(el, "click", "[data-reset]", () => { hidden.clear(); localStorage.removeItem(DISMISS); draw(); });
  draw();
}
