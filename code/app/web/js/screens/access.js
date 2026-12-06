// Настройки → «Доступ» (docs/accounts.md §4, контракт §4.19) — только администратор: люди, кто что видит, приглашения,
// журнал. Все действия — сразу в ядро (apiDirect, мимо офлайн-очереди): ссылки приглашений показываются один раз.
// В текстах не обещаем приватность (п. 28а): администратор может открыть любой бюджет на просмотр, это пишется в журнал.
import { html, render, ico, row, badge, seg, on, toast, openSheet, confirmSheet, empty, chip } from "../ui.js";
import { apiGet, apiDirect, isMock } from "../api.js";
import { topbar } from "./common.js";
import { isAdmin, refreshMe } from "../accounts.js";
import { S } from "../store.js";
import { tg } from "../tg.js";

const LOGIN = { tg: "Телеграм", email: "почта" };
const LOGIN_ACC = { tg: "Телеграм", email: "почту" };
// FA2: «Отвязать вход» — запись user.link с details.action = "unlinked"; added — человек сам добавил вход ссылкой
const LINK_ACTION = { added: "привязал вход", unlinked: "отвязал вход", replaced: "заменил вход", replace_request: "запросил замену входа" };
const ACTION = {
  "invite.create": "создал приглашение", "invite.accept": "принял приглашение", "invite.revoke": "отозвал приглашение",
  "membership.grant": "выдал просмотр", "membership.revoke": "закрыл просмотр", "user.disable": "отключил", "user.enable": "включил",
  "user.rename": "переименовал", "budget.create": "создан бюджет", "budget.rename": "переименовал бюджет", "budget.admin_view": "открыл на просмотр",
  "admin.setup": "первый запуск",
};
// T3-R12: когда привязан вход (linked_at из GET /access; null — давно, с создания) и сколько дней назад
const FRESH_DAYS = 7;
const daysAgo = ts => ts ? Math.floor((Date.now() - Date.parse(ts)) / 86400000) : null;
const linkedText = (ts, k) => { const v = k === "email" ? "привязана" : "привязан"; return ts ? `${v} ${dt(ts).slice(0, 5)}.${new Date(ts).getFullYear()}` : `${v} давно`; };
const why = e => e?.details?.fields ? Object.values(e.details.fields)[0] : e?.status === 0 ? "Нет связи — ничего не отправлено" : e?.message || "Не получилось";
const dt = ts => { if (!ts) return ""; const d = new Date(ts); return `${String(d.getDate()).padStart(2, "0")}.${String(d.getMonth() + 1).padStart(2, "0")} ${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`; };
const seen = ts => {
  if (!ts) return "ещё не заходил(а)";
  const days = Math.floor((Date.now() - Date.parse(ts)) / 86400000);
  return days <= 0 ? "был(а) сегодня" : days === 1 ? "был(а) вчера" : `был(а) ${dt(ts).slice(0, 5)}`;
};

export async function mount(el, params, ctx) {
  if (!isAdmin()) {
    render(el, html`${topbar({ title: "Доступ", back: true })}<div class="screen"><div class="card">${empty({ emoji: "🔒", title: "Только для администратора", text: "Доступ к бюджетам раздаёт администратор сервера." })}</div></div>`);
    return () => {};
  }
  let data = null, err = null, tab = params.tab || "people", audit = null;
  async function load() {
    try { data = await apiGet("access", {}, { fresh: true }); err = null; } catch (e) { err = e; }
    draw();
  }
  async function loadAudit() {
    try { audit = (await apiGet("access/audit", {}, { fresh: true })).items || []; } catch (e) { audit = { err: e }; }
    draw();
  }
  async function act(method, path, body, okMsg) {
    // на моках работают только имя человека и название бюджета (общее состояние, как на ядре); остальное — нужно ядро
    if (isMock() && !(method === "PATCH" && (/^access\/budgets\//.test(path) || (/^access\/users\//.test(path) && body?.name !== undefined)))) {
      toast("На моках «Доступ» не меняется — нужно ядро", { kind: "err" }); return null;
    }
    try {
      const r = await apiDirect(method, path, body);
      if (okMsg) toast(okMsg, { timeout: 2000 }); tg.haptic?.("success");
      await Promise.all([load(), refreshMe()]);         // имя или название поменяли тут — Настройки, переключатель и плашка узнают сразу
      return r ?? {};
    }
    catch (e) { toast(why(e), { kind: "err", timeout: 4500 }); throw e; }
  }
  const users = () => data?.users || [];
  const userName = id => users().find(u => u.id === id)?.name || "—";

  function view() {
    return html`${topbar({ title: "Доступ", back: true, actions: html`<button class="icon-btn" data-act="invite" aria-label="Пригласить">${ico("userPlus")}</button>` })}<div class="screen access">
      ${seg("tab", [{ value: "people", label: "Люди" }, { value: "budgets", label: "Кто что видит" }, { value: "invites", label: "Приглашения" }, { value: "audit", label: "Журнал" }], tab)}
      ${err ? html`<div class="card">${empty({ emoji: "📡", title: "Не загрузилось", text: why(err), action: html`<button class="btn" data-act="reload">Повторить</button>` })}</div>`
        : !data ? html`<div class="card"><p class="muted">Загружаю…</p></div>`
        : tab === "people" ? people() : tab === "budgets" ? budgets() : tab === "invites" ? invites() : journal()}
      <p class="field-hint" style="padding:0 4px">Доступ раздаёт только администратор. Администратор может открыть любой бюджет на просмотр — каждый такой просмотр записывается в журнал.</p>
    </div>`;
  }
  function people() {
    return html`<div class="card list">${users().map(u => row({
      lead: html`<span class="more-ico">${ico(u.is_admin ? "shield" : "user", { size: 20 })}</span>`,
      title: u.name, sub: [(u.login || []).map(l => LOGIN[l] || l).join(" + ") || "без входа", u.budget?.name, seen(u.last_seen_at)].filter(Boolean).join(" · "),
      side: u.disabled ? badge("отключён") : u.is_admin ? badge("админ", "accent") : "", cls: u.disabled ? "muted-row" : "",
      act: "user", attrs: `data-id="${u.id}"`, chevron: true }))}</div>
      <button class="btn btn-soft btn-block" data-act="invite">${ico("userPlus", { size: 18 })} Пригласить человека</button>`;
  }
  function budgets() {
    return html`${(data.budgets || []).map(b => html`<div class="sec-title"><span>${b.name}</span><button class="link-btn" data-act="rename-budget" data-id="${b.id}">переименовать</button></div>
      <div class="card list">
        ${row({ lead: html`<span class="more-ico">${ico("wallet", { size: 20 })}</span>`, title: b.owner?.name || "—", sub: `владелец${b.status && b.status !== "ok" ? ` · ${b.status === "migration_failed" ? "бюджет закрыт: не обновился" : b.status}` : ""}` })}
        ${(b.viewers || []).map(v => row({ lead: html`<span class="more-ico">${ico("eye", { size: 20 })}</span>`, title: v.user?.name || "—", sub: `смотрит с ${dt(v.since).slice(0, 5)}`,
          side: html`<button class="btn btn-sm btn-danger-soft" data-act="revoke" data-mid="${v.membership_id}" data-name="${v.user?.name || ""}" data-budget="${b.name}">Закрыть</button>` }))}
        ${row({ lead: html`<span class="more-ico">${ico("plus", { size: 18 })}</span>`, title: "Выдать просмотр", sub: "без ссылки — кому-то из людей", act: "grant", attrs: `data-id="${b.id}"` })}
      </div>`)}
      <p class="field-hint" style="padding:0 4px">Закрыли доступ — у человека этот бюджет пропадёт при следующем открытии, а уже скачанное приложение сотрёт. Полной гарантии для чужого устройства нет.</p>`;
  }
  function invites() {
    const list = data.invites || [];
    return html`${list.length ? html`<div class="card list">${list.map(i => row({
      lead: html`<span class="more-ico">${ico("send", { size: 18 })}</span>`, title: i.label || "Без пометки",
      sub: `${i.kind === "new_user" ? "свой бюджет" : "просмотр"}${i.grant_budget ? ` · видит «${i.grant_budget.name}»` : ""} · до ${dt(i.expires_at)}`,
      side: html`<button class="btn btn-sm" data-act="invite-revoke" data-id="${i.id}" data-label="${i.label || ""}">Отозвать</button>` }))}</div>`
      : html`<div class="card">${empty({ emoji: "✨", title: "Неиспользованных приглашений нет", text: "Ссылка приглашения работает один раз и до срока." })}</div>`}
      <button class="btn btn-soft btn-block" data-act="invite">${ico("userPlus", { size: 18 })} Пригласить человека</button>`;
  }
  function journal() {
    if (audit === null) { loadAudit(); return html`<div class="card"><p class="muted">Загружаю журнал…</p></div>`; }
    if (audit.err) return html`<div class="card">${empty({ emoji: "📡", title: "Журнал не загрузился", text: why(audit.err) })}</div>`;
    if (!audit.length) return html`<div class="card">${empty({ emoji: "🗒️", title: "Журнал пуст" })}</div>`;
    const bname = t => { const id = String(t || "").replace(/^budget:/, ""); return (data.budgets || []).find(b => b.id === id)?.name || t; };
    const what = a => a.action === "user.link" ? `${LINK_ACTION[a.details?.action] || "вход"}${a.details?.login ? ` (${LOGIN[a.details.login] || a.details.login})` : ""}` : ACTION[a.action] || a.action;
    return html`<div class="card list">${audit.map(a => row({ title: `${a.user?.name || "система"} — ${what(a)}`,
      sub: `${dt(a.ts)}${a.channel ? ` · ${a.channel === "bot" ? "бот" : a.channel === "miniapp" ? "Mini App" : "веб"}` : ""}${a.target ? ` · ${String(a.target).startsWith("budget:") ? bname(a.target) : a.target}` : ""}` }))}</div>`;
  }
  function draw() { render(el, view()); }

  // ---- человек: имя, отвязать вход (FA2), отключить/включить
  function userSheet(u) {
    // FA2: вход заменяет только админ — отвязывает прежний, человек добавляет новый своей ссылкой.
    // Не себе (свой вход админ меняет на сервере) и не последний вход (для этого — «Отключить вход»)
    const self = u.id === S.me?.user?.id;
    const logins = u.login || [];
    const canUnlink = !self && logins.length > 1;
    const s = openSheet({ roOk: true,
      title: u.name,
      body: html`<label class="field"><span class="field-label">Имя</span><input class="input input-lg" name="name" maxlength="60" value="${u.name}"></label>
        <p class="field-hint">${[(u.login || []).map(l => LOGIN[l] || l).join(" + "), u.email, u.tg_user_id ? `Telegram id ${u.tg_user_id}` : "", seen(u.last_seen_at)].filter(Boolean).join(" · ")}</p>
        <button class="btn btn-primary btn-lg btn-block" data-ok>Сохранить</button>
        ${logins.length ? html`<p class="field-hint">${logins.map(k => `${LOGIN[k] || k} — ${linkedText(u.linked_at?.[k], k)}`).join(" · ")}</p>` : ""}
        ${canUnlink ? html`<div class="btn-col">${logins.map(k => html`<button class="btn btn-block btn-danger-soft" data-unlink="${k}">${ico("x", { size: 18 })} Отвязать ${LOGIN_ACC[k] || k}</button>`)}</div>
          <p class="field-hint">Отвязать — если вход потерян или чужой. Человек потом сам привяжет новый: «Настройки → Вход с другого устройства».</p>`
          : !self && logins.length === 1 ? html`<p class="field-hint">Вход один — отвязать нельзя. Закрыть доступ — «Отключить вход».</p>` : ""}
        ${u.is_admin ? "" : html`<button class="btn btn-block ${u.disabled ? "" : "btn-danger-soft"}" data-dis>${ico(u.disabled ? "check" : "lock", { size: 18 })} ${u.disabled ? "Включить" : "Отключить вход"}</button>`}`,
    });
    s.body.querySelector("[data-ok]").onclick = async () => {
      const name = s.body.querySelector("[name=name]").value.trim();
      if (!name || name === u.name) { s.close(); return; }
      try { await act("PATCH", `access/users/${u.id}`, { name }, "Сохранил"); s.close(); } catch {}
    };
    s.body.querySelectorAll("[data-unlink]").forEach(b => b.addEventListener("click", async () => {
      const k = b.dataset.unlink, stay = logins.find(x => x !== k), other = LOGIN[stay] || "другой вход";
      // T3-R12: остающийся вход свежий — просьба «отвяжи старый» могла прийти от того, кто его перехватил
      const days = daysAgo(u.linked_at?.[stay]);
      const fresh = days !== null && days < FRESH_DAYS;
      const plain = `Этим входом больше нельзя будет войти. Останется ${other}. Человек увидит плашку${logins.includes("tg") ? ", Телеграм аккаунта получит сообщение" : ""}.`;
      const text = fresh ? html`<span class="note warn fresh-login" role="alert">${ico("alert", { size: 18 })}<span>Остающийся вход (${other}) привязан ${days === 0 ? "сегодня" : days === 1 ? "вчера" : `${days} дн. назад`}. Если просьба пришла с него — сначала проверь через старый вход (${LOGIN[k] || k}).</span></span><br>${plain}` : plain;
      if (!(await confirmSheet({ roOk: true, title: `Отвязать ${LOGIN_ACC[k] || k} у «${u.name}»?`, danger: true, ok: "Отвязать", text }))) return;
      try { await act("DELETE", `access/users/${u.id}/login/${k}`, null, "Вход отвязан"); s.close(); } catch {}
    }));
    s.body.querySelector("[data-dis]")?.addEventListener("click", async () => {
      if (!u.disabled && !(await confirmSheet({ roOk: true, title: `Отключить вход для «${u.name}»?`, text: "Человек сразу потеряет доступ к приложению и боту. Его бюджет и записи останутся, включить можно обратно.", ok: "Отключить", danger: true }))) return;
      try { await act("PATCH", `access/users/${u.id}`, { disabled: !u.disabled }, u.disabled ? "Вход включён" : "Вход отключён"); s.close(); } catch {}
    });
  }
  // ---- выдать просмотр бюджета без ссылки
  function grantSheet(b) {
    const taken = new Set([b.owner?.id, ...(b.viewers || []).map(v => v.user?.id)]);
    const cands = users().filter(u => !taken.has(u.id) && !u.disabled);
    const s = openSheet({ roOk: true,
      title: `Просмотр «${b.name}»`,
      body: cands.length ? html`<p class="sheet-text">Кому открыть бюджет только для чтения:</p><div class="card list sheet-list">${cands.map(u => row({ lead: html`<span class="more-ico">${ico("user", { size: 20 })}</span>`, title: u.name, sub: (u.login || []).map(l => LOGIN[l] || l).join(" + "), act: "pick-user", attrs: `data-id="${u.id}"` }))}</div>`
        : empty({ emoji: "🤝", title: "Некому выдать", text: "Все люди уже видят этот бюджет. Нового человека — через «Пригласить»." }),
    });
    on(s.body, "click", "[data-act=pick-user]", async x => {
      try { await act("POST", "access/memberships", { budget: b.id, user_id: Number(x.dataset.id) }, `Теперь ${userName(Number(x.dataset.id))} видит «${b.name}»`); s.close(); } catch {}
    });
  }
  // ---- приглашение: форма → ссылки (один раз)
  function inviteSheet() {
    const bl = data.budgets || [];
    const st = { kind: "new_user", days: 3, grant: "" };
    const s = openSheet({ roOk: true,
      title: "Пригласить человека",
      body: () => html`<label class="field"><span class="field-label">Кого (пометка для себя)</span><input class="input input-lg" name="label" maxlength="60" placeholder="Мама, Папа…" autocomplete="off"></label>
        <div class="field"><span class="field-label">Что получит</span>${seg("kind", [{ value: "new_user", label: "Свой бюджет" }, { value: "viewer", label: "Только просмотр" }], st.kind)}</div>
        <div class="field"><span class="field-label">${st.kind === "viewer" ? "Какой бюджет будет видеть" : "И пусть видит бюджет (необязательно)"}</span>
          <div class="chips wrap">${st.kind === "new_user" ? chip("нет", { on: !st.grant, act: "grant", val: "" }) : ""}${bl.map(b => chip(`${b.name} · ${b.owner?.name || ""}`, { on: st.grant === b.id, act: "grant", val: b.id }))}</div></div>
        <div class="field"><span class="field-label">Ссылка действует</span><div class="chips">${[1, 3, 7].map(d => chip(`${d} ${d === 1 ? "день" : d < 5 ? "дня" : "дней"}`, { on: st.days === d, act: "days", val: d }))}</div></div>
        <p class="field-hint">Ссылка одноразовая. Её покажу один раз — сразу отправь человеку: в Телеграме откроется бот, в браузере — страница входа.</p>
        <button class="btn btn-primary btn-lg btn-block" data-ok>Создать ссылку</button>`,
    });
    const rerender = () => {
      const v = s.body.querySelector("[name=label]")?.value || "";
      s.render(html`<label class="field"><span class="field-label">Кого (пометка для себя)</span><input class="input input-lg" name="label" maxlength="60" placeholder="Мама, Папа…" autocomplete="off" value="${v}"></label>
        <div class="field"><span class="field-label">Что получит</span>${seg("kind", [{ value: "new_user", label: "Свой бюджет" }, { value: "viewer", label: "Только просмотр" }], st.kind)}</div>
        <div class="field"><span class="field-label">${st.kind === "viewer" ? "Какой бюджет будет видеть" : "И пусть видит бюджет (необязательно)"}</span>
          <div class="chips wrap">${st.kind === "new_user" ? chip("нет", { on: !st.grant, act: "grant", val: "" }) : ""}${bl.map(b => chip(`${b.name} · ${b.owner?.name || ""}`, { on: st.grant === b.id, act: "grant", val: b.id }))}</div></div>
        <div class="field"><span class="field-label">Ссылка действует</span><div class="chips">${[1, 3, 7].map(d => chip(`${d} ${d === 1 ? "день" : d < 5 ? "дня" : "дней"}`, { on: st.days === d, act: "days", val: d }))}</div></div>
        <p class="field-hint">Ссылка одноразовая. Её покажу один раз — сразу отправь человеку: в Телеграме откроется бот, в браузере — страница входа.</p>
        <button class="btn btn-primary btn-lg btn-block" data-ok>Создать ссылку</button>`);
    };
    on(s.body, "click", "[data-seg=kind] .seg-btn", b => { st.kind = b.dataset.val; if (st.kind === "viewer" && !st.grant) st.grant = bl[0]?.id || ""; rerender(); });
    on(s.body, "click", "[data-act=grant]", b => { st.grant = b.dataset.val; rerender(); });
    on(s.body, "click", "[data-act=days]", b => { st.days = Number(b.dataset.val); rerender(); });
    on(s.body, "click", "[data-ok]", async () => {
      const label = s.body.querySelector("[name=label]").value.trim();
      if (!label) { toast("Напиши, для кого ссылка", { kind: "err" }); return; }
      if (st.kind === "viewer" && !st.grant) { toast("Выбери бюджет для просмотра", { kind: "err" }); return; }
      const body = { label, kind: st.kind, expires_days: st.days, bind: "any" };
      if (st.grant) body.grant_budget = st.grant;
      try { const r = await act("POST", "access/invites", body); s.close(); if (r) linksSheet(r); } catch {}
    });
  }
  function linksSheet(r) {
    const links = r.links || {};
    const copy = async (t, what) => { try { await navigator.clipboard.writeText(t); toast(`${what} скопирована`, { timeout: 1500 }); } catch { toast("Не получилось скопировать — выдели и скопируй вручную", { kind: "err" }); } };
    const s = openSheet({ roOk: true,
      title: `Приглашение: ${r.label || ""}`,
      body: html`<div class="note warn">${ico("alert", { size: 18 })}<span>Ссылки показываются один раз. Скопируй и отправь сейчас — потом их не будет видно, только отозвать.</span></div>
        ${links.telegram ? html`<div class="field"><span class="field-label">Через Телеграм (основной путь)</span><div class="tg-url"><code>${links.telegram}</code><button class="icon-btn" data-copy="tg" aria-label="Копировать">${ico("copy", { size: 18 })}</button></div></div>` : ""}
        ${links.web ? html`<div class="field"><span class="field-label">Через браузер (если нет Телеграма; почту сначала добавляют в Cloudflare)</span><div class="tg-url"><code>${links.web}</code><button class="icon-btn" data-copy="web" aria-label="Копировать">${ico("copy", { size: 18 })}</button></div></div>` : ""}
        <p class="field-hint">Действует до ${dt(r.expires_at)}, один раз.</p>
        <button class="btn btn-primary btn-lg btn-block" data-close>Готово</button>`,
    });
    on(s.body, "click", "[data-copy]", b => copy(b.dataset.copy === "tg" ? links.telegram : links.web, "Ссылка"));
  }

  on(el, "click", "[data-seg=tab] .seg-btn", b => { tab = b.dataset.val; if (tab === "audit") audit = null; draw(); });
  on(el, "click", "[data-act]", async b => {
    const a = b.dataset.act;
    if (a === "reload") { data = null; draw(); load(); }
    if (a === "invite") inviteSheet();
    if (a === "user") { const u = users().find(x => x.id === Number(b.dataset.id)); if (u) userSheet(u); }
    if (a === "grant") { const bud = (data.budgets || []).find(x => x.id === b.dataset.id); if (bud) grantSheet(bud); }
    if (a === "revoke") {
      if (!(await confirmSheet({ roOk: true, title: `Закрыть просмотр для «${b.dataset.name}»?`, text: `Человек перестанет видеть «${b.dataset.budget}» со следующего открытия.`, ok: "Закрыть", danger: true }))) return;
      try { await act("DELETE", `access/memberships/${b.dataset.mid}`, null, "Доступ закрыт"); } catch {}
    }
    if (a === "invite-revoke") {
      if (!(await confirmSheet({ roOk: true, title: `Отозвать приглашение «${b.dataset.label}»?`, text: "Ссылка перестанет работать.", ok: "Отозвать", danger: true }))) return;
      try { await act("DELETE", `access/invites/${b.dataset.id}`, null, "Приглашение отозвано"); } catch {}
    }
    if (a === "rename-budget") {
      const bud = (data.budgets || []).find(x => x.id === b.dataset.id); if (!bud) return;
      const { promptSheet } = await import("../ui.js");
      const name = await promptSheet({ roOk: true, title: "Название бюджета", label: `Сейчас: «${bud.name}» (до 60 знаков)`, value: bud.name, inputmode: "text", maxlength: 60 });
      if (name && name.trim() && name.trim() !== bud.name) { try { await act("PATCH", `access/budgets/${bud.id}`, { name: name.trim() }, "Переименовал"); } catch {} }
    }
  });
  draw();
  load();
}
