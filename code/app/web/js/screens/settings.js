// Настройки (contract.md §1.1): тема, курс вручную, счета (остаток «сейчас»), счёт по умолчанию, 3% по займу,
// окно средних, порог разовой траты, сводка бота, резервные копии, выгрузка в Excel (волна 3), режим моков, очередь.
import { html, raw, render, ico, row, toggle, chip, badge, seg, on, $, toast, openSheet, promptSheet, confirmSheet, empty } from "../ui.js";
import { fmtRate, money, fmtNum, fmtDate, parseAmount, toInput, todayStr, thisMonth, addMonths, fmtMonth } from "../format.js";
import { S, hasFeature, accounts, accShort, entityPatch, entityValue, loadMeta, clearOverlay } from "../store.js";
import { apiGet, apiSend, apiDirect, authHeaders, isMock, fileUrl, resetMockState, invalidate, mockServerLog, queueItems } from "../api.js";
import { topbar, accIcon } from "./common.js";
import { tg } from "../tg.js";
import { applyThemePref, swInfo, applyUpdate } from "../app.js";
import { paySheet, paySub } from "./paysheet.js";
import { BUILD } from "../version.js";
import { accountsOn, isAdmin, readOnly, switcherRow, applyMe, onMeChange, canRenameBudget, budgetName, refreshMe, loginErrText } from "../accounts.js";

const errText = e => (e?.details?.fields ? Object.values(e.details.fields)[0] : "") || e?.message || "Не получилось";

export async function mount(el, params, ctx) {
  let backups = null, swLine = null;
  // бюджет «только просмотр»: настроек бюджета, Excel, копий, Телеграма нет (ядро ответит 403 owner_only/admin_only)
  const own = !readOnly(), admin = !accountsOn() || isAdmin();
  if (own) apiGet("backups").then(b => { backups = b.items; draw(); }).catch(() => { backups = []; draw(); });
  // напоминания человека (волна 6, п. 5) — свои у каждого; на ядре без них — null, строки нет
  let rem = null, bpw = null, pay = null;
  if (own) apiGet("settings/pay", {}, { fresh: true }).then(r => { pay = r; draw(); }).catch(() => {});
  // пароль зашифрованной копии в бот (волна 6, п. 7): только запись; на ядре без него — строки нет
  if (own) apiGet("settings/backup-password", {}, { fresh: true }).then(r => { bpw = r; draw(); }).catch(() => {});
  if (accountsOn()) apiGet("me/reminders", {}, { fresh: true }).then(r => { rem = r; draw(); }).catch(() => {});
  const set = () => ({ ...S.meta.settings, ...Object.fromEntries(Object.keys(S.meta.settings).map(k => [k, entityValue("settings", 1, k, S.meta.settings[k])])) });
  function view() {
    const s = set();
    const theme = localStorage.getItem("budget_theme") || "auto";
    const r = S.meta.rate;
    return html`${topbar({ title: "Настройки", back: true })}<div class="screen">
      ${!tg.active ? html`<div class="sec-title"><span>Вид</span></div>${seg("theme", [{ value: "auto", label: "Системная" }, { value: "light", label: "Светлая" }, { value: "dark", label: "Тёмная" }], theme)}` : ""}

      <div class="sec-title"><span>«Месяц» открывать</span></div>
      ${seg("month_open", [{ value: "current", label: "Текущий" }, { value: "last_full", label: "Последний полный" }], localStorage.getItem("month_open") === "last_full" ? "last_full" : "current")}
      <p class="field-hint" style="padding:0 4px;margin-top:-4px">Выбранный вручную месяц сохраняется, пока вы не откроете вкладку заново.</p>

      ${accountsOn() ? html`<div class="sec-title"><span>Аккаунт</span></div>
      <div class="card list">
        ${row({ lead: html`<span class="more-ico">${ico("user", { size: 20 })}</span>`, title: S.me.user?.name || "Моё имя", sub: "твоё имя: «Доступ», журнал, у тех, кто смотрит твой бюджет", act: "me-name", chevron: true })}
        ${S.budget ? row({ lead: html`<span class="more-ico">${ico("wallet", { size: 20 })}</span>`, title: `Бюджет: «${budgetName()}»`,
          sub: canRenameBudget() ? "название — тап, чтобы переименовать" : "название задаёт владелец бюджета", ...(canRenameBudget() ? { act: "budget-name", chevron: true } : {}) }) : ""}
        ${switcherRow()}
        ${isAdmin() ? row({ lead: html`<span class="more-ico">${ico("shield", { size: 20 })}</span>`, title: "Доступ", sub: "люди, кто что видит, приглашения, журнал", act: "access", chevron: true }) : ""}
        ${rem ? row({ lead: html`<span class="more-ico">${ico("bell", { size: 20 })}</span>`, title: "Напоминания в боте", sub: rem.enabled ? `в ${rem.time} · ${[rem.promises && "обещания", rem.incomes && "доходы", rem.obligations && "платежи", rem.credit && "кредитка"].filter(Boolean).join(", ") || "ничего не выбрано"}` : "выключены", act: "reminders", chevron: true }) : ""}
        ${row({ lead: html`<span class="more-ico">${ico("monitor", { size: 20 })}</span>`, title: "Вход с другого устройства", sub: linkSub(), act: "me-link", chevron: true })}
      </div>` : ""}
      ${own ? html`
      <div class="sec-title"><span>Курс доллара</span></div>
      <div class="card list">${row({ lead: html`<span class="more-ico">${ico("coins", { size: 20 })}</span>`, title: `$1 = ${fmtRate(r.rate_e4)}`, sub: r.source === "manual" ? `ручной с ${fmtDate(r.date)} · перекрывает НБКР` : r.source === "nbkr" ? `НБКР на ${fmtDate(r.date)}` : "по умолчанию", act: "rate", chevron: true })}</div>

      <div class="sec-title"><span>Счета</span></div>
      <div class="card list">${accounts().map(a => row({ lead: html`<span class="acc-ico acc-${a.kind}">${accIcon(a.kind)}</span>`, title: a.name,
        sub: a.kind === "credit_card" ? (a.balance > 0 ? `свои ${money(a.balance)} сверху · доступно ${money(a.credit_available)}` : `использовано ${money(a.credit_used)} из ${money(a.credit_limit, { round: true })}`) : `${money(a.balance, { cur: a.currency })} на ${fmtDate(a.balance_as_of?.slice(0, 10))}`,
        side: s.default_account_id === a.id ? badge("по умолчанию", "accent") : "", act: "acc", attrs: `data-id="${a.id}"`, chevron: true }))}</div>
      <p class="field-hint" style="padding:0 4px">Тап по счёту — «сейчас на счёте столько» (снимок остатка), счёт по умолчанию и слова, по которым ввод узнаёт счёт.</p>

      ${pay ? html`<div class="sec-title"><span>Долги</span></div>
      <div class="card list">${row({ lead: html`<span class="more-ico">${ico("handCoins", { size: 20 })}</span>`, title: "Возврат долга по ссылке", sub: paySub(pay), act: "pay", chevron: true })}</div>` : ""}

      <div class="sec-title"><span>Категории</span></div>
      <div class="card list">${row({ lead: html`<span class="more-ico">${ico("grid", { size: 20 })}</span>`, title: "Группы и категории", sub: "добавить, переименовать, значок, цвет, порядок, скрыть, удалить", act: "categories", chevron: true })}</div>

      <div class="sec-title"><span>Как считать</span></div>
      <div class="card">
        ${toggle("loan_fee_to_debt", s.loan_fee_to_debt, { label: "3% кредитки по займу — в долг человека", sub: "займ 3 000 = 3 090, как в журнале; выкл. — мой расход «Комиссия 3%»" })}
        ${toggle("hints_enabled", s.hints_enabled, { label: "Подсказки", sub: "экономия, напоминания, непонятные операции" })}
        <button class="pick" data-act="avg" style="margin-top:6px"><span class="pick-main"><small>Средние траты — окно</small>${s.avg_window_months} полных месяца</span>${ico("chevR", { size: 18 })}</button>
        <button class="pick" data-act="thr" style="margin-top:8px"><span class="pick-main"><small>Крупная разовая трата — не в средние, от</small>${money(s.avg_one_off_threshold, { round: true })}</span>${ico("chevR", { size: 18 })}</button>
        <button class="pick" data-act="overdue" style="margin-top:8px"><span class="pick-main"><small>Долг без обещания — «просрочен» через</small>${s.overdue_days} дней</span>${ico("chevR", { size: 18 })}</button>
      </div>` : ""}
      ${own && admin ? html`
      <div class="sec-title"><span>Телеграм</span></div>
      <div class="card list">${row({ lead: html`<span class="more-ico">${ico("bot", { size: 20 })}</span>`, title: "Бот и Mini App", sub: "токен, кому отвечает, ссылка Mini App, сводка", href: "", act: "telegram", chevron: true })}</div>
      ${hasFeature("tg_settings") ? "" : html`<div class="card">
        ${toggle("digest_enabled", s.digest?.enabled, { label: "Присылать сводку", sub: "траты, «на руках», ближайшие события" })}
        <div class="chips" style="margin-top:8px">${chip("каждый день в 21:00", { on: s.digest?.period === "daily", act: "digest", val: "daily" })}${chip("по воскресеньям в 21:00", { on: s.digest?.period === "weekly", act: "digest", val: "weekly" })}</div>
      </div>`}` : ""}
      ${own ? html`
      <div class="sec-title"><span>Excel и копии</span></div>
      <div class="card list">
        ${row({ lead: html`<span class="more-ico" style="background:rgba(33,115,70,.13);color:#217346">${ico("excel")}</span>`, title: "Скачать Excel", sub: "книга того же вида, что «Долговая яма» · будет в волне 3", side: badge("скоро", "accent"), act: "excel" })}
        ${row({ lead: html`<span class="more-ico">${ico("archive")}</span>`, title: "Сделать резервную копию", sub: "база + фото, zip; автоматически раз в сутки", act: "backup" })}
        ${bpw ? row({ lead: html`<span class="more-ico">${ico("lock", { size: 20 })}</span>`, title: "Пароль копии в бот", sub: bpw.set ? `задан${bpw.changed_at ? ` · изменён ${fmtDate(bpw.changed_at.slice(0, 10))}` : ""}` : "не задан — копия в бот не уходит", act: "backup-pw", chevron: true }) : ""}
      </div>
      ${backups === null ? "" : backups.length ? html`<div class="card list">${backups.map(b => row({ lead: html`<span class="more-ico" style="background:var(--surface-3);color:var(--text-2)">${ico("download", { size: 18 })}</span>`, title: b.name, sub: `${fmtDate(b.created_at.slice(0, 10), { year: true })} ${b.created_at.slice(11, 16)} · ${(b.size / 1024 / 1024).toFixed(1).replace(".", ",")} МБ`, act: "dl", attrs: `data-name="${b.name}"` }))}</div>` : ""}` : ""}

      <div class="sec-title"><span>Связь и данные</span></div>
      <div class="card list">
        ${row({ lead: html`<span class="more-ico">${ico("cloud")}</span>`, title: "Очередь отправки", sub: "что ещё не ушло на сервер", act: "queue", chevron: true })}
        ${own ? row({ lead: html`<span class="more-ico">${ico("sparkle")}</span>`, title: "Первый запуск", sub: "счета, бот, курс — мастер для новой установки", act: "setup", chevron: true }) : ""}
        ${row({ lead: html`<span class="more-ico">${ico("refresh")}</span>`, title: "Обновить данные", sub: "перечитать справочники и кэш", act: "refresh" })}
        ${isMock() ? row({ lead: html`<span class="more-ico" style="background:var(--warn-soft);color:var(--warn)">${ico("zap")}</span>`, title: "Режим моков включён", sub: `данные из docs/fixtures · «сервер моков» принял ${mockServerLog().length} записей`, side: html`<button class="btn btn-sm" data-act="mock-reset">Сбросить</button>` }) : ""}
      </div>
      <div class="sec-title"><span>О приложении</span></div>
      <div class="card about">
        <div class="about-head"><img src="icons/icon.svg" alt="" width="48" height="48"><div><b>Ab1emoney</b><div class="row-sub">Абли Мани · ${S.meta.app_version} · API v${S.meta.api_version}</div></div></div>
        <div class="row-sub" style="margin-top:8px" data-build>Сборка ${BUILD} · ${swLine || "проверяю service worker…"}</div>
        <p class="field-hint" style="margin:10px 0 0">Иконки — собственный тонкий набор в духе Lucide/UIcons thin (без внешних загрузок). Тёмная тема — по палитре Obsidian Things (colineckert/obsidian-things). Шрифт — системный.</p>
      </div>
      <p class="muted" style="text-align:center;font-size:12.5px">Ab1emoney ${S.meta.app_version} · API v${S.meta.api_version} · ${tg.active ? "Telegram Mini App" : "веб"} · ${isMock() ? "моки" : "ядро"}</p>
    </div>`;
  }
  function draw() { render(el, view()); }
  const patchSettings = async patch => {
    await entityPatch("settings", 1, patch, { path: "settings", label: "настройки" });
    Object.assign(S.meta.settings, patch);
    tg.haptic("select");
  };
  on(el, "click", "[data-seg=month_open] .seg-btn", b => { localStorage.setItem("month_open", b.dataset.val); tg.haptic("select"); draw(); });
  on(el, "click", "[data-seg=theme] .seg-btn", b => { localStorage.setItem("budget_theme", b.dataset.val); applyThemePref(); draw(); });
  on(el, "change", "input[type=checkbox]", async i => {
    if (i.name === "digest_enabled") await patchSettings({ digest: { ...set().digest, enabled: i.checked } });
    else await patchSettings({ [i.name]: i.checked });
    toast("Сохранил", { timeout: 1500 });
  });
  on(el, "click", "[data-act]", async b => {
    const a = b.dataset.act;
    const s = set();
    if (a === "digest") { await patchSettings({ digest: { ...s.digest, enabled: true, period: b.dataset.val } }); draw(); }
    if (a === "avg") { const v = await promptSheet({ roOk: true, title: "Окно средних трат", label: "Сколько последних полных месяцев брать (1–12)", value: String(s.avg_window_months), inputmode: "numeric" }); const n = Number(v); if (n >= 1 && n <= 12) { await patchSettings({ avg_window_months: n }); draw(); } }
    if (a === "thr") { const v = await promptSheet({ roOk: true, title: "Крупная трата", label: "От скольки сом трата не входит в средние", value: toInput(s.avg_one_off_threshold) }); const n = parseAmount(v); if (n) { await patchSettings({ avg_one_off_threshold: n }); draw(); } }
    if (a === "overdue") { const v = await promptSheet({ roOk: true, title: "Просрочка", label: "Через сколько дней без обещания долг считать просроченным (7–365)", value: String(s.overdue_days), inputmode: "numeric" }); const n = Number(v); if (n >= 7 && n <= 365) { await patchSettings({ overdue_days: n }); draw(); } }
    if (a === "rate") ctx.go("#/onhand");
    if (a === "telegram") ctx.go("#/telegram");
    if (a === "setup") { localStorage.removeItem("setup_skipped"); ctx.go("#/setup"); }
    if (a === "acc") accSheet(S.acc.get(Number(b.dataset.id)));
    if (a === "categories") ctx.go("#/categories");
    if (a === "access") ctx.go("#/access");
    if (a === "me-name") {
      const name = await promptSheet({ roOk: true, title: "Моё имя", label: "Как тебя видят в «Доступе» и журнале", value: S.me?.user?.name || "", inputmode: "text", maxlength: 60, hint: "Имя одно на весь аккаунт: меняется везде сразу — в «Доступе», в журнале, в боте и у тех, кто смотрит твой бюджет." });
      if (name === null) return;
      const v = name.split(/\s+/).filter(Boolean).join(" ");
      if (!v) { toast("Имя не может быть пустым", { kind: "err" }); return; }
      if (v !== S.me?.user?.name) {
        try { applyMe(await apiDirect("PATCH", "me", { name: v })); toast("Сохранил"); } catch (e) { toast(errText(e), { kind: "err" }); }
      }
    }
    if (a === "budget-name") {
      if (!canRenameBudget() || !S.budget) return;
      const name = await promptSheet({ roOk: true, title: "Название бюджета", label: "Как называется этот бюджет (до 60 знаков)", value: budgetName(), inputmode: "text", maxlength: 60, hint: "Видно в переключателе бюджетов, в «Доступе», в приглашениях и в боте — у всех, у кого есть доступ." });
      if (name === null) return;
      const v = name.split(/\s+/).filter(Boolean).join(" ");
      if (!v) { toast("Название не может быть пустым", { kind: "err" }); return; }
      if (v !== budgetName()) {
        try { applyMe(await apiDirect("PATCH", `access/budgets/${S.budget.id}`, { name: v })); toast("Сохранил"); } catch (e) { toast(errText(e), { kind: "err" }); }
      }
    }
    if (a === "me-link") linkSheet();
    if (a === "reminders") remindersSheet();
    if (a === "backup-pw") backupPwSheet();
    if (a === "pay") paySheet(pay, p => { pay = p; draw(); });
    if (a === "excel") excelSheet();
    if (a === "backup") { const r = await apiSend("POST", "backups", null, { label: "резервная копия" }); toast("Делаю копию…"); r.done.then(x => { if (x.data?.name) { backups = [x.data, ...(backups || []).filter(b2 => b2.name !== x.data.name)]; draw(); toast("Копия готова"); } }).catch(e => toast(e.message, { kind: "err" })); }
    if (a === "dl") { if (isMock()) toast("На моках файлов копий нет", { kind: "err" }); else location.href = fileUrl(`backups/${b.dataset.name}`); }
    if (a === "update") { applyUpdate(); return; }
    if (a === "queue") document.dispatchEvent(new CustomEvent("budget:queue"));
    if (a === "refresh") { invalidate(); await loadMeta({ fresh: true }); toast("Обновил"); draw(); }
    if (a === "mock-reset") {
      if (!(await confirmSheet({ roOk: true, title: "Сбросить моки?", text: "Удалятся записи, сделанные на моках, очередь и кэш. Реальные данные не трогаются.", ok: "Сбросить", danger: true }))) return;
      await resetMockState(); clearOverlay(); toast("Сбросил"); draw();
    }
  });

  function accSheet(a) {
    const credit = a.kind === "credit_card";
    const cst = { own: credit && a.balance > 0 };  // S3: кредитка «в плюсе» — свои деньги сверх лимита
    const s = openSheet({ roOk: true,
      title: a.name,
      body: html`${credit ? html`<div class="chips" data-own>${chip("долг по карте", { on: !cst.own, act: "own", val: "" })}${chip("свои сверху лимита", { on: cst.own, act: "own", val: "1" })}</div>` : ""}
        <label class="field"><span class="field-label" data-ballbl>${credit ? (cst.own ? "Сколько своих денег на карте, сом" : "Сколько использовано сейчас, сом") : `Сколько на счёте сейчас, ${a.currency === "USD" ? "$" : "сом"}`}</span>
          <input class="input input-lg" name="bal" inputmode="decimal" value="${toInput(credit ? (cst.own ? a.balance : a.credit_used) : a.balance)}"></label>
        <p class="field-hint">Снимок остатка: дальше остаток считается от него + новые операции. Полезно, если что-то не записал.</p>
        <button class="btn btn-primary btn-lg btn-block" data-ok>Сохранить остаток</button>
        ${set().default_account_id !== a.id ? html`<button class="btn btn-block" data-def>Сделать счётом по умолчанию</button>` : ""}
        ${toggle("inf", a.in_forecast, { label: credit ? "Свои деньги на карте — в «На руках» (долг вычитается всегда)" : "Учитывать в «На руках»" })}
        ${Array.isArray(a.text_aliases) ? html`<label class="field"><span class="field-label">Как называю в тексте</span>
          <input class="input" name="words" autocomplete="off" autocapitalize="off" placeholder="например: кредитка, кк" value="${a.text_aliases.join(", ")}"></label>
        <p class="field-hint">По этим словам быстрый ввод и бот понимают счёт: «такси 300 кк». По одному слову через запятую; слово — только у одного счёта.</p>
        <p class="field-err" data-werr hidden></p>
        <button class="btn btn-soft btn-block" data-words>Сохранить слова</button>` : ""}`,
    });
    s.body.querySelector("[data-words]")?.addEventListener("click", async () => {
      const words = s.body.querySelector("[name=words]").value.split(/[,;\n]+/).map(w => w.trim()).filter(Boolean);
      const err = s.body.querySelector("[data-werr]");
      err.hidden = true;
      if (words.join("|") === a.text_aliases.join("|")) { toast("Без изменений", { timeout: 1500 }); return; }
      if (isMock()) { a.text_aliases = words; toast("Записал (моки)"); return; }
      try {
        const r = await apiDirect("PATCH", `accounts/${a.id}`, { version: a.version, text_aliases: words });
        Object.assign(a, r || {}, { text_aliases: r?.text_aliases || words });
        await loadMeta({ fresh: true });
        toast("Слова сохранены"); tg.haptic?.("success");
      } catch (e) {
        err.textContent = e.details?.fields?.text_aliases || e.message; err.hidden = false;
      }
    });
    on(s.body, "click", "[data-act=own]", b => {
      cst.own = !!b.dataset.val;
      s.body.querySelectorAll("[data-act=own]").forEach(x => x.classList.toggle("on", x === b));
      s.body.querySelector("[data-ballbl]").textContent = cst.own ? "Сколько своих денег на карте, сом" : "Сколько использовано сейчас, сом";
    });
    s.body.querySelector("[data-ok]").onclick = async () => {
      const v = parseAmount(s.body.querySelector("[name=bal]").value);
      if (v === null) return;
      const balance = credit ? (cst.own ? Math.abs(v) : -Math.abs(v)) : v;
      await apiSend("POST", `accounts/${a.id}/snapshots`, { balance }, { label: `остаток ${a.name}` });
      a.balance = balance;
      if (credit) { a.credit_used = Math.max(-balance, 0); a.credit_available = a.credit_limit - a.credit_used + Math.max(balance, 0); }
      invalidate("forecast"); toast("Остаток записан"); s.close(); draw();
    };
    s.body.querySelector("[data-def]")?.addEventListener("click", async () => { await patchSettings({ default_account_id: a.id }); s.close(); draw(); });
    s.body.querySelector("[name=inf]")?.addEventListener("change", async e => {
      await apiSend("PATCH", `accounts/${a.id}`, { version: a.version, in_forecast: e.target.checked }, { label: "счёт в прогнозе" });
      a.in_forecast = e.target.checked; invalidate("forecast");
    });
  }
  // Пароль зашифрованной копии (§ п. 7): поле только на запись, значение не показывается и не хранится в браузере
  function backupPwSheet() {
    const s = openSheet({ roOk: true,
      title: "Пароль копии в бот",
      body: html`<p class="sheet-text">Раз в неделю бот присылает копию базы, зашифрованную этим паролем. Без пароля копию не открыть — запиши его надёжно: восстановить его нельзя.</p>
        ${bpw.set ? html`<div class="note info">${ico("lock", { size: 18 })}<span>Пароль задан${bpw.changed_at ? ` · изменён ${fmtDate(bpw.changed_at.slice(0, 10))}` : ""}. Новый заменит его.</span></div>` : ""}
        <label class="field"><span class="field-label">${bpw.set ? "Новый пароль" : "Пароль"} (от 8 знаков)</span><input class="input input-lg" type="password" name="pw" autocomplete="new-password" minlength="8" maxlength="200"></label>
        <label class="field"><span class="field-label">Ещё раз</span><input class="input input-lg" type="password" name="pw2" autocomplete="new-password" maxlength="200"></label>
        <button class="btn btn-primary btn-lg btn-block" data-ok>${bpw.set ? "Заменить" : "Задать"}</button>
        ${bpw.set ? html`<button class="btn btn-danger-soft btn-block" data-del>${ico("trash", { size: 18 })} Удалить пароль</button>` : ""}`,
    });
    s.body.querySelector("[data-ok]").onclick = async () => {
      const a = s.body.querySelector("[name=pw]"), b = s.body.querySelector("[name=pw2]");
      if (a.value.length < 8) { toast("Пароль — от 8 знаков", { kind: "err" }); return; }
      if (a.value !== b.value) { toast("Пароли не совпадают", { kind: "err" }); return; }
      try { bpw = await apiDirect("PUT", "settings/backup-password", { password: a.value }); a.value = b.value = ""; toast("Пароль сохранён"); s.close(); draw(); }
      catch (e) { toast(e?.details?.fields ? Object.values(e.details.fields)[0] : e.message || "Не получилось", { kind: "err" }); }
    };
    s.body.querySelector("[data-del]")?.addEventListener("click", async () => {
      if (!(await confirmSheet({ roOk: true, title: "Удалить пароль копии?", text: "Зашифрованная копия в бот перестанет приходить, пока не задашь новый.", ok: "Удалить", danger: true }))) return;
      try { await apiDirect("DELETE", "settings/backup-password"); bpw = { set: false, changed_at: null }; toast("Пароль удалён"); s.close(); draw(); }
      catch (e) { toast(e.message || "Не получилось", { kind: "err" }); }
    });
  }
  // «Напоминания в боте»: настройки человека (§4.24) + что бот напомнит сегодня
  async function remindersSheet() {
    const st = { ...rem };
    const KINDS = [["promises", "Обещания должников", "кто обещал вернуть сегодня или просрочил"], ["incomes", "Ожидаемые доходы", "начало и конец окна зарплаты/выплаты"],
      ["obligations", "Обязательные платежи", "подписки и платежи в день списания"], ["credit", "Кредитка", "погасить кредитку, лимит"],
      ["month_report", "Отчёт за месяц", "Excel в бот 1-го числа"], ["weekly_backup", "Копия раз в неделю", "зашифрованная копия базы в бот"], ["repeat_hint", "«Как вчера» утром", "кнопка повторить привычную трату"]];
    const s = openSheet({ roOk: true,
      title: "Напоминания в боте", full: true,
      body: html`${toggle("enabled", st.enabled, { label: "Напоминать", sub: "бот пишет раз в день в выбранное время" })}
        <label class="field"><span class="field-label">Во сколько</span><input class="input" type="time" name="time" value="${st.time || "09:00"}"></label>
        <div class="card">${KINDS.map(([k, l, sub]) => toggle(k, st[k], { label: l, sub }))}</div>
        <button class="btn btn-primary btn-lg btn-block" data-ok>Сохранить</button>
        <div class="sec-title"><span>Сегодня бот напомнит</span></div><div data-today><p class="muted">Загружаю…</p></div>`,
    });
    apiGet("reminders/today", {}, { fresh: true }).then(r => {
      const items = r?.items || [];
      render(s.body.querySelector("[data-today]"), items.length ? html`<div class="card list">${items.map(i => row({ lead: html`<span class="more-ico">${ico({ promise: "handCoins", income_start: "coins", income_end: "coins", obligation: "calendar", credit: "card" }[i.kind] || "bell", { size: 18 })}</span>`, title: i.title, sub: `${i.date === r.today ? "сегодня" : i.date === r.tomorrow ? "завтра" : fmtDate(i.date)}${i.text ? ` · ${i.text}` : ""}`, side: i.amount != null ? html`<b>${money(i.amount_kgs ?? i.amount, { round: true })}</b>` : "" }))}</div>`
        : html`<p class="field-hint">Сегодня напоминать нечего.</p>`);
    }).catch(() => render(s.body.querySelector("[data-today]"), html`<p class="field-hint">Не загрузилось.</p>`));
    s.body.addEventListener("change", e => { if (e.target.type === "checkbox" && e.target.name in st) st[e.target.name] = e.target.checked; });
    s.body.querySelector("[data-ok]").onclick = async () => {
      st.time = s.body.querySelector("[name=time]").value || "09:00";
      const diff = Object.fromEntries(Object.entries(st).filter(([k, v]) => rem[k] !== v));
      if (!Object.keys(diff).length) { s.close(); toast("Без изменений", { timeout: 1500 }); return; }
      try { rem = await apiDirect("PATCH", "me/reminders", diff); toast("Сохранил"); s.close(); draw(); }
      catch (e) { toast(e?.details?.fields ? Object.values(e.details.fields)[0] : e.message || "Не получилось", { kind: "err" }); }
    };
  }
  // «Вход с другого устройства» (FA, T3-8): ссылка добавляет только недостающий вход. Заменить вход может только
  // администратор (FA2): ядро всегда отдаёт link_options.replace = [], ветка «Заменить…» ниже не показывается
  const LOGIN = { tg: "Телеграм", email: "почту", any: "вход" };
  function linkSub() {
    const o = S.me?.user?.link_options;
    if (!o) return "одноразовая ссылка: Телеграм или браузер на компьютере";
    if (o.add) return `одноразовая ссылка — добавить ${LOGIN[o.add] || "вход"}`;
    return o.replace?.length ? "почта и Телеграм привязаны · заменить вход" : "почта и Телеграм уже привязаны";  // replace=[] всегда (FA2)
  }
  async function linkSheet() {
    if (isMock()) { toast("На моках ссылки нет — нужно ядро", { kind: "err" }); return; }
    const o = S.me?.user?.link_options;
    if (o && !o.add && !o.replace?.length) { toast(isAdmin() ? "Почта и Телеграм уже привязаны — добавлять нечего" : "Почта и Телеграм уже привязаны. Заменить вход может только администратор — напиши ему", { timeout: 4500 }); return; }
    if (o && (!o.add || o.replace?.length)) {
      // есть замена — сначала спросить, что сделать
      const how = await new Promise(res => {
        let done = false;
        const s = openSheet({ roOk: true, title: "Вход с другого устройства",
          body: html`<div class="btn-col">
            ${o.add ? html`<button class="btn btn-primary btn-lg btn-block" data-h="add">Добавить ${LOGIN[o.add] || "вход"}</button>` : ""}
            ${(o.replace || []).map(k => html`<button class="btn btn-ghost btn-lg btn-block" data-h="${k}">Заменить ${LOGIN[k] || k}…</button>`)}</div>`,
          onClose: () => { if (!done) res(null); } });
        s.body.querySelectorAll("[data-h]").forEach(b => { b.onclick = () => { done = true; res(b.dataset.h); s.close(); }; });
      });
      if (!how) return;
      if (how !== "add") {
        const ok = await confirmSheet({ roOk: true, title: `Заменить ${LOGIN[how] || "вход"}?`, danger: true, ok: "Заменить",
          text: `Ссылка действует час. Когда по ней войдут, прежний вход (${how === "tg" ? "Телеграм" : "почта"}) перестанет работать.` });
        if (!ok) return;
        return showLinks({ replace: how });
      }
    }
    return showLinks(null);
  }
  async function showLinks(body) {
    let r;
    try { r = await apiDirect("POST", "me/link", body || undefined); }
    catch (e) { toast(loginErrText(e), { kind: "err", timeout: 4500 }); if (e.status === 403) refreshMe(); return; } // FA2: replace_via_admin — заменить вход может только админ
    const web = r?.links?.web || "", tgl = r?.links?.telegram || "";
    const box = (label, url, k) => html`<div class="field"><span class="field-label">${label}</span><div class="tg-url"><code>${url}</code><button class="icon-btn" data-copy="${k}" aria-label="Копировать">${ico("copy", { size: 18 })}</button></div></div>`;
    const s = openSheet({ roOk: true,
      title: "Вход с другого устройства",
      body: html`<div class="note warn">${ico("alert", { size: 18 })}<span>Никому не пересылай: кто откроет эту ссылку — сможет входить в твой аккаунт.</span></div>
        <p class="sheet-text">Одноразовые ссылки, показываются один раз. Открой нужную сам, там, откуда хочешь входить.</p>
        ${tgl ? box("Через Телеграм — привяжет твой Телеграм (бот и Mini App)", tgl, "tg") : ""}
        ${web ? box("В браузере на компьютере — привяжет почту, которой входишь", web, "web") : ""}
        ${r?.expires_at ? html`<p class="field-hint">Действует до ${fmtDate(r.expires_at.slice(0, 10))} ${r.expires_at.slice(11, 16)}.</p>` : ""}
        <button class="btn btn-primary btn-lg btn-block" data-close>Готово</button>`,
    });
    s.body.querySelectorAll("[data-copy]").forEach(b => { b.onclick = async () => { try { await navigator.clipboard.writeText(b.dataset.copy === "tg" ? tgl : web); toast("Ссылка скопирована", { timeout: 1500 }); } catch { toast("Выдели и скопируй вручную", { kind: "err" }); } }; });
  }
  function excelSheet() {
    const to = thisMonth(), from = addMonths(to, -5);
    const s = openSheet({ roOk: true,
      title: "Выгрузка в Excel",
      body: html`<div class="form-2"><label class="field"><span class="field-label">С месяца</span><input class="input" type="month" name="from" value="${from}"></label>
        <label class="field"><span class="field-label">По месяц</span><input class="input" type="month" name="to" value="${to}"></label></div>
        <div class="note info">${ico("info", { size: 18 })}<span>Книга того же вида, что сейчас: Сводка · На руках · Итоги по категориям · Операции · Доходы · Долги и возвраты · Справочник. Делается в волне 3 — кнопка уже здесь.</span></div>
        <button class="btn btn-primary btn-lg btn-block" data-ok>${ico("download", { size: 18 })} Скачать .xlsx</button>`,
    });
    s.body.querySelector("[data-ok]").onclick = async () => {
      const f = s.body.querySelector("[name=from]").value, t = s.body.querySelector("[name=to]").value;
      if (isMock()) { toast("Выгрузка появится в волне 3 (на моках файла нет)", { timeout: 3500 }); return; }
      try {
        const r = await fetch(fileUrl(`export/xlsx?from=${f}&to=${t}`), { headers: authHeaders() });
        if (r.status === 501) { toast("Выгрузка будет в волне 3", { timeout: 3000 }); return; }
        if (!r.ok) throw new Error(`Ошибка ${r.status}`);
        const blob = await r.blob();
        const a = document.createElement("a"); a.href = URL.createObjectURL(blob); a.download = `budget-${todayStr()}.xlsx`; a.click();
        toast("Скачал"); s.close();
      } catch (e) { toast(e.message || "Не удалось", { kind: "err" }); }
    };
  }
  draw();
  // версия сборки и service worker: видно, если телефон открыл старую версию
  swInfo?.().then(i => {
    const sw = !i.active ? "без service worker" : i.active === BUILD ? "service worker той же версии" : `service worker: ${i.active}`;
    swLine = html`${sw}${i.waiting ? html` · <button class="link-btn" data-act="update">есть новая — обновить</button>` : ""}`;
    draw();
  }).catch(() => {});
  return onMeChange(draw);                      // имя или название бюджета поменяли (здесь, в «Доступе», на другом устройстве)
}
