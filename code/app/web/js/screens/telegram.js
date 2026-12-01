// Настройки → «Телеграм» (отзыв владельца №25): токен бота (только запись: «задан · изменён ДАТА», «Заменить» / «Удалить»,
// значение никогда не показываем и не храним — уходит напрямую, мимо очереди и IndexedDB), разрешённые Telegram id,
// ссылка Mini App, сводка (вкл/выкл, день, время), статус бота; прочие настройки ядра (комиссия кредитных, курс, базовый путь).
// API — B1: GET/PATCH settings/telegram, PUT/DELETE settings/telegram/token. Пока ядро не умеет — честная заглушка.
import { html, render, ico, row, toggle, chip, badge, on, toast, openSheet, promptSheet, confirmSheet, empty, skeletonRows } from "../ui.js";
import { fmtDate, fmtTime, fmtRate } from "../format.js";
import { S, accounts, loadMeta } from "../store.js";
import { apiGet, apiDirect, isMock, invalidate } from "../api.js";
import { topbar } from "./common.js";
import { tg } from "../tg.js";
import { accountsOn, isAdmin } from "../accounts.js";

const WD = ["пн", "вт", "ср", "чт", "пт", "сб", "вс"];
const STATUS = {
  running: { t: "работает", k: "pos" }, no_token: { t: "нет токена", k: "warn" }, disabled: { t: "выключен", k: "" }, error: { t: "ошибка", k: "neg" },
};
// коды ядра (§4.17): 403 — из Mini App нельзя менять токен и список id; 422 invalid_token; 503 telegram_unavailable
const why = e => (e?.status === 403 ? "Из Телеграма это менять нельзя — откройте приложение в браузере"
  : e?.code === "invalid_token" ? "Телеграм не принял токен — проверьте у @BotFather"
  : e?.code === "telegram_unavailable" || e?.status === 503 ? "Телеграм сейчас недоступен — попробуйте позже"
  : e?.status === 0 ? "Нет связи — ничего не отправлено" : e?.message || "Не получилось");
const unwrap = r => (r && typeof r === "object" && r.data && typeof r.data === "object" && r.token_set === undefined ? r.data : r);

export async function mount(el, params, ctx) {
  let t = null, err = null;
  async function load() {
    try { t = unwrap(await apiGet("settings/telegram", {}, { fresh: true })); err = null; }
    catch (e) { err = e; }
    draw();
  }
  const save = async (patch, msg = "Сохранил") => {
    try { t = unwrap(await apiDirect("PATCH", "settings/telegram", patch)); tg.haptic?.("select"); toast(msg, { timeout: 1500 }); }
    catch (e) { toast(why(e), { kind: "error" }); }
    draw();
  };

  function view() {
    const head = topbar({ title: "Телеграм", back: true });
    if (err) {
      const notYet = err.status === 404 || err.status === 501 || isMock();
      return html`${head}<div class="screen">${empty({ emoji: notYet ? "🗓️" : "📡", title: notYet ? "Ядро ещё не умеет" : "Не загрузилось",
        text: notYet ? "Настройки бота появятся, когда ядро добавит их (B1). Сейчас токен и id задаются в файле .env на сервере." : err.message,
        action: notYet ? "" : html`<button class="btn btn-primary" data-act="reload">Повторить</button>` })}</div>`;
    }
    if (!t) return html`${head}<div class="screen">${skeletonRows(4)}</div>`;
    const st = STATUS[t.status] || { t: t.status || "—", k: "" };
    const d = t.digest || {};
    const s = S.meta?.settings || {};
    return html`${head}<div class="screen">
      <div class="card tg-status">
        <span class="more-ico tg-ico">${ico("bot", { size: 22 })}</span>
        <div class="row-main"><div class="row-title">${t.bot_username ? `@${t.bot_username}` : "Бот"}</div>
          <div class="row-sub">${t.status_detail || (t.status === "no_token" ? "задайте токен — бот запустится сам" : t.status === "running" ? "отвечает только разрешённым id" : "")}</div></div>
        ${badge(st.t, st.k)}
      </div>

      <div class="sec-title"><span>Токен бота</span></div>
      <div class="card">
        <div class="tg-token"><span class="pick-main"><small>Токен</small>${t.token_set ? html`задан${t.token_changed_at ? ` · изменён ${fmtDate(t.token_changed_at.slice(0, 10), { year: true })} ${fmtTime(t.token_changed_at)}` : ""}` : "не задан"}</span>
          <span class="tg-dots" aria-hidden="true">${t.token_set ? "••••••••" : ""}</span></div>
        <div class="btn-row" style="margin-top:10px">
          <button class="btn btn-sm btn-primary" data-act="token">${t.token_set ? "Заменить" : "Задать токен"}</button>
          ${t.token_set ? html`<button class="btn btn-sm btn-danger-soft" data-act="token-del">Удалить</button>` : ""}
        </div>
        ${tg.active ? html`<p class="field-hint" style="margin:8px 0 0;color:var(--warn)">Токен и список id меняются только из браузера — из Телеграма ядро это не разрешает.</p>` : ""}
        <p class="field-hint" style="margin:8px 0 0">Токен выдаёт @BotFather. Здесь его видно только при вводе — дальше он хранится только на сервере и не показывается.</p>
        ${toggle("enabled", !!t.enabled, { label: "Бот включён", sub: "выключите, если токен временно не нужен" })}
      </div>

      <div class="sec-title"><span>Кому бот отвечает</span></div>
      ${accountsOn() ? html`<div class="card">
        <div class="chips wrap">${(t.allowed_user_ids || []).map(id => chip(String(id), { cls: "on" }))}</div>
        <p class="field-hint" style="margin:8px 0 0">Бот отвечает людям из «Доступа» (у кого есть вход через Телеграм). Добавить человека — пригласить его в «Доступе».</p>
        ${isAdmin() ? html`<a class="btn btn-soft btn-block" href="#/access" style="margin-top:8px">${ico("shield", { size: 18 })} Открыть «Доступ»</a>` : ""}
      </div>` : html`<div class="card">
        <div class="chips wrap">${(t.allowed_user_ids || []).map(id => chip(html`${id} ${ico("x", { size: 14 })}`, { act: "id-del", val: String(id), cls: "on" }))}
          ${chip(html`${ico("plus", { size: 14 })} добавить id`, { act: "id-add", cls: "dashed" })}</div>
        <p class="field-hint" style="margin:8px 0 0">Telegram id — число; узнать свой: написать боту @userinfobot. Остальным бот не отвечает.</p>
      </div>`}

      <div class="sec-title"><span>Mini App</span></div>
      <div class="card">${t.miniapp_url ? html`
        <div class="tg-url"><code>${t.miniapp_url}</code><button class="icon-btn" data-act="copy-url" aria-label="Копировать">${ico("copy", { size: 18 })}</button></div>
        <p class="field-hint" style="margin:8px 0 0">В @BotFather: Bot Settings → Menu Button → этот адрес — кнопка откроет приложение прямо в Телеграме.</p>`
        : html`<p class="field-hint" style="margin:0">Адрес приложения для Телеграма (только https), например https://hub.example.com/budget/tg/</p>`}
        <div class="btn-row" style="margin-top:8px"><button class="btn btn-sm" data-act="url-edit">${t.miniapp_url ? "Изменить адрес" : "Задать адрес"}</button>
          ${t.miniapp_url ? html`<button class="btn btn-sm btn-danger-soft" data-act="url-del">Убрать</button>` : ""}</div></div>

      <div class="sec-title"><span>Сводка</span></div>
      <div class="card">
        ${toggle("digest_enabled", !!d.enabled, { label: "Присылать сводку", sub: "траты, «на руках», ближайшие события" })}
        ${d.enabled ? html`<div class="chips" style="margin-top:8px">${chip("каждый день", { on: d.period === "daily", act: "period", val: "daily" })}${chip("раз в неделю", { on: d.period === "weekly", act: "period", val: "weekly" })}</div>
          ${d.period === "weekly" ? html`<div class="chips" style="margin-top:8px">${WD.map((w, i) => chip(w, { on: Number(d.weekday) === i + 1, act: "weekday", val: String(i + 1) }))}</div>` : ""}
          <label class="field" style="margin-top:10px"><span>Время</span><input class="input" type="time" data-time value="${d.time || "21:00"}" step="300"></label>` : ""}
      </div>

      <div class="sec-title"><span>Прочее</span></div>
      <div class="card list">
        ${creditCards().map(a => row({ lead: html`<span class="more-ico">${ico("percent", { size: 20 })}</span>`, title: `Кредитные средства · ${a.name}`, sub: `комиссия ${((a.transfer_fee_bp || 0) / 100).toString().replace(".", ",")} % — галочка «+3%» при вводе`, act: "fee", attrs: `data-id="${a.id}"`, chevron: true }))}
        ${row({ lead: html`<span class="more-ico">${ico("coins", { size: 20 })}</span>`, title: "Курс по умолчанию", sub: `$1 = ${fmtRate(s.fallback_rate_e4 || 873000)} — если нет ни НБКР, ни ручного`, act: "fallback", chevron: true })}
        ${row({ lead: html`<span class="more-ico">${ico("folder", { size: 20 })}</span>`, title: "Базовый путь", sub: S.meta?.base_path ? `${S.meta.base_path}/ · задаётся на сервере` : "/ (локально) · задаётся на сервере" })}
      </div>
    </div>`;
  }
  function draw() { render(el, view()); }
  const creditCards = () => accounts().filter(a => a.kind === "credit_card");

  function tokenSheet() {
    let inp = null;
    const s = openSheet({
      onClose: () => { if (inp) inp.value = ""; }, // значение не задерживается даже в DOM
      title: t?.token_set ? "Заменить токен" : "Токен бота",
      body: html`<label class="field"><span>Токен от @BotFather</span>
          <input class="input" type="password" data-tok autocomplete="off" autocapitalize="off" spellcheck="false" inputmode="text" placeholder="123456789:AA…"></label>
        <p class="field-hint">Проверю токен в Телеграме и перезапущу бота. Значение не сохраняется на этом устройстве.</p>
        <button class="btn btn-primary btn-block" data-ok>Сохранить</button>`,
    });
    inp = s.body.querySelector("[data-tok]");
    setTimeout(() => inp.focus(), 50);
    s.body.querySelector("[data-ok]").onclick = async () => {
      const token = inp.value.trim();
      if (!/^\d{5,}:[\w-]{20,}$/.test(token)) { toast("Не похоже на токен: «цифры:буквы»", { kind: "error" }); return; }
      const btn = s.body.querySelector("[data-ok]"); btn.disabled = true;
      try {
        t = unwrap(await apiDirect("PUT", "settings/telegram/token", { token }));
        inp.value = ""; s.close(); toast(t.status === "running" ? "Токен принят — бот работает" : "Токен сохранён"); tg.haptic?.("success");
      } catch (e) {
        toast(why(e), { kind: "error" });
        btn.disabled = false;
      }
      draw();
    };
  }

  on(el, "click", "[data-act]", async b => {
    const a = b.dataset.act;
    if (a === "reload") load();
    if (a === "token") tokenSheet();
    if (a === "token-del") {
      if (!(await confirmSheet({ title: "Удалить токен?", text: "Бот остановится. Задать новый можно в любой момент.", ok: "Удалить", danger: true }))) return;
      try { t = unwrap(await apiDirect("DELETE", "settings/telegram/token")); toast("Токен удалён"); } catch (e) { toast(why(e), { kind: "error" }); }
      draw();
    }
    if (a === "id-add") {
      const v = await promptSheet({ title: "Добавить Telegram id", label: "Число из @userinfobot", value: "", inputmode: "numeric" });
      const id = Number(String(v || "").trim());
      if (!Number.isInteger(id) || id <= 0) { if (v) toast("Нужно число", { kind: "error" }); return; }
      await save({ allowed_user_ids: [...new Set([...(t.allowed_user_ids || []), id])] }, "id добавлен");
    }
    if (a === "id-del") {
      const id = Number(b.dataset.val);
      if ((t.allowed_user_ids || []).length === 1 && !(await confirmSheet({ title: "Убрать последний id?", text: "Бот перестанет отвечать всем.", ok: "Убрать", danger: true }))) return;
      await save({ allowed_user_ids: (t.allowed_user_ids || []).filter(x => x !== id) }, "id убран");
    }
    if (a === "copy-url") { try { await navigator.clipboard.writeText(t.miniapp_url); toast("Адрес скопирован"); } catch { toast(t.miniapp_url); } }
    if (a === "period") await save({ digest: { ...t.digest, enabled: true, period: b.dataset.val } });
    if (a === "weekday") await save({ digest: { ...t.digest, weekday: Number(b.dataset.val) } });
    if (a === "fee") {
      const acc = S.acc.get(Number(b.dataset.id));
      if (!acc) return;
      const v = await promptSheet({ title: "Комиссия кредитных средств", label: `Процент для «${acc.name}», например 3`, value: String((acc.transfer_fee_bp || 0) / 100).replace(".", ","), inputmode: "decimal" });
      const n = Number(String(v || "").replace(",", "."));
      if (!v || !Number.isFinite(n) || n < 0 || n > 20) return;
      try {
        await apiDirect("PATCH", `accounts/${acc.id}`, { version: acc.version, transfer_fee_bp: Math.round(n * 100) });
        invalidate("meta", "accounts"); await loadMeta({ fresh: true }); toast("Сохранил");
      } catch (e) { toast(e.status === 409 ? "Счёт успели изменить — откройте заново" : why(e), { kind: "error" }); }
      draw();
    }
    if (a === "fallback") {
      const s = S.meta.settings;
      const v = await promptSheet({ title: "Курс по умолчанию", label: "Сом за $1, если нет ни НБКР, ни ручного (например 87,3)", value: String((s.fallback_rate_e4 || 873000) / 10000).replace(".", ","), inputmode: "decimal" });
      const n = Number(String(v || "").replace(",", "."));
      if (!v || !Number.isFinite(n) || n <= 0) return;
      try { await apiDirect("PATCH", "settings", { fallback_rate_e4: Math.round(n * 10000) }); S.meta.settings.fallback_rate_e4 = Math.round(n * 10000); toast("Сохранил"); } catch (e) { toast(why(e), { kind: "error" }); }
      draw();
    }
    if (a === "url-edit") {
      const v = await promptSheet({ title: "Адрес Mini App", label: "https://… — где открыт этот же сайт, путь …/tg/", value: t.miniapp_url || "", inputmode: "url", placeholder: "https://hub.example.com/budget/tg/" });
      if (v === null || v === undefined) return;
      const url = String(v).trim();
      if (url && !/^https:[/][/]\S+$/.test(url)) { toast("Нужен адрес, начинающийся с https://", { kind: "error" }); return; }
      await save({ miniapp_url: url }, url ? "Адрес сохранён" : "Адрес убран");
    }
    if (a === "url-del") await save({ miniapp_url: "" }, "Адрес убран");
  });
  on(el, "change", "input[type=checkbox]", async i => {
    if (i.name === "enabled") await save({ enabled: i.checked }, i.checked ? "Бот включён" : "Бот выключен");
    if (i.name === "digest_enabled") await save({ digest: { ...t.digest, enabled: i.checked } });
  });
  on(el, "change", "[data-time]", async i => { if (/^\d{2}:\d{2}$/.test(i.value)) await save({ digest: { ...t.digest, time: i.value } }); });

  draw();
  load();
}
