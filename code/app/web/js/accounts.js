// Аккаунты (docs/accounts.md, зона B3 §8.1): чей бюджет смотрим, роль, переключатель, «только просмотр»,
// закрытый доступ. Работает, только если ядро отвечает на GET /me; ядро без аккаунтов (404 на /me) — всё как раньше:
// заголовка X-Budget-Id нет, ключи кэша и устройства прежние.
import * as api from "./api.js";
import { S } from "./store.js";
import { html, ico, row, badge, toast, openSheet, render } from "./ui.js";

const ROLE = { owner: "мой", viewer: "только просмотр", admin_view: "просмотр админа" };

/** GET /me → {user, budgets, current_budget} | null (ядро без аккаунтов). 403 not_invited — бросает дальше. */
async function fetchMe() {
  if (api.isMock()) {
    // моки: аккаунты включаются ?accounts=1 (запоминается); /me собирается из общего состояния моков (имя, названия)
    const p = new URLSearchParams(location.search).get("accounts");
    if (p === "1") localStorage.setItem("mock_accounts", "1"); else if (p === "0") localStorage.removeItem("mock_accounts");
    if (localStorage.getItem("mock_accounts") !== "1") return null;
    try { return await api.apiGet("me", {}, { fresh: true }); } catch { return null; }
  }
  try { return await api.apiGet("me", {}, { fresh: true }); }
  catch (e) {
    if (e.status === 404 && e.details?.entity !== "budget") return null;   // маршрута /me нет — ядро без аккаунтов
    throw e;
  }
}

/** До первого запроса данных: узнать пользователя и выбрать бюджет (выбор на устройстве, если он ещё доступен). */
export async function initAccounts() {
  let me = await fetchMe();
  if (me && !Array.isArray(me.budgets)) me = null;   // старый /me (без бюджетов) — ядро без аккаунтов
  S.me = me;
  if (!me) { api.setBudget(null); S.budget = null; S.role = "owner"; return null; }
  const list = me.budgets || [];
  const saved = api.currentBudget();
  const pick = list.find(b => b.id === saved) || list.find(b => b.id === me.current_budget) || list.find(b => b.is_default) || list.find(b => b.role === "owner") || list[0];
  api.setBudget(pick?.id || null);
  S.budget = pick || null;
  S.role = pick?.role || "owner";
  document.documentElement.classList.toggle("ro", readOnly());
  return me;
}

/** Новый ответ GET /me (или PATCH me / access/budgets, которые отдают тот же MeOut): обновить всё, что приложение
 *  держит в памяти — S.me, открытый бюджет, роль, переключатель и плашку, — и сообщить экранам (B7: одно имя везде).
 *  Копий имени в приложении нет: показывается только то, что лежит в S.me. */
export function applyMe(me) {
  if (!me || !Array.isArray(me.budgets)) return;
  S.me = me;
  const cur = me.budgets.find(b => b.id === api.currentBudget());
  if (cur) { S.budget = cur; S.role = cur.role; }
  document.documentElement.classList.toggle("ro", readOnly());
  repaintAccounts();
  document.dispatchEvent(new CustomEvent("budget:me"));
}
/** Перечитать GET /me и разнести по экранам: после правки имени/названия, при возврате на вкладку. */
export async function refreshMe() {
  if (!S.me) return null;
  try { const me = await fetchMe(); if (me) applyMe(me); return me; }
  catch { return null; }                                         // нет сети — остаётся прежнее, ничего не ломаем
}
/** Подписка на «имя или бюджет изменились» (экран перерисовывается сам); возвращает отписку. */
export function onMeChange(fn) {
  document.addEventListener("budget:me", fn);
  return () => document.removeEventListener("budget:me", fn);
}
function repaintAccounts() {
  const slot = document.getElementById("budget-slot");
  if (slot) render(slot, sidebarSwitcher());
  document.querySelectorAll(".ro-bar b").forEach(b => { b.textContent = budgetName(); });
}
// имя или название поменяли с другого устройства — подтянуть при возврате на вкладку (не чаще раза в минуту)
{
  let last = Date.now();
  document.addEventListener("visibilitychange", () => {
    if (document.hidden || !S.me || Date.now() - last < 60000) return;
    last = Date.now(); refreshMe();
  });
}
export const canRenameBudget = () => !!S.me && (S.role === "owner" || !!S.me.user?.is_admin);

export const accountsOn = () => !!S.me;
/** Бюджет только для просмотра (чужой по выдаче или просмотр админа): записи нет. Признак ядра (FA) —
 *  user.can_write для current_budget; роль из списка бюджетов — тоже (что строже, то и действует). */
export const readOnly = () => !!S.me && (S.role !== "owner"
  || (S.me.user?.can_write === false && S.budget?.id != null && S.me.current_budget === S.budget.id));
export const isAdmin = () => !!S.me?.user?.is_admin;
export const budgetName = () => S.budget?.name || "Мой бюджет";

/** FA (T3-8): к аккаунту привязан или заменён вход — плашка на всех экранах, пока не нажали «Понятно». */
export function loginNotice() {
  const n = S.me?.user?.login_notice;
  if (!n) return "";
  const what = (n.login === "tg" ? "Телеграм" : "почта") + (n.value ? ` ${n.value}` : "");
  const when = n.at ? ` ${n.at.slice(8, 10)}.${n.at.slice(5, 7)} в ${n.at.slice(11, 16)}` : "";
  // FA T3-R1 / FA2: added — привязан вход, unlinked — админ отвязал (replace_* — старые плашки v62);
  // «Понятно» — только если сервер разрешает закрыть с этого входа
  const text = { unlinked: `Администратор отвязал вход${when}: ${what}.`, replaced: `Вход в аккаунт заменён${when}: ${what}.`, replace_requested: `Запрошена замена входа${when}: ${what}.`,
    replace_refused: `Кто-то пытался заменить вход${when}: ${what} — отказано.` }[n.action] || `К аккаунту привязан новый вход${when}: ${what}.`;
  const more = n.count > 1 ? ` И ещё ${n.count - 1} о входе.` : "";
  return html`<div class="note warn login-notice" role="status">${ico("alert", { size: 18 })}<span>${text}${more} Если это не ты — напиши администратору.</span>
    ${n.can_dismiss ? html`<button type="button" class="link-btn ro-keep" data-login-ok>Понятно</button>` : html`<span class="login-hint">Подтверди с прежнего входа</span>`}</div>`;
}
/** FA T3-R1: понятный текст отказа по входам (код — в details.reason ответа 403). */
const LOGIN_ERR = {
  replace_via_admin: "Заменить вход может только администратор — напиши ему.",
  notice_needs_old_login: "Эту плашку закрывает прежний вход — открой приложение там, где входил раньше.",
};
export const loginErrText = e => LOGIN_ERR[e?.details?.reason] || LOGIN_ERR[e?.code] || e?.message || "Не получилось";
document.addEventListener("click", async e => {
  const b = e.target.closest?.("[data-login-ok]");
  if (!b || b.disabled) return;
  b.disabled = true;
  try { await api.apiDirect("DELETE", "me/login-notice"); }
  catch (err) { b.disabled = false; toast(loginErrText(err), { kind: "err", timeout: 4500 }); return; } // 403 notice_needs_old_login
  document.querySelectorAll(".login-notice").forEach(x => x.remove());
  if (S.me?.user) S.me.user.login_notice = null;
  refreshMe(); // закрылись не все — оставшаяся плашка придёт с /me
});

/** Плашка над экраном в режиме просмотра (рисует topbar). */
export function roBanner() {
  if (!readOnly()) return "";
  return html`<button type="button" class="ro-bar" data-budget-switch>${ico("eye", { size: 16 })}<span><b>${budgetName()}</b> · только просмотр</span><span class="ro-bar-act">сменить</span></button>`;
}
/** Строка в боковом меню / «Ещё»: какой бюджет открыт, если их больше одного. */
export function switcherRow() {
  if (!S.me || (S.me.budgets || []).length < 2) return "";
  return row({ lead: html`<span class="more-ico">${ico("wallet", { size: 20 })}</span>`, title: budgetName(), sub: `${ROLE[S.role] || S.role} · сменить бюджет`, act: "budget-switch", chevron: true });
}
export function sidebarSwitcher() {
  if (!S.me || (S.me.budgets || []).length < 2) return "";
  return html`<button type="button" class="budget-pill ${readOnly() ? "ro" : ""}" data-budget-switch>${ico(readOnly() ? "eye" : "wallet", { size: 16 })}<span>${budgetName()}</span>${ico("chevD", { size: 14 })}</button>`;
}

/** Выбор бюджета: список из GET /me; выбор — полная перезагрузка (никаких данных прошлого бюджета в памяти). */
export function switchSheet() {
  const list = S.me?.budgets || [];
  const s = openSheet({ roOk: true,
    title: "Чей бюджет смотрю",
    body: html`<div class="card list sheet-list">${list.map(b => row({
      lead: html`<span class="more-ico">${ico(b.role === "owner" ? "wallet" : "eye", { size: 20 })}</span>`,
      title: b.name, sub: [ROLE[b.role] || b.role, b.role !== "owner" ? b.owner_name : ""].filter(Boolean).join(" · "), side: b.id === api.currentBudget() ? badge("открыт", "accent") : "",
      act: "pick-budget", attrs: `data-id="${String(b.id).replace(/[^\w-]/g, "")}"` }))}</div>
      ${list.some(b => b.role !== "owner") ? html`<p class="field-hint">Чужой бюджет открывается только для просмотра: записывать в нём нельзя.</p>` : ""}`,
  });
  s.body.addEventListener("click", e => {
    const b = e.target.closest("[data-act=pick-budget]");
    if (!b) return;
    if (b.dataset.id === api.currentBudget()) { s.close(); return; }
    api.setBudget(b.dataset.id);
    location.reload();
  });
}
document.addEventListener("click", e => { if (e.target.closest("[data-budget-switch], [data-act=budget-switch]")) { e.preventDefault(); switchSheet(); } });

// закрыли доступ к бюджету (404 entity=budget) или человек больше не приглашён — стереть этот бюджет с устройства
// и вернуться в свой; один раз за открытие, чтобы не крутиться в перезагрузках
api.onAccessLost(async (e, bid) => {
  if (!S.me) return;
  if (bid) await api.purgeBudget(bid);
  if (e.details?.reason === "not_invited") return;              // экран входа покажет boot
  if (sessionStorage.getItem("budget_lost_reload")) return;
  sessionStorage.setItem("budget_lost_reload", "1");
  const own = (S.me.budgets || []).find(b => b.role === "owner" && b.id !== bid);
  api.setBudget(own?.id || null);
  toast("Доступ к этому бюджету закрыт — открываю свой", { kind: "err", timeout: 4000 });
  setTimeout(() => location.reload(), 1200);
});
setTimeout(() => sessionStorage.removeItem("budget_lost_reload"), 20000);

// ------------------------------------------------------------------ до входа: приглашение и первый запуск
const fmtTill = ts => { try { const d = new Date(ts); return `${String(d.getDate()).padStart(2, "0")}.${String(d.getMonth() + 1).padStart(2, "0")} ${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`; } catch { return ""; } };
const appRoot = () => new URL(".", document.baseURI).href.replace(/join\/[^/]*\/?$/, "");

/** Токен приглашения из адреса {BASE}/join/<токен> (сервер отдаёт тот же index.html). */
export function joinToken() {
  const m = /\/join\/([A-Za-z0-9_-]{16,80})\/?$/.exec(location.pathname);
  return m ? m[1] : null;
}
/** Страница приглашения: кто пригласил и что даёт ссылка → «Принять» → в приложение. */
export async function renderJoin(host, token) {
  const { render, empty } = await import("./ui.js");
  const shell = body => render(host, html`<main class="main"><div class="screen join-screen" style="padding-top:32px">${body}</div></main>`);
  shell(html`<div class="card"><p class="muted">Проверяю приглашение…</p></div>`);
  let p;
  try { p = await api.apiGet(`join/${token}`, {}, { fresh: true }); }
  catch (e) {
    const gone = e.status === 404;
    shell(html`<div class="card">${empty({ emoji: "🔒", title: gone ? "Ссылка недействительна" : "Не получилось открыть приглашение", text: gone ? "Попроси новую у того, кто её прислал." : (e.message || "Проверь интернет и открой ссылку ещё раз.") })}</div>`);
    return;
  }
  const what = p.kind === "new_user"
    ? (p.grant_budget ? `Свой бюджет — и просмотр бюджета «${p.grant_budget}».` : "Свой бюджет: свои счета, траты и долги.")
    : `Просмотр бюджета «${p.grant_budget || ""}» — только чтение.`;
  // вход «этот компьютер» (local / lan_pin) не даёт ни почты, ни Telegram id — принять приглашение так нельзя (403 no_identity)
  let mode = "";
  try { mode = (await api.apiGet("me", {}, { fresh: true }))?.auth_mode || ""; } catch {}
  const noId = mode === "local" || mode === "lan_pin";
  const where = html`<div class="note info">${ico("info", { size: 18 })}<span>Принять приглашение можно в Телеграме — открой ссылку из чата или кнопкой бота, — или в браузере на сервере, войдя своей почтой.</span></div>`;
  shell(html`<div class="card join-card">
      <div class="join-ico">${ico("userPlus", { size: 28 })}</div>
      <h2>${p.invited_by ? `${p.invited_by} приглашает тебя` : "Приглашение"}</h2>
      <p class="sheet-text">${what}</p>
      ${p.expires_at ? html`<p class="field-hint">Ссылка действует до ${fmtTill(p.expires_at)}, один раз.</p>` : ""}
      ${noId ? where : html`<button class="btn btn-primary btn-lg btn-block" data-accept>Принять</button>`}
    </div>`);
  host.querySelector("[data-accept]")?.addEventListener("click", async ev => {
    const b = ev.currentTarget; b.disabled = true;
    try {
      const me = await api.apiDirect("POST", "join", { token });
      const own = (me?.budgets || []).find(x => x.role === "owner") || me?.budgets?.[0];
      if (own) api.setBudget(own.id);
      location.replace(appRoot());
    } catch (e) {
      b.disabled = false;
      if (e.details?.reason === "no_identity") { const box = document.createElement("div"); render(box, where); b.replaceWith(box); return; }
      toast(e.status === 404 ? "Ссылка недействительна — попроси новую" : (e.message || "Не получилось"), { kind: "err", timeout: 4000 });
    }
  });
}
/** Сервер ещё не настроен (403 setup_required): код первого запуска из журнала сервера → POST /setup → админ. */
export async function renderSetupCode(host) {
  const { render } = await import("./ui.js");
  render(host, html`<main class="main"><div class="screen" style="padding-top:32px"><div class="card join-card">
    <div class="join-ico">${ico("lock", { size: 28 })}</div>
    <h2>Первый запуск</h2>
    <p class="sheet-text">Сервер ещё не настроен. Введи код первого запуска — его печатает журнал сервера при старте. Кто введёт код, станет администратором.</p>
    <label class="field"><span class="field-label">Код</span><input class="input input-lg" name="code" autocomplete="one-time-code" autocapitalize="characters" spellcheck="false" maxlength="16"></label>
    <label class="field"><span class="field-label">Как тебя зовут (необязательно)</span><input class="input" name="name" maxlength="60" autocomplete="name"></label>
    <button class="btn btn-primary btn-lg btn-block" data-ok>Продолжить</button></div></div></main>`);
  host.querySelector("[data-ok]").addEventListener("click", async ev => {
    const code = host.querySelector("[name=code]").value.trim().toUpperCase(), name = host.querySelector("[name=name]").value.trim();
    if (!code) { toast("Нужен код", { kind: "err" }); return; }
    const b = ev.currentTarget; b.disabled = true;
    try { await api.apiDirect("POST", "setup", name ? { code, name } : { code }); location.reload(); }
    catch (e) { b.disabled = false; toast(e.details?.fields?.code || e.message || "Код не подошёл", { kind: "err", timeout: 4000 }); }
  });
}
