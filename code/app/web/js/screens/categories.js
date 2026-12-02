// Настройки → «Категории» (задача мозга, v39): группы и категории пользователя — добавить, переименовать, сменить группу,
// значок, цвет группы, порядок (стрелками), «в средних тратах», скрыть / вернуть, удалить (пустую — сразу; с записями —
// с переносом всего в другую категорию того же вида). Всё — сразу в ядро (мимо очереди: ошибки видно сразу), после записи
// meta перечитывается — новые категории сразу во «Вводе» и в выборе категории.
// API — B1: GET /categories, POST/PATCH/DELETE /categories[/{id}?move_to=], POST/PATCH/DELETE /category-groups[/{id}].
import { html, render, ico, row, toggle, chip, badge, seg, on, toast, openSheet, confirmSheet, empty, catIco } from "../ui.js";
import { S, loadMeta } from "../store.js";
import { plural } from "../format.js";
import { apiGet, apiDirect, isMock, invalidate } from "../api.js";
import { topbar, pickCategory } from "./common.js";
import { iconChoices, catDefaultIcon, groupColor, isPaletteColor, GROUP_COLORS } from "../cats.js";
import { glyph } from "../icons.js";
import { tg } from "../tg.js";

// цвета группы на выбор: палитра групп по умолчанию (читаются на светлом и тёмном фоне)
const PALETTE = [...new Set(Object.values(GROUP_COLORS))];
const MOVED = { operations: ["операция", "операции", "операций"], templates: ["шаблон", "шаблона", "шаблонов"], rules: ["правило", "правила", "правил"],
  obligations: ["обязательный", "обязательных", "обязательных"], limits: ["лимит", "лимита", "лимитов"], incomes: ["ожидаемый доход", "ожидаемых дохода", "ожидаемых доходов"],
  purchases: ["покупка", "покупки", "покупок"], income_plans: ["постоянный доход", "постоянных дохода", "постоянных доходов"],
  expected_incomes: ["ожидаемый доход", "ожидаемых дохода", "ожидаемых доходов"], drafts: ["черновик", "черновика", "черновиков"], limits_removed: ["лимит убран", "лимита убрано", "лимитов убрано"] };
const counted = obj => Object.entries(obj || {}).filter(([, v]) => v).map(([k, v]) => `${v} ${MOVED[k] ? plural(v, ...MOVED[k]) : k}`).join(", ");
const why = e => e?.details?.fields ? Object.values(e.details.fields)[0] : e?.status === 0 ? "Нет связи — ничего не отправлено" : e?.message || "Не получилось";
const attr = s => String(s ?? "").replace(/[&"<>]/g, c => ({ "&": "&amp;", '"': "&quot;", "<": "&lt;", ">": "&gt;" })[c]);

export async function mount(el, params, ctx) {
  let groups = null, err = null;
  let kind = params.kind === "income" ? "income" : "expense";

  async function load() {
    try {
      const r = await apiGet("categories", {}, { fresh: true });
      groups = (r.items || r.data?.items || []).map(g => ({ ...g, categories: [...(g.categories || [])] }));
      err = null;
    } catch (e) { err = e; }
    draw();
  }
  /** запись в ядро → перечитать дерево и meta (новое сразу во «Вводе») */
  async function write(method, path, body, okMsg) {
    if (isMock()) { toast("На моках категории не меняются — нужно ядро", { kind: "err" }); return null; }
    try {
      const r = await apiDirect(method, path, body);
      invalidate("categories", "operations", "reports", "forecast");
      await loadMeta({ fresh: true });
      await load();
      if (okMsg) toast(okMsg, { timeout: 1800 });
      tg.haptic?.("success");
      return r ?? {};
    } catch (e) { toast(why(e), { kind: "err", timeout: 4500 }); throw e; }
  }

  const ofKind = () => (groups || []).filter(g => g.kind === kind);
  const ordered = list => [...list].sort((a, b) => (a.sort ?? 0) - (b.sort ?? 0) || a.id - b.id);

  function view() {
    const live = ordered(ofKind().filter(g => !g.is_archived)), hidden = ordered(ofKind().filter(g => g.is_archived));
    return html`${topbar({ title: "Категории", back: true })}<div class="screen cats-admin">
      ${seg("kind", [{ value: "expense", label: "Расходы" }, { value: "income", label: "Доходы" }], kind)}
      ${err ? empty({ title: "Не загрузилось", text: why(err), action: html`<button class="btn" data-act="reload">Повторить</button>` })
        : groups === null ? html`<div class="card"><p class="muted">Загружаю…</p></div>`
        : html`${live.map((g, i) => groupBlock(g, i, live.length))}
          <button class="btn btn-soft btn-block" data-act="add-group">${ico("plus", { size: 18 })} Группа</button>
          ${hidden.length ? html`<div class="sec-title"><span>Скрытые группы</span></div>${hidden.map(g => groupBlock(g, -1, 0))}` : ""}
          <p class="field-hint" style="padding:0 4px">Скрытое не видно во «Вводе» и выборе категории, но старые записи и отчёты остаются. Удалить можно пустую категорию; если в ней есть записи — их сначала переносят в другую.</p>`}
    </div>`;
  }
  function groupBlock(g, i, n) {
    const cats = ordered(g.categories || []);
    const live = cats.filter(c => !c.is_archived), hidden = cats.filter(c => c.is_archived);
    const color = groupColor(g.code, g.color);
    return html`<div class="sec-title cat-group-head" style="--c:${color}">
        <span><i class="dot" style="background:${color}"></i><span class="g-name" title="${g.name}">${g.name}</span>${g.is_archived ? html` ${badge("скрыта")}` : ""}${!g.in_avg ? html` ${badge("не в средних")}` : ""}</span>
        <span class="cat-tools">
          ${i >= 0 ? html`<button class="icon-btn sm" data-act="g-up" data-id="${g.id}" aria-label="Выше" ${i === 0 ? "disabled" : ""}>${ico("chevU", { size: 18 })}</button>
          <button class="icon-btn sm" data-act="g-down" data-id="${g.id}" aria-label="Ниже" ${i === n - 1 ? "disabled" : ""}>${ico("chevD", { size: 18 })}</button>` : ""}
          <button class="icon-btn sm" data-act="g-edit" data-id="${g.id}" aria-label="Изменить группу">${ico("edit", { size: 18 })}</button>
        </span></div>
      <div class="card list">
        ${live.map((c, j) => catRow(g, c, j, live.length))}
        ${hidden.map(c => catRow(g, c, -1, 0))}
        ${row({ lead: html`<span class="more-ico">${ico("plus", { size: 18 })}</span>`, title: "Категория", sub: `в «${g.name}»`, act: "add-cat", attrs: `data-g="${g.id}"` })}
      </div>`;
  }
  function catRow(g, c, j, n) {
    const sub = [c.is_archived ? "скрыта" : "", c.in_avg === false && g.in_avg ? "не в средних" : "", c.hint || ""].filter(Boolean).join(" · ");
    return row({
      lead: catIco(c.code, g.code, { size: 36, color: groupColor(g.code, g.color) }), title: c.name, sub, cls: c.is_archived ? "muted-row" : "",
      side: j >= 0 ? html`<span class="cat-tools"><button class="icon-btn sm" data-act="c-up" data-id="${c.id}" aria-label="Выше" ${j === 0 ? "disabled" : ""}>${ico("chevU", { size: 18 })}</button><button class="icon-btn sm" data-act="c-down" data-id="${c.id}" aria-label="Ниже" ${j === n - 1 ? "disabled" : ""}>${ico("chevD", { size: 18 })}</button></span>` : "",
      act: "c-edit", attrs: `data-id="${c.id}"`,
    });
  }
  function draw() { render(el, view()); }

  const findCat = id => { for (const g of groups || []) { const c = (g.categories || []).find(x => x.id === id); if (c) return [g, c]; } return [null, null]; };
  const findGroup = id => (groups || []).find(g => g.id === id);

  /** порядок: переставить элемент и записать sort тем, у кого он поменялся (шаг 10) */
  async function reorder(list, id, dir, pathOf) {
    const arr = ordered(list), i = arr.findIndex(x => x.id === id), k = i + dir;
    if (i < 0 || k < 0 || k >= arr.length) return;
    [arr[i], arr[k]] = [arr[k], arr[i]];
    const changes = arr.map((x, idx) => [x, (idx + 1) * 10]).filter(([x, s]) => x.sort !== s);
    if (isMock()) { toast("На моках порядок не меняется", { kind: "err" }); return; }
    try {
      for (const [x, s] of changes) await apiDirect("PATCH", pathOf(x.id), { sort: s });
      invalidate("categories"); await loadMeta({ fresh: true }); await load(); tg.haptic?.("select");
    } catch (e) { toast(why(e), { kind: "err" }); await load(); }
  }

  on(el, "click", "[data-seg=kind] .seg-btn", b => { kind = b.dataset.val; draw(); });
  on(el, "click", "[data-act]", async (b, ev) => {
    const a = b.dataset.act, id = Number(b.dataset.id);
    if (["g-up", "g-down", "c-up", "c-down", "g-edit"].includes(a)) ev?.stopPropagation?.();
    if (a === "reload") { groups = null; draw(); load(); }
    if (a === "g-up" || a === "g-down") await reorder(ofKind().filter(g => !g.is_archived), id, a === "g-up" ? -1 : 1, x => `category-groups/${x}`);
    if (a === "c-up" || a === "c-down") { const [g] = findCat(id); if (g) await reorder(g.categories.filter(c => !c.is_archived), id, a === "c-up" ? -1 : 1, x => `categories/${x}`); }
    if (a === "g-edit") groupSheet(findGroup(id));
    if (a === "add-group") groupSheet(null);
    if (a === "add-cat") catSheet(findGroup(Number(b.dataset.g)), null);
    if (a === "c-edit") { const [g, c] = findCat(id); if (c) catSheet(g, c); }
  });

  // ---- группа: название, цвет, «в средних», скрыть, удалить (только пустую)
  function groupSheet(g) {
    const isNew = !g;
    let color = isPaletteColor(g?.color) ? g.color : null; // цвет начального набора = «по умолчанию»; любой выбранный (палитра или свой) применяется
    const customColor = color && !PALETTE.some(c => c.toLowerCase() === color.toLowerCase()) ? color : null;
    const s = openSheet({
      title: isNew ? `Новая группа ${kind === "income" ? "доходов" : "расходов"}` : g.name,
      body: html`<label class="field"><span class="field-label">Название</span><input class="input input-lg" name="name" maxlength="60" autocomplete="off" value="${g?.name || ""}" placeholder="${kind === "income" ? "например: Подработки" : "например: Спорт"}"></label>
        <div class="field"><span class="field-label">Цвет</span><div class="color-row">
          <button type="button" class="swatch auto ${!color ? "on" : ""}" data-color="" aria-label="По умолчанию">${ico("x", { size: 14 })}</button>
          ${PALETTE.map(c => html`<button type="button" class="swatch ${color?.toLowerCase() === c.toLowerCase() ? "on" : ""}" data-color="${c}" style="--c:${c}" aria-label="${c}"></button>`)}
          <label class="swatch custom ${customColor ? "set on" : ""}" style="--c:${customColor || "#888888"}" title="Свой цвет" aria-label="Свой цвет">${customColor ? "" : ico("plus", { size: 14 })}<input type="color" data-custom value="${customColor || "#2e80f2"}"></label></div></div>
        ${kind === "expense" ? toggle("in_avg", g ? g.in_avg : true, { label: "В средних тратах", sub: "выкл. — группа не входит в «обычные траты в среднем»" }) : ""}
        <button class="btn btn-primary btn-lg btn-block" data-ok>${isNew ? "Добавить" : "Сохранить"}</button>
        ${!isNew ? html`<button class="btn btn-block" data-hide>${ico(g.is_archived ? "eye" : "archive", { size: 18 })} ${g.is_archived ? "Вернуть группу" : "Скрыть группу"}</button>
          <button class="btn btn-danger-soft btn-block" data-del>${ico("trash", { size: 18 })} Удалить группу</button>` : ""}`,
    });
    const swatches = () => s.body.querySelectorAll("[data-color], .swatch.custom");
    on(s.body, "click", "[data-color]", b => {
      color = b.dataset.color || null;
      swatches().forEach(x => x.classList.toggle("on", x === b));
    });
    // свой цвет: системный выбор цвета; применяется как выбран (читаемость на светлой и тёмной теме — на совести выбравшего)
    s.body.querySelector("[data-custom]")?.addEventListener("input", e => {
      color = e.target.value.toLowerCase();
      const sw = e.target.closest(".swatch");
      sw.style.setProperty("--c", color); sw.classList.add("set"); sw.querySelector(".ico")?.remove();
      swatches().forEach(x => x.classList.toggle("on", x === sw));
    });
    s.body.querySelector("[data-ok]").onclick = async () => {
      const name = s.body.querySelector("[name=name]").value.trim();
      if (!name) { toast("Нужно название", { kind: "err" }); return; }
      const inAvg = s.body.querySelector("[name=in_avg]");
      const body = { name, color };
      if (inAvg) body.in_avg = inAvg.checked;
      try {
        if (isNew) await write("POST", "category-groups", { ...body, kind }, "Группа добавлена");
        else {
          const was = { ...g, color: isPaletteColor(g.color) ? g.color : null };
          const diff = Object.fromEntries(Object.entries(body).filter(([k, v]) => (was[k] ?? null) !== v));
          if (!Object.keys(diff).length) { s.close(); toast("Без изменений", { timeout: 1500 }); return; }
          await write("PATCH", `category-groups/${g.id}`, diff, "Сохранил");
        }
        s.close();
      } catch {}
    };
    s.body.querySelector("[data-hide]")?.addEventListener("click", async () => {
      try { await write("PATCH", `category-groups/${g.id}`, { is_archived: !g.is_archived }, g.is_archived ? "Группа снова видна" : "Группа скрыта"); s.close(); } catch {}
    });
    s.body.querySelector("[data-del]")?.addEventListener("click", async () => {
      if ((g.categories || []).length) { toast("В группе есть категории — сначала перенеси их в другую группу или удали", { kind: "err", timeout: 4500 }); return; }
      if (!(await confirmSheet({ title: `Удалить группу «${g.name}»?`, text: "Группа пустая, лимиты на неё тоже уйдут.", ok: "Удалить", danger: true }))) return;
      try { await write("DELETE", `category-groups/${g.id}`, null, "Группа удалена"); s.close(); } catch {}
    });
  }

  // ---- категория: название, подсказка, группа, значок, «в средних», скрыть, удалить / перенести и удалить
  function catSheet(g, c) {
    const isNew = !c;
    const sameKind = ordered((groups || []).filter(x => x.kind === g.kind && (!x.is_archived || x.id === g.id)));
    const st = { group: g.id, icon: c?.icon || null };
    const s = openSheet({
      title: isNew ? `Новая категория в «${g.name}»` : c.name, full: !isNew,
      body: html`<label class="field"><span class="field-label">Название</span><input class="input input-lg" name="name" maxlength="60" autocomplete="off" value="${c?.name || ""}"></label>
        <label class="field"><span class="field-label">Подсказка (необязательно)</span><input class="input" name="hint" autocomplete="off" value="${c?.hint || ""}" placeholder="что сюда попадает — видно в поиске категории"></label>
        ${sameKind.length > 1 ? html`<div class="field"><span class="field-label">Группа</span><div class="chips wrap" data-groups>${sameKind.map(x => chip(x.name, { on: x.id === st.group, act: "pick-group", val: x.id }))}</div></div>` : ""}
        <button type="button" class="pick" data-icon-pick><span class="acc-ico" data-icon-view>${glyph(st.icon || catDefaultIcon(c?.code || ""))}</span><span class="pick-main"><small>Значок</small><span data-icon-label>${st.icon ? "свой" : "по умолчанию"}</span></span>${ico("chevR", { size: 18 })}</button>
        ${g.kind === "expense" ? toggle("in_avg", c ? c.in_avg !== false : true, { label: "В средних тратах", sub: "выкл. — категория не входит в «обычные траты в среднем»" }) : ""}
        <button class="btn btn-primary btn-lg btn-block" data-ok>${isNew ? "Добавить" : "Сохранить"}</button>
        ${!isNew ? html`<button class="btn btn-block" data-hide>${ico(c.is_archived ? "eye" : "archive", { size: 18 })} ${c.is_archived ? "Вернуть категорию" : "Скрыть категорию"}</button>
          ${c.is_system ? html`<p class="field-hint">На этой категории держится само приложение: её можно переименовать или скрыть, но не удалить.</p>` : html`<button class="btn btn-danger-soft btn-block" data-del>${ico("trash", { size: 18 })} Удалить категорию</button>`}` : ""}`,
    });
    on(s.body, "click", "[data-act=pick-group]", b => {
      st.group = Number(b.dataset.val);
      s.body.querySelectorAll("[data-act=pick-group]").forEach(x => x.classList.toggle("on", x === b));
    });
    s.body.querySelector("[data-icon-pick]").onclick = async () => {
      const picked = await iconSheet(c?.name || "Значок", c?.code || "", findGroup(st.group) || g, st.icon);
      if (picked === undefined) return;
      st.icon = picked;
      s.body.querySelector("[data-icon-view]").innerHTML = glyph(st.icon || catDefaultIcon(c?.code || ""));
      s.body.querySelector("[data-icon-label]").textContent = st.icon ? "свой" : "по умолчанию";
    };
    s.body.querySelector("[data-ok]").onclick = async () => {
      const name = s.body.querySelector("[name=name]").value.trim();
      const hint = s.body.querySelector("[name=hint]").value.trim() || null;
      if (!name) { toast("Нужно название", { kind: "err" }); return; }
      const inAvg = s.body.querySelector("[name=in_avg]");
      try {
        if (isNew) {
          const body = { group_id: st.group, name, hint, icon: st.icon };
          if (inAvg && !inAvg.checked) body.in_avg = false;
          await write("POST", "categories", body, `Категория «${name}» добавлена — уже во «Вводе»`);
        } else {
          const body = { name, hint, icon: st.icon, group_id: st.group };
          if (inAvg) body.in_avg = inAvg.checked;
          const diff = Object.fromEntries(Object.entries(body).filter(([k, v]) => (k === "group_id" ? g.id : (c[k] ?? null)) !== v));
          if (!Object.keys(diff).length) { s.close(); toast("Без изменений", { timeout: 1500 }); return; }
          await write("PATCH", `categories/${c.id}`, diff, "Сохранил");
        }
        s.close();
      } catch {}
    };
    s.body.querySelector("[data-hide]")?.addEventListener("click", async () => {
      try { await write("PATCH", `categories/${c.id}`, { is_archived: !c.is_archived }, c.is_archived ? "Категория снова видна" : "Категория скрыта"); s.close(); } catch {}
    });
    s.body.querySelector("[data-del]")?.addEventListener("click", async () => {
      if (isMock()) { toast("На моках категории не меняются — нужно ядро", { kind: "err" }); return; }
      try {
        if (!(await confirmSheet({ title: `Удалить «${c.name}»?`, text: "Если в категории нет записей, она удалится. Если есть — предложу перенести их в другую.", ok: "Удалить", danger: true }))) return;
        await apiDirect("DELETE", `categories/${c.id}`);
        invalidate("categories"); await loadMeta({ fresh: true }); await load();
        toast("Категория удалена"); s.close();
      } catch (e) {
        if (e.code === "category_in_use") { s.close(); moveAndDelete(g, c, e.details?.usage || {}); }
        else toast(why(e), { kind: "err", timeout: 4500 });
      }
    });
  }
  /** занятая категория: показать, что в ней есть, выбрать, куда перенести, — перенести и удалить */
  async function moveAndDelete(g, c, usage) {
    const used = counted(usage);
    if (!(await confirmSheet({ title: `В «${c.name}» есть записи`, text: `${used || "Есть связанные записи"}. Чтобы удалить категорию, их нужно перенести в другую — выбери, в какую. Или просто скрой категорию: записи останутся.`, ok: "Выбрать категорию" }))) return;
    const to = await pickCategory({ kind: g.kind, title: `Куда перенести из «${c.name}»` });
    if (!to || to === c.id) return;
    const target = S.cat.get(to);
    if (!(await confirmSheet({ title: `Перенести в «${target?.name || "выбранную"}» и удалить «${c.name}»?`, text: `${used}. Перенос виден в журнале изменений.`, ok: "Перенести и удалить", danger: true }))) return;
    try {
      const r = await apiDirect("DELETE", `categories/${c.id}?move_to=${to}`);
      invalidate("categories", "operations", "reports", "forecast"); await loadMeta({ fresh: true }); await load();
      const moved = counted(r?.moved);
      toast(`Перенёс${moved ? `: ${moved}` : ""} · «${c.name}» удалена`, { timeout: 4000 }); tg.haptic?.("success");
    } catch (e) { toast(why(e), { kind: "err", timeout: 4500 }); }
  }

  draw();
  load();
}

/** Выбор значка категории: «По умолчанию» + сетка значков ядра (meta.category_icons). → имя | null (по умолчанию) | undefined (закрыли). */
export function iconSheet(title, code, g, current) {
  return new Promise(res => {
    let done = false;
    const choices = iconChoices(), def = catDefaultIcon(code), cur = current && choices.includes(current) ? current : null;
    const color = groupColor(g?.code || "", g?.color);
    const cell = n => html`<button type="button" class="qcell ${cur === n ? "on" : ""}" data-icon="${attr(n)}" title="${attr(n)}" style="--c:${color}">${catIco(code, g?.code, { size: 40, emoji: glyph(n), color })}</button>`;
    const s = openSheet({
      title, full: true,
      body: html`<p class="field-hint">Значок виден во «Вводе», ленте, «Месяце» и разбивках.</p>
        <button type="button" class="icon-default ${!cur ? "on" : ""}" data-icon="">${catIco(code, g?.code, { size: 40, emoji: glyph(def), color })}<span><b>По умолчанию</b><small>подобранный по группе и названию</small></span>${!cur ? ico("check", { size: 18 }) : ""}</button>
        <div class="qgrid icon-grid">${choices.map(cell)}</div>`,
      onClose: () => { if (!done) res(undefined); },
    });
    on(s.body, "click", "[data-icon]", b => { done = true; res(b.dataset.icon || null); s.close(); });
  });
}
