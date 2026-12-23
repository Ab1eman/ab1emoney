// «Поделиться страницей» (отзыв владельца №24): владелец даёт должнику ссылку на одну страницу — его долг, история,
// обещание и надёжность, только просмотр. Срок 7/30/90 дней (по умолчанию 30), копировать / «Поделиться», список
// активных ссылок с «Отозвать». Публичная страница — web/share/ (отдельный лёгкий html/js, не это приложение).
import { html, render, ico, openSheet, toast, confirmSheet, on } from "../ui.js";
import { fmtDate, fmtTime, shortName } from "../format.js";
import { apiGet, apiSend, dequeue, invalidate } from "../api.js";
import { tg } from "../tg.js";

const DAYS = [7, 30, 90];

// правки ссылок — не оптимистичные: ждём ответа ядра; отказ не оставляем висеть в очереди «отклонено»
async function send(method, path, body, label) {
  const r = await apiSend(method, path, body, { label });
  try { return await r.done; } catch (e) { dequeue(r.key).catch(() => {}); throw e; }
}
// ответ очереди — {status, data: тело}; тело у ядра — объект, но бывает и {data: объект}
const unwrap = r => { let x = r?.data ?? r; if (x && typeof x === "object" && x.data && typeof x.data === "object" && x.id == null && !x.items) x = x.data; return x; };

/** Полный адрес страницы: ядро может отдать url целиком, иначе — path относительно корня приложения (не Mini App). */
export function shareUrl(s) {
  if (s.url && /^https?:/.test(s.url)) return s.url;
  const base = document.baseURI.replace(/\/tg\/?$/, "/").replace(/[^/]*$/, "");
  return new URL(s.url || s.path || `s/${s.token}`, base).href;
}
const when = ts => (ts ? `${fmtDate(ts.slice(0, 10))} ${fmtTime(ts)}` : "");

/** o — для ссылки на раздел общих трат (§4.27): base (адрес ссылок), title, intro, noteLabel, subject, text. Без него — должнику. */
export async function shareSheet(p, o = {}) {
  const base = o.base || `people/${p.id}`;
  const st = { days: 30, note: "", items: null, err: null, fresh: null, busy: false };
  const name = shortName(p.display_name);
  const s = openSheet({ title: o.title || "Страница для должника", body: html`<div data-sh></div>` });
  const host = s.body.querySelector("[data-sh]");

  async function load() {
    try { st.items = unwrap(await apiGet(`${base}/shares`, {}, { fresh: true })).items || []; st.err = null; }
    catch (e) { st.err = e; }
    draw();
  }
  function draw() {
    render(host, html`
      <p class="muted" style="margin:0 0 10px">${o.intro || `${name} увидит только свой долг, историю займов и возвратов, обещание и надёжность — без других людей и без ваших счетов. Кнопка оплаты появится, если включить её в «Настройки → Возврат долга по ссылке».`}</p>
      <div class="field"><span>Срок ссылки</span>
        <div class="seg">${DAYS.map(d => html`<button type="button" class="seg-btn ${st.days === d ? "on" : ""}" data-sh-days="${d}">${d} дней</button>`)}</div></div>
      <label class="field" style="margin-top:10px"><span>${o.noteLabel || "Пометка для себя (должник её не увидит)"}</span>
        <input class="input" data-sh-note maxlength="80" placeholder="например: отправил в WhatsApp" value="${st.note}"></label>
      <button class="btn btn-primary btn-block" data-sh-new ${st.busy ? "disabled" : ""} style="margin-top:10px">${ico("share", { size: 18 })} Создать ссылку</button>
      ${st.fresh ? html`<div class="share-fresh">
        <input class="input" readonly value="${shareUrl(st.fresh)}" data-sh-url>
        <div class="btn-row"><button class="btn btn-sm" data-sh-copy="${st.fresh.id}">${ico("copy", { size: 16 })} Копировать</button>
          <button class="btn btn-sm btn-soft" data-sh-send="${st.fresh.id}">${ico("send", { size: 16 })} Отправить</button></div>
        <div class="row-sub">Действует до ${fmtDate((st.fresh.expires_at || "").slice(0, 10))}. Скопируйте сейчас: из соображений безопасности ссылка показывается только один раз — потом можно создать новую.</div></div>` : ""}
      <div class="stats-sub-k" style="margin-top:16px">Активные ссылки</div>
      ${st.err ? html`<p class="muted">Список не загрузился: ${st.err.message}</p>`
        : !st.items ? html`<p class="muted">Загружаю…</p>`
        : !st.items.length ? html`<p class="muted">Активных ссылок нет.</p>`
        : html`<div class="card list flush share-list">${st.items.map(x => html`<div class="row">
            <div class="row-main"><div class="row-title" style="font-size:14.5px">До ${fmtDate((x.expires_at || "").slice(0, 10))}</div>
              <div class="row-sub">${x.note ? `${x.note} · ` : ""}создана ${when(x.created_at)} · ${x.last_viewed_at ? `смотрели ${when(x.last_viewed_at)}${x.views ? ` (${x.views})` : ""}` : "ещё не открывали"}</div></div>
            ${canCopy(x) ? html`<button class="icon-btn" data-sh-copy="${x.id}" aria-label="Копировать">${ico("copy", { size: 18 })}</button>` : ""}
            <button class="btn btn-sm btn-danger-soft" data-sh-del="${x.id}">Отозвать</button></div>`)}</div>`}`);
  }
  const canCopy = x => !!(x && (x.url || x.path || x.token));
  const byId = id => [st.fresh, ...(st.items || [])].find(x => x && String(x.id) === String(id));
  async function copy(x) {
    const url = shareUrl(x);
    try { await navigator.clipboard.writeText(url); toast("Ссылка скопирована"); }
    catch { const i = host.querySelector("[data-sh-url]"); i?.select(); document.execCommand?.("copy"); toast("Ссылка скопирована"); }
    tg.haptic?.("success");
  }
  async function share(x) {
    const url = shareUrl(x);
    const text = o.text || `${name}, здравствуйте. Выписка по вашей задолженности: сумма, история и сроки.`;
    const W = window.Telegram?.WebApp;
    if (tg.active && W?.openTelegramLink) return W.openTelegramLink(`https://t.me/share/url?url=${encodeURIComponent(url)}&text=${encodeURIComponent(text)}`);
    if (navigator.share) { try { await navigator.share({ title: o.subject || "Выписка по задолженности", text, url }); } catch {} return; }
    copy(x);
  }
  on(host, "input", "[data-sh-note]", i => { st.note = i.value; });
  on(host, "click", "[data-sh-days]", b => { st.days = Number(b.dataset.shDays); draw(); });
  on(host, "click", "[data-sh-copy]", b => { const x = byId(b.dataset.shCopy); if (x) copy(x); });
  on(host, "click", "[data-sh-send]", b => { const x = byId(b.dataset.shSend); if (x) share(x); });
  on(host, "click", "[data-sh-new]", async () => {
    st.busy = true; draw();
    try {
      st.note = host.querySelector("[data-sh-note]")?.value.trim() || "";
      st.fresh = unwrap(await send("POST", `${base}/shares`, { days: st.days, ...(st.note ? { note: st.note } : {}) }, o.title || "ссылка должнику"));
      tg.haptic?.("success");
      await load();
    } catch (e) { toast(e.message || "Не получилось создать ссылку", { kind: "error" }); }
    st.busy = false; draw();
  });
  on(host, "click", "[data-sh-del]", async b => {
    const x = byId(b.dataset.shDel);
    if (!x || !(await confirmSheet({ title: "Отозвать ссылку?", text: `По ней ${name} больше не откроет страницу. Можно будет создать новую.`, ok: "Отозвать", danger: true }))) return;
    try {
      await send("DELETE", `shares/${x.id}`, null, "отозвать ссылку");
      if (st.fresh && String(st.fresh.id) === String(x.id)) st.fresh = null;
      toast("Ссылка отозвана"); invalidate(`${base}/shares`);
      await load();
    } catch (e) { toast(e.message || "Не получилось отозвать", { kind: "error" }); }
  });
  draw();
  load();
}
