// Разделить счёт (волна 6, п. 2; контракт §4.21): одна трата на нескольких — моя доля расходом, доли людей
// займом («вернёт») или «за другого» («угощаю»). POST /operations/split — одной транзакцией на ядре.
// Открывается из «Ввода» (новая трата) и из карточки траты (уже записанная: после разделения исходная — в корзину).
import { html, render, ico, toast, openSheet, on, avatar, catIco, seg, toggle } from "./ui.js";
import { money, fmtNum, parseAmount, toInput, uuid, shortName } from "./format.js";
import { S, allPeople, last, accShort } from "./store.js";
import { apiDirect, invalidate, isMock } from "./api.js";
import { pickCategory, pickPerson } from "./screens/common.js";
import { tg } from "./tg.js";

/** Доли как на ядре: поровну на участников и меня, остаток от деления — мне (без меня — первому). */
function preview(total, st) {
  const ids = st.people;
  if (!total || !ids.length) return { me: total || 0, each: {} };
  if (st.mode === "custom") {
    const each = Object.fromEntries(ids.map(id => [id, st.custom[id] || 0]));
    const sum = Object.values(each).reduce((a, b) => a + b, 0);
    return { me: total - sum, each };
  }
  const n = ids.length + (st.me ? 1 : 0);
  const base = Math.floor(total / n), rest = total - base * n;
  const each = Object.fromEntries(ids.map(id => [id, base]));
  if (st.me) return { me: base + rest, each };
  each[ids[0]] += rest;
  return { me: 0, each };
}

/**
 * @param {object} o — amount (тыйыны, >0), currency, account_id, category_id, merchant, comment, ts, replaceOp (операция, которую заменяет разделение)
 * @returns {Promise<object|null>} SplitOut или null (закрыли)
 */
export function splitSheet(o = {}) {
  return new Promise(res => {
    let done = false;
    const freq = last("pfreq", {});
    const st = {
      amountText: o.amount ? toInput(o.amount) : "", cat: o.category_id || null, mode: "equal", me: true,
      people: [], kinds: {}, custom: {},
    };
    const people = () => allPeople().filter(p => !p.is_archived && p.id > 0).sort((a, b) => (freq[b.id] || 0) - (freq[a.id] || 0) || a.display_name.localeCompare(b.display_name, "ru"));
    const total = () => parseAmount(st.amountText) || 0;
    const cur = o.currency === "USD" ? "USD" : "KGS";
    const s = openSheet({
      title: "Разделить счёт", full: true, cls: "split-sheet",
      onClose: () => { if (!done) res(null); },
    });
    // строка итога — безопасным шаблоном (название счёта — данные пользователя)
    const noteHtml = (t, pv, bad) => bad ? html`Доли людей больше суммы на ${money(-pv.me, { cur })}`
      : html`Моя доля: <b>${money(pv.me, { cur })}</b>${st.people.length ? ` · людям: ${money(t - pv.me, { cur })}` : ""}${o.account_id ? ` · со счёта «${accShort(S.acc.get(o.account_id))}»` : ""}`;
    function body() {
      const t = total(), pv = preview(t, st), shown = people().slice(0, 12);
      const extra = st.people.filter(id => !shown.some(p => p.id === id)).map(id => allPeople().find(p => p.id === id)).filter(Boolean);
      const c = S.cat.get(st.cat), g = S.catGroup.get(st.cat);
      const bad = st.mode === "custom" && pv.me < 0;
      return html`<div class="form-2"><label class="field"><span class="field-label">Всего заплатил, ${cur === "USD" ? "$" : "сом"}</span><input class="input input-lg" name="total" inputmode="decimal" value="${st.amountText}"></label>
          <div class="field"><span class="field-label">Как делить</span>${seg("mode", [{ value: "equal", label: "Поровну" }, { value: "custom", label: "Суммы" }], st.mode)}</div></div>
        <div class="field"><span class="field-label">С кем</span>
          <div class="split-people">${[...shown, ...extra].map(p => html`<button type="button" class="split-person ${st.people.includes(p.id) ? "on" : ""}" data-pid="${p.id}">${avatar(p.display_name, p.photo_url, { size: 32 })}<span>${shortName(p.display_name)}</span></button>`)}
            <button type="button" class="split-person more" data-more>${ico("plus", { size: 18 })}<span>Ещё</span></button></div></div>
        ${st.people.length ? html`<div class="card list split-shares">${st.people.map(id => {
          const p = allPeople().find(x => x.id === id); if (!p) return "";
          const k = st.kinds[id] || "loan";
          return html`<div class="split-row"><span class="split-name">${shortName(p.display_name)}</span>
            ${st.mode === "custom" ? html`<input class="input split-amt" inputmode="decimal" data-amt="${id}" value="${st.custom[id] ? toInput(st.custom[id]) : ""}" placeholder="0">` : html`<b class="split-amt-v">${fmtNum(pv.each[id] || 0)}</b>`}
            <span class="split-kind">${seg(`k${id}`, [{ value: "loan", label: "вернёт" }, { value: "for_other", label: "угощаю" }], k)}</span></div>`;
        })}</div>` : html`<p class="field-hint">Отметь людей, с кем делишь счёт.</p>`}
        ${toggle("me", st.me, { label: "Я тоже участвую", sub: "моя доля — обычный расход" })}
        ${st.me || st.mode === "custom" ? html`<button type="button" class="pick" data-cat>${c ? catIco(c.code, g?.code, { size: 36 }) : html`<span class="acc-ico">${ico("grid", { size: 20 })}</span>`}<span class="pick-main"><small>Категория моей доли</small><span class="pick-name">${c?.name || "выбрать"}</span></span>${ico("chevR", { size: 18 })}</button>` : ""}
        <div class="note ${bad ? "warn" : "info"}">${ico(bad ? "alert" : "info", { size: 18 })}<span data-note>${noteHtml(t, pv, bad)}</span></div>
        ${o.replaceOp ? html`<p class="field-hint">Исходная запись уйдёт в корзину, вместо неё — моя доля и доли людей.</p>` : ""}
        <button class="btn btn-primary btn-lg btn-block" data-ok ${!t || !st.people.length || bad ? "disabled" : ""}>Разделить</button>`;
    }
    const draw = () => { const f = document.activeElement?.name || document.activeElement?.dataset?.amt; s.render(body()); if (f) s.body.querySelector(`[name="${f}"], [data-amt="${f}"]`)?.focus(); };
    const redraw = draw;
    redraw();
    s.body.addEventListener("input", e => {
      if (e.target.name === "total") { st.amountText = e.target.value; refresh(); }
      if (e.target.dataset.amt) { st.custom[Number(e.target.dataset.amt)] = parseAmount(e.target.value) || 0; refresh(); }
    });
    // ввод сумм не перерисовывает поля целиком — только итог и кнопку
    function refresh() {
      const t = total(), pv = preview(t, st), bad = st.mode === "custom" && pv.me < 0;
      if (st.mode === "equal") s.body.querySelectorAll(".split-amt-v").forEach((v, i) => { v.textContent = fmtNum(pv.each[st.people[i]] || 0); });
      const sp = s.body.querySelector("[data-note]"); if (sp) { sp.parentElement.className = `note ${bad ? "warn" : "info"}`; render(sp, noteHtml(t, pv, bad)); }
      const ok = s.body.querySelector("[data-ok]"); if (ok) ok.disabled = !t || !st.people.length || bad;
    }
    on(s.body, "click", "[data-pid]", b => { const id = Number(b.dataset.pid); st.people = st.people.includes(id) ? st.people.filter(x => x !== id) : [...st.people, id]; redraw(); });
    on(s.body, "click", "[data-more]", async () => { const id = await pickPerson({ title: "С кем делишь" }); if (id && !st.people.includes(id)) { st.people.push(id); } redraw(); });
    on(s.body, "click", "[data-seg=mode] .seg-btn", b => { st.mode = b.dataset.val; redraw(); });
    on(s.body, "click", ".split-kind .seg-btn", b => { const id = Number(b.closest("[data-seg]").dataset.seg.slice(1)); st.kinds[id] = b.dataset.val; redraw(); });
    s.body.addEventListener("change", e => { if (e.target.name === "me") { st.me = e.target.checked; redraw(); } });
    on(s.body, "click", "[data-cat]", async () => { const id = await pickCategory({ kind: "expense", selected: st.cat, title: "Категория моей доли" }); if (id) st.cat = id; redraw(); });
    on(s.body, "click", "[data-ok]", async b => {
      const t = total(), pv = preview(t, st);
      if (pv.me > 0 && !st.cat) { toast("Выбери категорию моей доли", { kind: "err" }); return; }
      if (isMock()) { toast("На моках разделение не сохраняется — нужно ядро", { kind: "err" }); return; }
      const bodyReq = {
        client_id: uuid(), amount: t, mode: st.mode, include_me: st.me,
        parts: st.people.map(id => ({ person_id: id, kind: st.kinds[id] || "loan", ...(st.mode === "custom" ? { amount: st.custom[id] || 0 } : {}) })),
      };
      if (o.account_id) bodyReq.account_id = o.account_id;
      if (st.cat && pv.me > 0) bodyReq.category_id = st.cat;
      if (o.merchant) bodyReq.merchant = o.merchant;
      if (o.comment) bodyReq.comment = o.comment;
      if (o.ts) bodyReq.ts = o.ts;
      b.disabled = true;
      try {
        const r = await apiDirect("POST", "operations/split", bodyReq);
        if (o.replaceOp) { try { await apiDirect("DELETE", `operations/${o.replaceOp.id}`); } catch { toast("Разделил, но исходную запись убери вручную — иначе сумма задвоится", { kind: "err", timeout: 6000 }); } }
        invalidate("operations", "debts", "people", "reports", "forecast");
        done = true; s.close(); tg.haptic?.("success");
        toast(`Разделил: моя доля ${money(r?.my_share ?? pv.me, { cur })}, людям ${money(t - (r?.my_share ?? pv.me), { cur })}`, { timeout: 3500 });
        res(r);
      } catch (e) { b.disabled = false; toast(e?.details?.fields ? Object.values(e.details.fields)[0] : e.message || "Не получилось", { kind: "err", timeout: 4500 }); }
    });
  });
}
