// Импорт выписки (contract.md §1.1, §8): загрузить PDF Симбанка / XLS Мбанка → итог «новых, склеено, уже были,
// вопросов» → карточки вопросов по одной (кнопки-ответы) → «Записать». Можно откатить импорт.
import { html, raw, render, ico, amt, row, badge, on, $, empty, toast, confirmSheet, catIco, openSheet } from "../ui.js";
import { money, fmtDate, fmtTime } from "../format.js";
import { S, accShort } from "../store.js";
import { apiGet, apiUpload, apiSend, isMock, invalidate } from "../api.js";
import { topbar, pickCategory, pickAccount } from "./common.js";
import { tg } from "../tg.js";

const QKIND = { person: "Кто это?", debt_match: "Возврат долга?", merge: "Та же операция?", category: "Какая категория?", transfer: "Перевод между своими?" };

export async function mount(el, params, ctx) {
  const st = { imp: null, answers: {}, qi: 0, busy: false, committed: null, file: null };
  if (params.id) { try { st.imp = await apiGet(`imports/${params.id}`); } catch {} }
  const questions = () => (st.imp?.lines || []).filter(l => l.question);
  function view() {
    const head = topbar({ title: "Импорт выписки", back: true });
    if (st.committed) return html`${head}<div class="screen">${doneView()}</div>`;
    if (!st.imp) return html`${head}<div class="screen">
      <label class="drop" data-drop><span class="big-ico">${ico("upload", { size: 30 })}</span>
        <b style="font-size:17px">${st.busy ? "Читаю выписку…" : "Выбрать файл выписки"}</b>
        <span class="muted" style="font-size:14px">PDF Симбанка или XLS Мбанка</span>
        <input type="file" accept=".pdf,.xls,application/pdf,application/vnd.ms-excel" class="sr" data-file></label>
      <div class="note info">${ico("shield", { size: 18 })}<span>Сначала будет предпросмотр — в операции ничего не попадёт, пока не нажмёшь «Записать». Повторная загрузка той же выписки дубли не создаёт.</span></div>
      <div class="card list">${row({ lead: html`<span class="more-ico">${ico("file")}</span>`, title: "Как скачать выписку", sub: "Симбанк: Карта → Выписка → PDF. Мбанк: История → Выписка → Excel.", cls: "" })}</div>
    </div>`;
    const c = st.imp.counts;
    const qs = questions();
    const open = qs.filter(q => !st.answers[q.line_id]);
    return html`${head}<div class="screen">
      <div class="card"><div class="card-head"><span class="card-title">${st.imp.file_name}</span>${badge(st.imp.parser_label || (/xls/i.test(st.imp.parser || st.imp.file_name || "") ? "XLS" : "PDF"), "accent")}</div>
        <div class="row-sub">${accShort(st.imp.account_id)} · ${fmtDate(st.imp.period_from)} – ${fmtDate(st.imp.period_to)} · строк ${c.total}</div></div>
      <div class="counts"><div><b class="pos">${c.new}</b><span>новых</span></div><div><b>${c.merged}</b><span>склеено с ручными</span></div><div><b class="muted">${c.duplicate}</b><span>уже были</span></div><div><b class="${open.length ? "warn" : ""}">${open.length}</b><span>вопросов</span></div></div>
      ${open.length ? questionCard(open[0], qs.length - open.length, qs.length) : qs.length ? html`<div class="note">${ico("checkCircle", { size: 18 })}<span>На все вопросы ответил — можно записывать.</span></div>` : ""}
      <button class="btn btn-primary btn-lg btn-block" data-act="commit" ${st.busy ? raw("disabled") : ""}>${ico("check", { size: 18 })} Записать${open.length ? ` (без ответа — ${open.length} в «непонятные»)` : ""}</button>
      <button class="btn btn-block" data-act="discard">Отменить импорт</button>
      <div class="sec-title"><span>Строки выписки</span></div>
      <div class="card list">${st.imp.lines.map(l => row({
        lead: html`<span class="more-ico ${l.decision === "duplicate" ? "" : ""}" style="${l.decision === "new" ? "background:var(--pos-soft);color:var(--pos)" : l.decision === "duplicate" ? "background:var(--surface-3);color:var(--text-3)" : ""}">${ico(l.decision === "new" ? "plus" : l.decision === "merge" ? "swap" : "check", { size: 18 })}</span>`,
        title: l.counterparty || l.description, sub: html`${fmtDate(l.ts)} ${fmtTime(l.ts)} · ${({ new: "новая", merge: "склеится с ручной", duplicate: "уже была" })[l.decision]}${l.question ? html` ${badge(st.answers[l.line_id] ? "отвечено" : "вопрос", st.answers[l.line_id] ? "pos" : "warn")}` : ""}`,
        side: amt(l.amount),
      }))}</div>
    </div>`;
  }
  function questionCard(l, done, total) {
    const q = l.question;
    return html`<div class="card q-card">
      <div class="q-progress">${Array.from({ length: total }, (_, i) => html`<i class="${i < done ? "on" : ""}"></i>`)}</div>
      <div class="sec-title" style="padding:10px 0 0"><span>${QKIND[q.kind] || "Вопрос"} · ${done + 1} из ${total}</span></div>
      <div class="q-text">${q.text}</div>
      <div class="q-line"><span>${l.counterparty || ""} · ${fmtDate(l.ts)} ${fmtTime(l.ts)}</span>${amt(l.amount)}</div>
      ${l.merge_with ? html`<div class="q-line" style="margin-top:6px"><span>${ico("edit", { size: 14 })} ручная: ${l.merge_with.merchant || l.merge_with.category_name} · ${accShort(l.merge_with.account_id)}</span>${amt(l.merge_with.amount)}</div>` : ""}
      <div class="q-opts">${q.options.map(o => html`<button class="btn btn-lg ${o.code.startsWith("merge:") || o.code.startsWith("person:") || o.code === "yes" ? "btn-soft" : ""}" data-ans="${l.line_id}" data-code="${o.code}">${o.label}</button>`)}
        ${q.kind === "category" ? html`<button class="btn btn-lg" data-ans-cat="${l.line_id}">${ico("grid", { size: 18 })} Другая категория…</button>` : ""}</div>
      <button class="link-btn" data-skip="${l.line_id}" style="margin-top:6px">Пропустить — разберу потом</button>
    </div>`;
  }
  function doneView() {
    const r = st.committed;
    return html`<div class="card">${empty({ emoji: "🎉", title: "Выписка записана", text: `Новых ${r.created}, склеено ${r.merged}. Новых правил: ${r.rules_created}, написаний людей: ${r.aliases_created}.` })}</div>
      <a class="btn btn-primary btn-lg btn-block" href="#/feed">${ico("list", { size: 18 })} Открыть ленту</a>
      <button class="btn btn-danger-soft btn-block" data-act="rollback">${ico("undo", { size: 18 })} Откатить этот импорт</button>
      <p class="field-hint" style="text-align:center">Откат удалит созданные операции; склеенные ручные останутся.</p>`;
  }
  function draw() { render(el, view()); }

  // ядро само узнаёт счёт по выписке; если не узнало (422 validation_error, details.fields.account_code) —
  // спрашиваем, какого счёта выписка, и отправляем тот же файл с account_code
  async function upload(file, account_code = null) {
    st.busy = true; draw();
    let ask = null;
    try {
      st.imp = await apiUpload("POST", "imports", file, account_code ? { account_code } : {});
      tg.haptic("success");
      if (isMock()) toast("Моки: показан пример импорта выписки", { timeout: 3500 });
    } catch (e) {
      tg.haptic("error");
      const need = e.code === "validation_error" && e.details?.fields?.account_code;
      if (need && !account_code) ask = typeof need === "string" ? need.charAt(0).toUpperCase() + need.slice(1) : "Не понял, какого счёта выписка — выберите счёт";
      else toast(e.code === "duplicate_file" ? "Эту выписку уже загружали — дублей не будет" : need ? (typeof need === "string" ? need : e.message) : e.message, { kind: "err", timeout: 5000 });
    }
    st.busy = false; draw();
    if (ask) {
      toast(ask, { timeout: 3500 });
      const id = await pickAccount({ title: "Какого счёта эта выписка?" });
      const acc = id && S.acc.get(id);
      if (acc?.code) upload(file, acc.code);
    }
  }
  on(el, "change", "[data-file]", i => { if (i.files[0]) upload(i.files[0]); });
  el.addEventListener("dragover", e => { if (e.target.closest("[data-drop]")) { e.preventDefault(); e.target.closest("[data-drop]").classList.add("over"); } });
  el.addEventListener("drop", e => { const d = e.target.closest("[data-drop]"); if (d) { e.preventDefault(); const f = e.dataTransfer.files[0]; if (f) upload(f); } });

  on(el, "click", "[data-ans]", async b => {
    const line = Number(b.dataset.ans), code = b.dataset.code;
    const ans = { line_id: line, choice: code };
    if (code.startsWith("person:")) { ans.type = "loan_back"; ans.person_id = Number(code.split(":")[1]); }
    st.answers[line] = ans; tg.haptic("select");
    await apiSend("POST", `imports/${st.imp.id}/answers`, { answers: [ans] }, { label: "ответ на вопрос импорта" });
    draw();
  });
  on(el, "click", "[data-ans-cat]", async b => {
    const line = Number(b.dataset.ansCat);
    const id = await pickCategory({});
    if (!id) return;
    const ans = { line_id: line, choice: "category", type: "expense", category_id: id };
    st.answers[line] = ans;
    await apiSend("POST", `imports/${st.imp.id}/answers`, { answers: [ans] }, { label: "категория для импорта" });
    draw();
  });
  on(el, "click", "[data-skip]", b => { st.answers[b.dataset.skip] = { skipped: true }; draw(); });
  on(el, "click", "[data-act]", async b => {
    const a = b.dataset.act;
    if (a === "commit") {
      st.busy = true; draw();
      const r = await apiSend("POST", `imports/${st.imp.id}/commit`, null, { label: "записать импорт" });
      try { const res = await r.done; st.committed = res.data || { created: st.imp.counts.new, merged: st.imp.counts.merged, rules_created: 0, aliases_created: 0 }; invalidate(); tg.haptic("success"); }
      catch (e) { toast(e.message, { kind: "err" }); }
      st.busy = false; draw();
    }
    if (a === "discard") {
      if (!(await confirmSheet({ title: "Отменить импорт?", text: "Предпросмотр удалится, операции не изменятся.", ok: "Отменить импорт" }))) return;
      await apiSend("POST", `imports/${st.imp.id}/discard`, null, { label: "отменить импорт" });
      st.imp = null; st.answers = {}; draw();
    }
    if (a === "rollback") {
      if (!(await confirmSheet({ title: "Откатить импорт?", text: "Операции из этой выписки удалятся (их можно восстановить в ленте).", ok: "Откатить", danger: true }))) return;
      await apiSend("POST", `imports/${st.imp.id}/rollback`, null, { label: "откат импорта" });
      invalidate(); toast("Откатил"); st.committed = null; st.imp = null; draw();
    }
  });
  draw();
}
