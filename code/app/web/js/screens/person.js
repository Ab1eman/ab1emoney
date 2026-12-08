// Досье (contract.md §1.1): фото, имя, алиасы, заметки, телефон; сальдо и график; статистика; обещание;
// надёжность 0–100 с пояснением; история займов и возвратов с остатком; прочие операции;
// кнопки «Дал», «Вернул», «Напомнить» (3 тона; готовит текст, копирует или «Поделиться» — сам ничего не отправляет).
import { html, raw, render, ico, amt, avatar, row, badge, seg, on, $, empty, skeletonHero, skeletonRows, toast, openSheet, chip, toggle, confirmSheet, promptSheet, catIco } from "../ui.js";
import { money, fmtNum, fmtDate, fmtWindow, days, shortName, parseAmount, toInput, todayStr, daysBetween, uuid, plural } from "../format.js";
import { shareSheet } from "./sharelink.js";
import { personGroups } from "../quickparse.js";
import { S, hasFeature, applyDossier, onChange, entityPatch, entityCreate, newEntities, applyEntity, allPeople, loadMeta } from "../store.js";
import { apiGet, apiSend, apiUpload, apiDirect, isMock, invalidate, queueItems } from "../api.js";
import { topbar, opRow, opSheet } from "./common.js";
import { REL, debtSheet, promiseText } from "./people.js";
import { stepLine, gauge } from "../charts.js";
import { tg } from "../tg.js";
import { readOnly } from "../accounts.js";

const KIND = { lent: { t: "Дал", i: "arrowUp" }, repaid: { t: "Вернул", i: "arrowDown" }, borrowed: { t: "Я взял", i: "arrowDown" }, repaid_by_me: { t: "Я вернул", i: "arrowUp" }, forgiven: { t: "Простил", i: "sparkle" } };
const REL_LABEL = { friend: "друг", family: "семья", partner: "близкий человек", colleague: "коллега", other: "другое" };

export async function mount(el, params, ctx) {
  const id = Number(params.id);
  let d = null, err = null, incomes = [];
  async function load() {
    try {
      if (id < 0) d = localDossier();
      else d = applyDossier(await apiGet(`people/${id}`));
      d.promises = [...d.promises.map(p => applyEntity("promise", p)), ...newEntities("promise").filter(p => p.person_id === id)];
      incomes = (await apiGet("incomes", { month: todayStr().slice(0, 7) }).catch(() => ({ items: [] }))).items;
    } catch (e) { err = e; }
    draw();
  }
  function localDossier() {
    const p = allPeople().find(x => x.id === id);
    if (!p) throw new Error("Человек не найден");
    return applyDossier({ person: { aliases: [], ...p }, stats: { lent_total: 0, repaid_total: 0, borrowed_total: 0, repaid_by_me_total: 0, loans_count: 0, repayments_count: 0, first_date: null, last_lent: null, last_repaid: null, avg_repay_days: null, max_repay_days: null, open_amount: 0, open_since: null, open_days: null, overdue: false, overdue_reason: null },
      reliability: { score: null, label: "no_data", label_text: "мало данных", components: {}, explanation: "Займов пока нет." }, promises: [], events: [], other_operations: [] });
  }

  function view() {
    if (err) return html`${topbar({ title: "Досье", back: true })}<div class="screen">${empty({ emoji: "🤷", title: "Не открылось", text: err.message })}</div>`;
    if (!d) return html`${topbar({ title: "Досье", back: true })}<div class="screen">${skeletonHero()}${skeletonRows(5)}</div>`;
    const p = d.person, s = d.stats, r = d.reliability;
    const owed = p.owed_to_me, iowe = p.i_owe;
    const open = d.promises.find(x => x.status === "open");
    const rel = REL[r.label] || REL.no_data;
    const series = [...d.events].reverse().map(e => ({ date: e.date, value: e.balance_after ?? 0 }));
    // займов нет и не было — главное «ушло на человека», займовые блоки не показываем
    const hasLoans = d.events.length > 0 || owed !== 0 || iowe !== 0 || s.loans_count > 0;
    const scoreColor = r.score >= 75 ? "var(--pos)" : r.score >= 50 ? "var(--accent)" : r.score >= 25 ? "var(--warn)" : "var(--neg)";
    return html`${topbar({ title: shortName(p.display_name), back: true, actions: html`<button class="icon-btn" data-act="edit" aria-label="Изменить">${ico("edit")}</button>` })}
    <div class="screen">
      <div class="two-col"><div>
      <div class="dossier-head">
        <button class="avatar-btn" data-act="photo" aria-label="Фото">${avatar(p.display_name, p.photo_url, { size: 92, ring: s.overdue ? "ring-neg" : "" })}<span class="cam">${ico("camera", { size: 16 })}</span></button>
        <h2>${p.display_name}</h2>
        <div class="chips wrap" style="justify-content:center">${badge(REL_LABEL[p.relation] || p.relation)}${r.label !== "no_data" ? badge(`${rel.t}${r.score != null ? " · " + r.score : ""}`, rel.k) : ""}${s.overdue ? badge("просрочка", "neg") : ""}${p._pending ? badge("не отправлено", "pending") : ""}</div>
        ${p.phone || p.telegram ? html`<div class="chips wrap" style="justify-content:center">${p.phone ? html`<a class="chip" href="tel:${p.phone}">${ico("phone", { size: 16 })} ${p.phone}</a>` : ""}${p.telegram ? html`<span class="chip">${ico("send", { size: 16 })} ${p.telegram}</span>` : ""}</div>` : ""}
      </div>
      ${hasLoans ? html`
      <div class="card" style="text-align:center">
        <div class="card-sub">${owed > 0 ? "Должен тебе" : iowe > 0 ? "Ты должен" : "В расчёте"}</div>
        <div class="amt lg ${iowe > 0 && owed <= 0 ? "neg" : ""}" style="font-size:34px">${fmtNum(owed > 0 ? owed : iowe, { decimals: 0 })}<small>&nbsp;сом</small></div>
        ${owed > 0 && s.open_since ? html`<div class="row-sub">с ${fmtDate(s.open_since)} · висит ${days(s.open_days)}${s.overdue_reason ? html` · <span class="neg">${s.overdue_reason}</span>` : ""}</div>` : ""}
        ${series.length > 1 ? html`<div style="margin-top:10px">${raw(stepLine(series, { height: 80, color: owed > 0 ? "var(--accent)" : "var(--pos)" }))}</div><div class="row-sub" style="display:flex;justify-content:space-between"><span>${fmtDate(series[0].date)}</span><span>сальдо по времени</span><span>${fmtDate(series[series.length - 1].date)}</span></div>` : ""}
      </div>
      <div class="dossier-actions">
        <button class="btn btn-soft" data-act="lent">${ico("arrowUp")}Дал</button>
        <button class="btn btn-soft" data-act="repaid" ${owed > 0 ? "" : raw('style="opacity:.6"')}>${ico("arrowDown")}Вернул</button>
        <button class="btn btn-soft" data-act="remind" ${owed > 0 ? "" : raw("disabled")}>${ico("send")}Напомнить</button>
      </div>
      ${hasFeature("share") && p.id > 0 ? html`<button class="btn btn-block share-btn" data-act="share">${ico("share", { size: 18 })} Поделиться страницей с ${shortName(p.display_name)}</button>` : ""}
      ${owed > 0 || open ? html`<div class="card promise-card">
        <span class="acc-ico ${open?.overdue ? "acc-crypto" : ""}" style="${open ? "background:var(--pos-soft);color:var(--pos)" : ""}">${ico("clock", { size: 20 })}</span>
        <div class="row-main">${open ? html`<div class="row-title" style="white-space:normal">${promiseText(open)}</div>
            <div class="row-sub">${money(open.expected_amount)}${open.include_in_forecast ? " · в прогнозе «На руках»" : ""}${open._pending ? " · не отправлено" : ""}</div>
            <div class="btn-row" style="margin-top:10px"><button class="btn btn-sm btn-pos" data-act="kept" data-id="${open.id}">Сдержал</button><button class="btn btn-sm btn-danger-soft" data-act="broken" data-id="${open.id}">Не сдержал</button><button class="btn btn-sm" data-act="promise" data-id="${open.id}">Изменить</button></div>`
          : html`<div class="row-title">Обещания нет</div><div class="row-sub">Когда обещал вернуть? Попадёт в прогноз и подсказки.</div>
            <button class="btn btn-sm btn-soft" style="margin-top:10px" data-act="promise">${ico("plus", { size: 16 })} Добавить обещание</button>`}</div>
      </div>` : ""}
      <div class="card rel-card">
        <div class="rel-score">${raw(gauge(r.score ?? 0, { color: scoreColor }))}<div class="n">${r.score ?? "–"}</div></div>
        <div><div class="card-title">Надёжность · ${rel.t}</div><div class="rel-text">${r.explanation}</div></div>
      </div>
      ` : html`${spendCard(d, true)}
      <div class="card no-loans"><div class="card-head" style="margin:0"><span><span class="card-title">Займов нет</span><div class="row-sub">Дашь в долг — здесь появятся сальдо, история и надёжность.</div></span>
        <button class="btn btn-sm btn-soft" data-act="lent">${ico("arrowUp", { size: 16 })} Дал в долг</button></div></div>`}
      </div><div>
      ${hasLoans ? html`
      <div class="card"><div class="kv">
        <div><div class="k">Брал всего</div><div class="v">${money(s.lent_total, { round: true })}</div></div>
        <div><div class="k">Вернул всего</div><div class="v pos">${money(s.repaid_total, { round: true })}</div></div>
        <div><div class="k">Займов</div><div class="v">${s.loans_count}</div></div>
        <div><div class="k">Возвратов</div><div class="v">${s.repayments_count}</div></div>
        <div><div class="k">Средний срок возврата</div><div class="v">${s.avg_repay_days != null ? days(Math.round(s.avg_repay_days)) : "–"}</div></div>
        <div><div class="k">Самый долгий</div><div class="v">${s.max_repay_days != null ? days(s.max_repay_days) : "–"}</div></div>
        ${s.forgiven_total ? html`<div><div class="k">Простил (не деньги)</div><div class="v" style="color:var(--accent)">${money(s.forgiven_total, { round: true })}</div></div><div></div>` : ""}
        ${s.borrowed_total ? html`<div><div class="k">Я брал у него</div><div class="v">${money(s.borrowed_total, { round: true })}</div></div><div><div class="k">Я вернул</div><div class="v">${money(s.repaid_by_me_total, { round: true })}</div></div>` : ""}
        <div><div class="k">Первый раз</div><div class="v">${s.first_date ? fmtDate(s.first_date, { year: true }) : "–"}</div></div>
        <div><div class="k">Последний займ</div><div class="v">${s.last_lent ? fmtDate(s.last_lent, { year: true }) : "–"}</div></div>
      </div></div>
      <div class="sec-title"><span>История · ${d.events.length}</span></div>
      ${d.events.length ? html`<div class="card list">${d.events.map(e => {
        const k = KIND[e.kind] || { t: e.kind, i: "dot" };
        // «Простил» — не деньги: отдельный цвет и пометка, чтобы не путать с возвратом
        return row({ lead: html`<span class="ev-kind ${e.kind}">${ico(k.i, { size: 18 })}</span>`, title: html`${k.t} ${money(e.amount)}${e.includes_fee ? html` <span class="muted" style="font-weight:500">с 3%</span>` : ""}${e.kind === "forgiven" ? html` ${badge("не деньги", "accent")}` : ""}`,
          sub: html`${fmtDate(e.date, { year: true })}${e.comment ? ` · ${e.comment}` : ""}${e.source === "sheet" ? " · из листа" : ""}${e._pending ? html` ${badge("не отправлено", "pending")}` : ""}`, cls: e.kind === "forgiven" ? "ev-forgiven" : "",
          side: e.balance_after != null ? html`<span class="row-sub">остаток</span><b class="num">${fmtNum(e.balance_after, { decimals: 0 })}</b>` : "", act: "event", attrs: `data-id="${e.id}"` });
      })}</div>` : html`<div class="card">${empty({ emoji: "📒", title: "Пока без истории", text: "Нажми «Дал», когда дашь в долг." })}</div>`}
      ${spendCard(d)}`
      : ""}
      ${d.other_operations.length ? html`<div class="sec-title"><span>Прочие операции · ${d.other_operations.length}</span></div><div class="card list">${d.other_operations.slice(0, 30).map(o => opRow(o, { date: true }))}</div>` : ""}
      <div class="sec-title"><span>Как пишется в выписках</span></div>
      <div class="card"><div class="chips wrap alias-chips">${p.aliases.map(a => chip(raw(`${escH(a.alias)} <span class="x">${ico("x", { size: 14 })}</span>`), { act: "alias-del", val: a.id }))}${chip(raw(`${ico("plus", { size: 14 })} добавить`), { act: "alias-add", cls: "dashed" })}</div>
        <p class="field-hint" style="margin:8px 0 0">Импорт узнаёт человека по этим написаниям. «ElQR», «CASH IN» и т.п. — обезличенные (свои переводы), их добавить нельзя.</p></div>
      ${readOnly() ? (p.notes ? html`<div class="card"><div class="card-head" style="margin-bottom:4px"><span class="card-title">Заметки</span></div><div style="white-space:pre-wrap;font-size:14.5px">${p.notes}</div></div>` : "") /* T3-R3: в просмотре — без карандаша, пустую не показываем */
      : html`<div class="card" data-act="notes" role="button"><div class="card-head" style="margin-bottom:4px"><span class="card-title">Заметки</span>${ico("edit", { size: 16, cls: "muted" })}</div><div class="${p.notes ? "" : "muted"}" style="white-space:pre-wrap;font-size:14.5px">${p.notes || "Что важно помнить: где работает, когда получает зарплату…"}</div></div>`}
      </div></div>
    </div>`;
  }
  function draw() { render(el, view()); }

  on(el, "click", "[data-act]", async b => {
    const a = b.dataset.act;
    const p = d?.person;
    if (!p) return;
    if (a === "lent") debtSheet({ kind: "lent", person: p });
    if (a === "repaid") debtSheet({ kind: "repaid", person: p, prefill: null });
    if (a === "remind") reminderSheet(p, d);
    if (a === "share") shareSheet(p);
    if (a === "photo") pickPhoto(p);
    if (a === "edit") editSheet(p);
    if (a === "notes") { const v = await promptSheet({ title: "Заметки", label: p.display_name, value: p.notes || "", inputmode: "text", ok: "Сохранить" }); if (v !== null) { await entityPatch("person", p.id, { notes: v || null }, { path: `people/${p.id}`, body: { version: p.version, notes: v || null } }); toast("Сохранил"); load(); } }
    if (a === "alias-add") {
      const v = await promptSheet({ title: "Новое написание", label: "Как он пишется в выписке", inputmode: "text", placeholder: "Бакыт Асанов", ok: "Добавить" });
      if (!v?.trim()) return;
      const anon = (S.meta.settings.anonymous_counterparties || []).map(x => x.toLowerCase());
      if (anon.some(x => v.toLowerCase().includes(x))) { toast("Это обезличенный отправитель — по нему человека не узнать", { kind: "err", timeout: 4000 }); return; }
      p.aliases.push({ id: -Date.now(), alias: v.trim(), source: "manual" });
      await apiSend("POST", `people/${p.id}/aliases`, { alias: v.trim() }, { label: "алиас" });
      toast("Добавил"); draw();
    }
    if (a === "alias-del") {
      const al = p.aliases.find(x => String(x.id) === b.dataset.val);
      if (!al || !(await confirmSheet({ title: "Убрать написание?", text: `«${al.alias}» — импорт перестанет узнавать по нему.`, ok: "Убрать", danger: true }))) return;
      p.aliases = p.aliases.filter(x => x !== al);
      if (al.id > 0) await apiSend("DELETE", `people/${p.id}/aliases/${al.id}`, null, { label: "убрать алиас" });
      draw();
    }
    if (a === "promise") promiseSheet(p, d.promises.find(x => String(x.id) === b.dataset.id));
    if (a === "kept" || a === "broken") {
      const pr = d.promises.find(x => String(x.id) === b.dataset.id);
      await entityPatch("promise", pr.id, { status: a }, { path: `promises/${pr.id}`, body: { version: pr.version, status: a }, label: a === "kept" ? "сдержал" : "не сдержал" });
      tg.haptic(a === "kept" ? "success" : "warning");
      toast(a === "kept" ? "Отметил: сдержал слово" : "Отметил: не сдержал — учтём в надёжности");
      if (a === "kept" && p.owed_to_me > 0) debtSheet({ kind: "repaid", person: p });
      load();
    }
    if (a === "event") eventSheet(d.events.find(e => String(e.id) === b.dataset.id), p);
    if (a === "op") { const op = d.other_operations.find(o => String(o.id) === b.dataset.id); if (op) opSheet(op, { onChanged: load }); }
  });

  // Фото человека (отзыв владельца): по тапу на аватар — «Сделать фото» / «Выбрать из галереи» / «Удалить фото».
  // Раньше у input стоял capture — на iPhone это сразу камера, галерея была недоступна.
  // Любой выбранный кадр (в т.ч. HEIC с iPhone, если браузер его читает) → JPEG до 800 px через canvas: не гоняем 5 МБ,
  // а ядро принимает только JPEG/PNG/WebP.
  function pickPhoto(p) {
    const has = !!(d?.person?.photo_url);
    const s = openSheet({
      title: "Фото",
      body: html`<div class="photo-pick">
        <button class="btn btn-block" data-ph="camera">${ico("camera", { size: 18 })} Сделать фото</button>
        <button class="btn btn-block" data-ph="gallery">${ico("file", { size: 18 })} Выбрать из галереи</button>
        ${has ? html`<button class="btn btn-block btn-danger-soft" data-ph="delete">${ico("trash", { size: 18 })} Удалить фото</button>` : ""}
      </div>`,
    });
    on(s.body, "click", "[data-ph]", async b => {
      const k = b.dataset.ph;
      if (k === "delete") {
        s.close();
        if (!(await confirmSheet({ title: "Удалить фото?", text: "Останутся инициалы. Можно добавить новое в любой момент.", ok: "Удалить", danger: true }))) return;
        try {
          if (!isMock()) await apiDirect("DELETE", `people/${p.id}/photo`);
          d.person.photo_url = null; draw(); toast("Фото удалено"); invalidate("people", "debts", "meta");
        } catch (e) { toast(e.status === 0 ? "Нет связи — фото не удалено" : e.message, { kind: "err" }); }
        return;
      }
      chooseFile(k === "camera", f => { s.close(); uploadPhoto(p, f); });
    });
  }
  function chooseFile(camera, cb) {
    const inp = document.createElement("input");
    inp.type = "file";
    inp.accept = "image/*";
    if (camera) inp.setAttribute("capture", "environment"); // только для «Сделать фото»
    inp.style.cssText = "position:fixed;left:-9999px;opacity:0";
    document.body.appendChild(inp); // в DOM — иначе часть WebView (Telegram на iOS) не открывает выбор
    inp.onchange = () => { const f = inp.files?.[0]; inp.remove(); if (f) cb(f); };
    inp.click();
    setTimeout(() => { if (!inp.files?.length) inp.remove(); }, 120000);
  }
  async function uploadPhoto(p, f) {
    const small = await shrink(f, 800);
    if (!small) {
      toast(/hei[cf]/i.test(f.type || f.name) ? "Этот браузер не читает HEIC — выберите фото в JPEG (Настройки iPhone → Камера → Форматы → «Наиболее совместимый»)" : "Не получилось прочитать картинку", { kind: "err", timeout: 6000 });
      return;
    }
    if (small.size > 5 * 1024 * 1024) { toast("Фото больше 5 МБ даже после сжатия — выберите другое", { kind: "err" }); return; }
    const prev = d.person.photo_url;
    d.person.photo_url = URL.createObjectURL(small); draw();
    try {
      await apiUpload("PUT", `people/${p.id}/photo`, small);
      if (isMock()) toast("Фото на этом устройстве (моки не сохраняют файлы)", { timeout: 3500 }); else { toast("Фото сохранено"); invalidate("people", "debts", "meta"); }
    } catch (e) { d.person.photo_url = prev; draw(); toast(e.status === 0 ? "Нет связи — фото не сохранено" : e.message, { kind: "err" }); }
  }

  function editSheet(p) {
    const s = openSheet({
      title: "Изменить",
      body: html`<label class="field"><span class="field-label">Как показывать</span><input class="input" name="display_name" value="${p.display_name}"></label>
        <label class="field"><span class="field-label">Полное имя</span><input class="input" name="full_name" value="${p.full_name || ""}"></label>
        <label class="field"><span class="field-label">Кто это</span><select class="select" name="relation">${Object.entries(REL_LABEL).map(([k, v]) => html`<option value="${k}" ${k === p.relation ? raw("selected") : ""}>${v}</option>`)}</select></label>
        <div class="form-2"><label class="field"><span class="field-label">Телефон</span><input class="input" name="phone" inputmode="tel" value="${p.phone || ""}"></label>
        <label class="field"><span class="field-label">Telegram</span><input class="input" name="telegram" value="${p.telegram || ""}" placeholder="@ник"></label></div>
        <button class="btn btn-primary btn-lg btn-block" data-ok>Сохранить</button>
        ${p.id > 0 ? html`<button class="btn btn-soft btn-block" data-merge>${ico("users", { size: 18 })} Объединить с другим человеком</button>` : ""}
        <button class="btn btn-danger-soft btn-block" data-arch>${ico("archive", { size: 18 })} В архив</button>
        <button class="btn btn-ghost btn-block" data-forgive ${p.owed_to_me > 0 ? "" : raw("disabled")}>${ico("sparkle", { size: 18 })} Простить / списать часть долга</button>`,
    });
    s.body.querySelector("[data-ok]").onclick = async () => {
      const g = n => s.body.querySelector(`[name=${n}]`).value.trim() || null;
      const patch = { display_name: g("display_name") || p.display_name, full_name: g("full_name"), relation: g("relation"), phone: g("phone"), telegram: g("telegram") };
      await entityPatch("person", p.id, patch, { path: `people/${p.id}`, body: { version: p.version, ...patch }, label: "досье" });
      toast("Сохранил"); s.close(); load();
    };
    s.body.querySelector("[data-arch]").onclick = async () => {
      if (!(await confirmSheet({ title: "В архив?", text: "Человек пропадёт из списков, история останется.", ok: "В архив" }))) return;
      await entityPatch("person", p.id, { is_archived: true }, { path: `people/${p.id}`, body: { version: p.version, is_archived: true } });
      s.close(); ctx.go("#/people");
    };
    s.body.querySelector("[data-forgive]").onclick = () => { s.close(); debtSheet({ kind: "forgiven", person: p }); };
    const mb = s.body.querySelector("[data-merge]");
    if (mb) mb.onclick = async () => {
      // проверки — до закрытия листа: новый лист открывается сразу, иначе «назад» от закрытия его же и закроет
      if (isMock()) { toast("На моках недоступно — нужно ядро", { kind: "err" }); return; }
      if ((await queueItems()).length) { toast("Сначала дождись отправки записей — потом объединяй", { kind: "err", timeout: 4000 }); return; }
      s.close(); mergeSheet(p);
    };
  }

  // Объединение (2026-12-08): дубль одного человека (из выписки и заведённый руками) → один.
  // Всё второго (займы, операции, обещания, написания, ссылки) переходит к этому, второй исчезает.
  // Только онлайн: в очереди могут лежать записи со ссылкой на второго.
  function mergeSheet(p) {
    const st = { q: "", other: null, preview: null, name: p.display_name, busy: false };
    const others = () => allPeople().filter(x => x.id > 0 && x.id !== p.id);
    const s = openSheet({ title: "Объединить", body: () => v() });
    function v() {
      if (!st.other) {
        const q = st.q.toLowerCase();
        const list = others().filter(x => !q || x.display_name.toLowerCase().includes(q) || (x.full_name || "").toLowerCase().includes(q));
        return html`<p class="sheet-text">С кем объединить ${p.display_name}? Всё второго перейдёт сюда, а сам он пропадёт из списка.</p>
          <div class="search">${ico("search", { size: 18 })}<input class="input" data-mq placeholder="Найти человека" value="${st.q}" autocomplete="off"></div>
          <div class="card list" style="margin-top:10px">${list.length ? list.slice(0, 40).map(x => row({ lead: avatar(x.display_name, x.photo_url, { size: 36 }), title: x.display_name,
            sub: x.owed_to_me > 0 ? `должен ${money(x.owed_to_me)}` : x.i_owe > 0 ? `ты должен ${money(x.i_owe)}` : (x.full_name && x.full_name !== x.display_name ? x.full_name : ""), act: "m-pick", attrs: `data-id="${x.id}"` }))
            : html`<div class="row-sub" style="padding:12px">Никого не нашёл</div>`}</div>`;
      }
      const o = st.other, c = st.preview;
      const parts = c ? [[c.operations, "операция", "операции", "операций"], [c.debt_events, "запись долга", "записи долга", "записей долга"], [c.promises, "обещание", "обещания", "обещаний"], [c.aliases, "написание", "написания", "написаний"], [c.share_links, "ссылка", "ссылки", "ссылок"], [c.rules, "правило импорта", "правила импорта", "правил импорта"], [c.planned_purchases, "план", "плана", "планов"], [c.templates, "шаблон", "шаблона", "шаблонов"]].filter(([n]) => n > 0) : [];
      return html`<p class="sheet-text"><b>${o.display_name}</b> → <b>${p.display_name}</b></p>
        <div class="card"><div class="row-sub">Перейдёт:</div><div>${c ? (parts.length ? parts.map(([n, ...f]) => `${n} ${plural(n, ...f)}`).join(" · ") : "записей нет — только карточка") : "считаю…"}</div>
          <div class="row-sub" style="margin-top:6px">Телефон, полное имя и фото возьмутся у второго, если здесь пусто; заметки склеятся; оба имени останутся написаниями для импорта.</div></div>
        <div class="field"><span class="field-label">Имя после объединения</span><div class="chips wrap">${[...new Set([p.display_name, o.display_name])].map(n => chip(n, { on: st.name === n, act: "m-name", val: n }))}</div></div>
        <div class="btn-row"><button class="btn btn-ghost btn-lg" data-act="m-back">Назад</button><button class="btn btn-primary btn-lg" data-act="m-ok" ${st.busy || !c ? raw("disabled") : ""}>Объединить</button></div>`;
    }
    on(s.body, "input", "[data-mq]", i => { st.q = i.value.trim(); s.render(v()); const n = s.body.querySelector("[data-mq]"); n.focus(); n.setSelectionRange(n.value.length, n.value.length); });
    on(s.body, "click", "[data-act]", async b => {
      const a = b.dataset.act;
      if (a === "m-pick") {
        st.other = others().find(x => String(x.id) === b.dataset.id); st.preview = null; s.render(v());
        try { st.preview = await apiGet(`people/${p.id}/merge`, { from_id: st.other.id }, { fresh: true }); }
        catch (e) { toast(e.message, { kind: "err" }); st.other = null; }
        s.render(v());
      }
      if (a === "m-name") { st.name = b.dataset.val; s.render(v()); }
      if (a === "m-back") { st.other = null; s.render(v()); }
      if (a === "m-ok") {
        st.busy = true; s.render(v());
        try {
          await apiDirect("POST", `people/${p.id}/merge`, { from_id: st.other.id, display_name: st.name });
          invalidate(); await loadMeta({ fresh: true });
          tg.haptic("success"); toast(`Объединил: теперь это ${st.name}`); s.close(); load();
        } catch (e) { st.busy = false; s.render(v()); toast(e.status === 0 ? "Нет связи — не объединил" : e.message, { kind: "err" }); }
      }
    });
  }

  function promiseSheet(p, pr) {
    const st = { trigger: pr?.trigger || "with_income", income: pr?.expected_income_id || incomes[0]?.id || null, from: pr?.due_from || "", to: pr?.due_to || "", amount: pr?.amount ? toInput(pr.amount) : "", inc: pr?.include_in_forecast ?? true, text: pr?.text || "" };
    const s = openSheet({ title: pr ? "Обещание" : "Обещал вернуть", body: () => v() });
    function v() {
      return html`<div class="field"><span class="field-label">Когда</span><div class="chips wrap">${[["with_income", "с моей зп"], ["date", "к дате"], ["own_salary", "со своей зп"], ["soon", "скоро"]].map(([k, l]) => chip(l, { on: st.trigger === k, act: "tr", val: k }))}</div></div>
        ${st.trigger === "with_income" ? html`<div class="chips wrap">${incomes.map(i => chip(`${i.title.split(" —")[0]} · ${fmtWindow(i.window_from, i.window_to)}`, { on: st.income === i.id, act: "inc", val: i.id }))}</div>` : ""}
        ${st.trigger === "date" || st.trigger === "with_income" ? html`<div class="form-2"><label class="field"><span class="field-label">С</span><input class="input" type="date" name="from" value="${st.from}"></label><label class="field"><span class="field-label">По</span><input class="input" type="date" name="to" value="${st.to}"></label></div>` : ""}
        <label class="field"><span class="field-label">Сколько (пусто — весь долг ${money(p.owed_to_me)})</span><input class="input" name="amount" inputmode="decimal" value="${st.amount}"></label>
        <label class="field"><span class="field-label">Его словами</span><input class="input" name="text" value="${st.text}" placeholder="вернёт около 5-го, вместе с зп"></label>
        ${toggle("inc", st.inc, { label: "Учитывать в «На руках»" })}
        <button class="btn btn-primary btn-lg btn-block" data-ok>Сохранить</button>`;
    }
    const sync = () => { const g = n => s.body.querySelector(`[name=${n}]`); if (g("from")) st.from = g("from").value; if (g("to")) st.to = g("to").value; st.amount = g("amount").value; st.text = g("text").value; st.inc = g("inc").checked; };
    on(s.body, "click", "[data-act=tr]", b => { sync(); st.trigger = b.dataset.val; s.render(v()); });
    on(s.body, "click", "[data-act=inc]", b => {
      sync(); st.income = Number(b.dataset.val);
      const i = incomes.find(x => x.id === st.income); if (i) { st.from = i.window_from; st.to = i.window_to; }
      s.render(v());
    });
    on(s.body, "click", "[data-ok]", async () => {
      sync();
      const body = { trigger: st.trigger, due_from: st.from || null, due_to: st.to || st.from || null, amount: parseAmount(st.amount) || null, text: st.text || null, include_in_forecast: st.inc, expected_income_id: st.trigger === "with_income" ? st.income : null };
      if (pr) await entityPatch("promise", pr.id, body, { path: `promises/${pr.id}`, body: { version: pr.version, ...body }, label: "обещание" });
      else await entityCreate("promise", "promises", { person_id: p.id, ...body }, { person_id: p.id, person_name: p.display_name, expected_amount: body.amount || p.owed_to_me, status: "open", overdue: false, created_at: new Date().toISOString(), closed_at: null, version: 1, ...body }, { label: "обещание" });
      tg.haptic("success"); toast("Записал обещание"); s.close(); load();
    });
  }

  function eventSheet(e, p) {
    if (!e) return;
    const k = KIND[e.kind] || { t: e.kind };
    const s = openSheet({
      title: `${k.t} ${money(e.amount)}`,
      body: html`<div class="card list flush">
        ${row({ title: "Дата", side: fmtDate(e.date, { year: true }), cls: "no-lead kv-row" })}
        ${row({ title: "Остаток после", side: e.balance_after != null ? money(e.balance_after) : "–", cls: "no-lead kv-row" })}
        ${row({ title: "Откуда запись", side: ({ sheet: "лист «Долги и возвраты»", manual: "вручную", bot: "бот", import: "выписка", migration: "перенос" })[e.source] || e.source, cls: "no-lead kv-row" })}
        ${e.includes_fee ? row({ title: "В сумме 3% кредитки", side: "да", cls: "no-lead kv-row" }) : ""}
        ${row({ title: "Связанных операций", side: String(e.operation_ids?.length || 0), cls: "no-lead kv-row" })}</div>
        <label class="field"><span class="field-label">Комментарий</span><input class="input" name="c" value="${e.comment || ""}"></label>
        <div class="btn-row"><button class="btn btn-lg btn-danger-soft" data-del>${ico("trash", { size: 18 })} Удалить</button><button class="btn btn-lg btn-primary" data-ok>Сохранить</button></div>`,
    });
    s.body.querySelector("[data-ok]").onclick = async () => {
      const c = s.body.querySelector("[name=c]").value.trim() || null;
      if (c !== (e.comment || null) && e.id > 0) await apiSend("PATCH", `debts/events/${e.id}`, { version: e.version, comment: c }, { label: "комментарий к долгу" });
      e.comment = c; s.close(); draw();
    };
    s.body.querySelector("[data-del]").onclick = async () => {
      // T1-4 (FM): ядро по умолчанию удаляет и операции записи; ?keep_operations=true — оставить их, только отвязать
      const nOps = e.operation_ids?.length || 0;
      const how = nOps ? await delWithOpsSheet(nOps) : (await confirmSheet({ title: "Удалить запись долга?", text: "Сальдо пересчитается. Деньги на счетах не трогаются.", ok: "Удалить", danger: true })) && "plain";
      if (!how) return;
      if (e.id > 0) await apiSend("DELETE", `debts/events/${e.id}${how === "keep" ? "?keep_operations=true" : ""}`, null, { label: "удалить событие долга" });
      d.events = d.events.filter(x => x !== e); s.close(); toast(how === "all" ? "Удалил запись и операцию" : "Удалил"); draw();
    };
  }

  /** удалить запись долга, к которой привязаны операции: вместе с ними («all») или оставить операции («keep») */
  function delWithOpsSheet(n) {
    return new Promise(res => {
      let done = false;
      const s = openSheet({
        title: "Удалить запись долга?",
        body: html`<p class="sheet-text">К записи ${n === 1 ? "привязана операция" : `привязано операций: ${n}`}. Удалить вместе с ней — остаток счёта вернётся как был. Оставить — операция останется в ленте, сальдо долга пересчитается.</p>
          <div class="btn-col">
            <button class="btn btn-danger btn-lg btn-block" data-h="all">Удалить вместе с операцией</button>
            <button class="btn btn-ghost btn-lg btn-block" data-h="keep">Удалить, операцию оставить</button>
          </div>`,
        onClose: () => { if (!done) res(null); },
      });
      s.body.querySelectorAll("[data-h]").forEach(b => { b.onclick = () => { done = true; res(b.dataset.h); s.close(); }; });
    });
  }

  const off = onChange(load);
  load();
  return off;
}

// ------------------------------------------------------------------ расходы на человека (группа «близкий человек» — одна структура)
// Всё, что ушло на человека расходами (квартира хозяйке, переводы человеку и под его подписью в банке), минус его возвраты.
/** группа расходов, названная по имени этого человека (признак из данных, не из кода) */
function ownGroup(d) { return personGroups().find(x => x.person.id === d.person.id)?.group || null; }
function spendCard(d, primary = false) {
  const ex = d.other_operations.filter(o => o.type === "expense" && !o.deleted_at);
  if (!ex.length) return "";
  const out = -ex.filter(o => o.amount_kgs < 0).reduce((s, o) => s + o.amount_kgs, 0);
  const back = ex.filter(o => o.amount_kgs > 0).reduce((s, o) => s + o.amount_kgs, 0);
  const net = d.spending?.total ?? (out - back); // итог ядра, если есть
  const by = {};
  ex.forEach(o => { const k = o.category_name || "Прочее"; (by[k] ||= { out: 0, back: 0, n: 0, who: new Set(), code: o.category_code, g: o.group_code }); by[k].n++; if (o.amount_kgs < 0) by[k].out -= o.amount_kgs; else by[k].back += o.amount_kgs; if (o.merchant) by[k].who.add(o.merchant); });
  const who = d.person.relation === "partner" ? "неё" : "человека";
  return html`<div class="card spend-card ${primary ? "primary" : ""}">
    <div class="spend-head"><span class="card-title">Ушло на ${who} — нетто</span>${amt(-Math.abs(net), { round: true, color: false, cls: primary ? "lg" : "" })}</div>
    <div class="row-sub">${ex.length} операций · потрачено ${money(out, { round: true })}${back ? ` · возвраты ${money(back, { round: true })}` : ""}</div>
    <div class="spend-list">${Object.entries(by).map(([k, v]) => html`<div class="spend-row">
      ${catIco(v.code, v.g, { size: 36 })}
      <div class="spend-main"><div class="spend-name">${k}</div><div class="spend-who">${[...v.who].slice(0, 4).join(", ")}</div></div>
      <div class="spend-sum"><b class="num">${fmtNum(v.out - v.back, { decimals: 0 })}</b>${v.back ? html`<div class="row-sub pos">возвраты ${fmtNum(v.back, { decimals: 0 })}</div>` : ""}</div></div>`)}</div>
    ${ownGroup(d) ? html`<p class="field-hint" style="margin:4px 0 0">Все расходы на человека (в т.ч. за жильё) — одна группа «${ownGroup(d).name}»; возвраты уменьшают сумму.</p>` : ""}
  </div>`;
}

// ------------------------------------------------------------------ напоминание
// Деловой стиль, «как пишет кредитный отдел» (отзыв владельца №7): три ступени — уведомление, напоминание о сроке,
// повторное требование. В каждом: ФИО, сумма, дата образования, обещанная дата, подпись Ab1emoney.
// Если ядро отдаёт свои тексты (GET /people/{id}/reminder?tone=…) — берём их; на моках и без сети — этот генератор.
const TONES = [{ value: "soft", label: "Уведомление" }, { value: "neutral", label: "О сроке" }, { value: "firm", label: "Требование" }];
const TONE_TITLE = { soft: "Уведомление о задолженности", neutral: "Напоминание о сроке погашения", firm: "Повторное требование о погашении задолженности" };
function localReminder(p, d, tone) {
  const fio = p.full_name || p.display_name;
  const sum = money(p.owed_to_me);
  const today = todayStr();
  const pr = d.promises.find(x => x.status === "open");
  const since = d.stats.open_since ? fmtDate(d.stats.open_since, { year: true }) : null;
  const days = d.stats.open_days;
  const promised = pr && (pr.due_from || pr.due_to) ? (pr.due_from && pr.due_to && pr.due_from !== pr.due_to ? `${fmtDate(pr.due_from, { year: true })}–${fmtDate(pr.due_to, { year: true })}` : fmtDate(pr.due_to || pr.due_from, { year: true })) : null;
  const overdue = pr?.due_to && pr.due_to < today;
  const plus3 = fmtDate(new Date(new Date(today + "T12:00:00").getTime() + 3 * 86400000).toISOString().slice(0, 10), { year: true });
  const head = `${TONE_TITLE[tone].toUpperCase()}
от ${fmtDate(today, { year: true })}

Уважаемый(-ая) ${fio}!

`;
  const sign = `

С уважением,
Ab1emoney`;
  if (tone === "soft") {
    return head + `Информируем Вас, что по состоянию на ${fmtDate(today, { year: true })} за Вами числится задолженность в размере ${sum}.`
      + (since ? `
Дата образования задолженности: ${since}.` : "")
      + (promised ? `
Согласно Вашему обязательству погашение ожидается ${promised}.` : "")
      + `

Просим учесть данную информацию и обеспечить своевременное погашение.` + sign;
  }
  if (tone === "neutral") {
    return head + (promised
      ? `Напоминаем, что срок погашения задолженности в размере ${sum} — ${promised}.`
      : `Напоминаем о задолженности в размере ${sum}. Срок погашения не согласован — просим сообщить дату погашения.`)
      + (since ? `
Задолженность образована ${since}${days ? ` (${days} дн. назад)` : ""}.` : "")
      + `

Просим произвести погашение в указанный срок либо заблаговременно сообщить о невозможности оплаты.` + sign;
  }
  return head + `Несмотря на ранее направленные напоминания, задолженность в размере ${sum}${since ? `, образовавшаяся ${since},` : ""} до настоящего времени не погашена`
    + (promised && overdue ? `; обещанный срок погашения ${promised} истёк` : "") + `.`
    + `

Требуем погасить задолженность в полном объёме в течение 3 (трёх) календарных дней — до ${plus3} — либо связаться для согласования графика погашения.` + sign;
}
async function reminderSheet(p, d) {
  let tone = "neutral";
  const s = openSheet({ title: `Напомнить · ${shortName(p.display_name)}`, body: html`${raw("")}` });
  async function load() {
    let text;
    try {
      if (isMock()) throw 0; // в моках — старые «дружеские» тексты; деловые собираем здесь
      const r = await apiGet(`people/${p.id}/reminder`, { tone }, { fresh: true });
      text = r.text;
    } catch { text = localReminder(p, d, tone); }
    s.render(html`${seg("tone", TONES, tone)}
      <textarea class="textarea" data-text rows="12">${text}</textarea>
      <div class="btn-row"><button class="btn btn-lg" data-copy>${ico("copy", { size: 18 })} Копировать</button>
        ${navigator.share ? html`<button class="btn btn-lg btn-primary" data-share>${ico("share", { size: 18 })} Поделиться</button>` : ""}</div>
      <p class="field-hint" style="margin:0">${ico("lock", { size: 13 })} Приложение само ничего не отправляет — текст уходит только туда, куда ты его вставишь.</p>`);
  }
  on(s.body, "click", "[data-seg] .seg-btn", b => { tone = b.dataset.val; tg.haptic("select"); load(); });
  on(s.body, "click", "[data-copy]", async () => {
    const t = s.body.querySelector("[data-text]").value;
    try { await navigator.clipboard.writeText(t); }
    catch { const ta = s.body.querySelector("[data-text]"); ta.select(); document.execCommand("copy"); }
    tg.haptic("success"); toast("Скопировал — вставь в чат");
  });
  on(s.body, "click", "[data-share]", async () => {
    try { await navigator.share({ text: s.body.querySelector("[data-text]").value }); } catch {}
  });
  load();
}

/** Картинка → JPEG не больше max px по длинной стороне (поворот по EXIF учитывается). null — браузер не смог прочитать файл. */
async function shrink(file, max = 800) {
  let src = null, w = 0, h = 0;
  try {
    const bmp = await createImageBitmap(file, { imageOrientation: "from-image" });
    src = bmp; w = bmp.width; h = bmp.height;
  } catch {
    // запасной путь: <img> (старый Safari, часть WebView); HEIC здесь читает только Safari
    try {
      const url = URL.createObjectURL(file);
      const img = await new Promise((res, rej) => { const i = new Image(); i.onload = () => res(i); i.onerror = rej; i.src = url; });
      src = img; w = img.naturalWidth; h = img.naturalHeight;
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch { return null; }
  }
  if (!w || !h) return null;
  const k = Math.min(1, max / Math.max(w, h));
  const c = document.createElement("canvas");
  c.width = Math.round(w * k); c.height = Math.round(h * k);
  c.getContext("2d").drawImage(src, 0, 0, c.width, c.height);
  const blob = await new Promise(res => c.toBlob(res, "image/jpeg", 0.85));
  return blob ? new File([blob], "photo.jpg", { type: "image/jpeg" }) : null;
}
function escH(s) { return String(s).replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]); }
