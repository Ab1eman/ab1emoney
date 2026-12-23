// Публичная выписка по задолженности (отзыв владельца №24). Отдельная страница: без основного приложения,
// без service worker и навигации. Кнопки есть только у возврата через банк (§4.28), если владелец его включил. Всё публичное — под …/s/ (на сервере Access открывает только /budget/s):
// страница …/s/<токен>, данные …/s/<токен>/data, этот файл …/s/share/share.js, графики …/s/js/{charts,chartfx,format}.js.
// CSP default-src 'self': только свои файлы, без инлайн-скриптов; все пути относительные.
// Текстов обещаний нет (там слова владельца о его доходах) — только суммы, даты и статус.

// графики берём из приложения: из …/s/share/share.js путь ../js/ ведёт на …/s/js/ (там ядро отдаёт ровно эти три файла)
const JS = "../js/";
const [{ fmtNum, MONTHS_GEN }, { stepLine, gauge }, { installChartFx }] = await Promise.all([
  import(JS + "format.js"), import(JS + "charts.js"), import(JS + "chartfx.js"),
]);

const page = document.getElementById("page");
const ESC = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ESC[c]);
const som = v => `${fmtNum(v, { decimals: "auto" })}&nbsp;сом`;
const num = v => fmtNum(v, { decimals: "auto" }); // в таблицах «сом» — в заголовке колонки, чтобы влезало в 360 px
const d10 = s => (s || "").slice(0, 10);
const dateLong = s => { if (!s) return ""; const d = new Date(d10(s) + "T12:00:00"); return `${d.getDate()} ${MONTHS_GEN[d.getMonth()]} ${d.getFullYear()}`; };
const dateShort = s => { if (!s) return ""; const [y, m, dd] = d10(s).split("-"); return `${dd}.${m}.${y}`; };
const today = () => new Date(Date.now() + 6 * 3600e3).toISOString().slice(0, 10); // Бишкек, UTC+6
const KIND = { lent: "Выдан займ", repaid: "Возврат", forgiven: "Списано (прощено)" };
const REL = { reliable: "надёжный плательщик", usually: "обычно возвращает", slow: "возвращает с задержками", risky: "возвраты нерегулярны", no_data: "мало данных для оценки" };
const PST = { open: "ожидается", kept: "выполнено", partial: "частично", broken: "не выполнено", overdue: "срок прошёл", cancelled: "отменено" };
const plural = (n, a, b, c) => { const m10 = n % 10, m100 = n % 100; return m10 === 1 && m100 !== 11 ? a : m10 >= 2 && m10 <= 4 && (m100 < 12 || m100 > 14) ? b : c; };

/** Токен — из адреса страницы …/s/<токен>. */
function token() {
  const m = /\/s\/([^/?#]+)\/?$/.exec(location.pathname);
  return m ? decodeURIComponent(m[1]) : null;
}

/** …/s/<токен>/data и …/s/<токен>/paid — от корня приложения. */
const address = what => `${location.pathname.replace(/s\/[^/]+\/?$/, "")}s/${encodeURIComponent(token())}/${what}`;

function brand(asOf, sub = "Выписка по задолженности") {
  return `<header class="sh-brand">
    <div class="sh-logo" aria-hidden="true">A</div>
    <div><div class="sh-brand-name">Абли Мани</div><div class="sh-brand-sub">${sub}</div></div>
  </header>${asOf ? `<p class="sh-asof">Актуально на ${dateLong(asOf)}${asOf.length > 10 ? `, ${asOf.slice(11, 16)}` : ""}</p>` : ""}`;
}
function invalid() {
  document.title = "Ссылка недействительна · Абли Мани";
  page.innerHTML = `${brand()}
    <section class="sh-card sh-invalid">
      <div class="sh-invalid-ico" aria-hidden="true"><svg width="40" height="40" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M10 13a5 5 0 0 0 7.5.5l3-3a5 5 0 0 0-7-7l-1.7 1.7"/><path d="M14 11a5 5 0 0 0-7.5-.5l-3 3a5 5 0 0 0 7 7l1.7-1.7"/><path d="M3 3l18 18"/></svg></div>
      <h1>Ссылка недействительна</h1>
      <p>Срок действия ссылки истёк или её отозвали. Попросите отправителя прислать новую.</p>
    </section>`;
}
function failed(title, msg) {
  page.innerHTML = `${brand()}<section class="sh-card sh-invalid"><h1>${esc(title)}</h1><p>${esc(msg)}</p></section>`;
}

const win = p => {
  if (!p) return "";
  const a = p.date_from, b = p.date_to;
  return a ? (b && b !== a ? `${dateShort(a)} – ${dateShort(b)}` : dateShort(a)) : "срок не указан";
};
function promiseBlock(p, owed) {
  if (!p || owed <= 0) return "";
  const late = p.status === "overdue" || (p.date_to && d10(p.date_to) < today()) || (!p.date_to && p.date_from && d10(p.date_from) < today());
  return `<section class="sh-card sh-promise ${late ? "late" : ""}">
    <div class="sh-k">Согласованный срок возврата</div>
    <div class="sh-promise-main">${win(p)}${p.amount ? ` · ${som(p.amount)}` : ""}</div>
    ${late ? `<div class="sh-badge neg">срок прошёл</div>` : ""}
  </section>`;
}
function promisesList(list) {
  const past = (list || []).filter(p => p.status !== "open");
  if (!past.length) return "";
  const kept = past.filter(p => p.status === "kept").length;
  return `<section class="sh-card">
    <div class="sh-card-head"><span>Договорённости о сроках</span><span class="sh-muted">выполнено ${kept} из ${past.length}</span></div>
    <table class="sh-table"><thead><tr><th>Срок</th><th class="r">Сумма, сом</th><th class="r">Итог</th></tr></thead>
    <tbody>${past.map(p => `<tr><td>${win(p)}</td><td class="r">${p.amount ? num(p.amount) : "—"}</td>
      <td class="r ${p.status === "kept" ? "pos" : p.status === "partial" ? "warn" : p.status === "broken" || p.status === "overdue" ? "neg" : ""}">${PST[p.status] || esc(p.status)}</td></tr>`).join("")}</tbody></table>
  </section>`;
}
function relBlock(rel) {
  if (!rel || rel.score == null) return "";
  const why = [rel.avg_days != null ? `возвращает в среднем через ${rel.avg_days} ${plural(rel.avg_days, "день", "дня", "дней")}` : null,
    rel.on_time_share != null ? `в срок — ${Math.round(rel.on_time_share * (rel.on_time_share <= 1 ? 100 : 1))} %` : null].filter(Boolean).join("; ");
  const color = rel.score >= 70 ? "var(--pos)" : rel.score >= 40 ? "var(--warn)" : "var(--neg)";
  return `<section class="sh-card sh-rel">
    <div class="sh-gauge">${gauge(rel.score, { color, tip: [`Надёжность ${rel.score} из 100`] })}<div class="sh-score">${rel.score}</div></div>
    <div><div class="sh-k">Платёжная дисциплина</div><div class="sh-rel-t">${esc(REL[rel.label] || "")}</div>
      ${why ? `<div class="sh-muted">${why[0].toUpperCase() + why.slice(1)}.</div>` : ""}</div>
  </section>`;
}

// ------------------------------------------------------------------ возврат через банк (§4.28)
/** «1 500,50» → тыйыны; не число — null. */
function parseSum(s) {
  const t = s.replace(/[\s\u00a0]/g, "").replace(",", ".");
  return /^\d+(\.\d{1,2})?$/.test(t) ? Math.round(Number(t) * 100) : null;
}
function payBlock(d) {
  const p = d.pay;
  if (!p) return "";
  const phone = matchMedia("(pointer: coarse)").matches;
  const c = p.claim;
  // пока владелец не ответил, кнопки оплаты нет — чтобы не заплатили второй раз
  if (c?.status === "pending") return `<section class="sh-card sh-pay"><div class="sh-k">Возврат через банк</div>
    <p class="sh-note">Перевод ${som(c.amount)} от ${dateShort(c.date)} отмечен. Долг изменится, когда отправитель ссылки подтвердит, что деньги пришли.</p></section>`;
  return `<section class="sh-card sh-pay" id="pay">
    <div class="sh-k">Возврат через банк</div>
    ${c?.status === "rejected" ? `<p class="sh-note neg">Отправитель не нашёл перевод на ${som(c.amount)} от ${dateShort(c.date)}. Проверьте его в своём банке и отметьте ещё раз.</p>` : ""}
    <a class="sh-btn main" href="${esc(p.link)}" target="_blank" rel="noopener noreferrer">Оплатить ${som(d.owed_now)}</a>
    <p class="sh-muted">Откроется список банков, выберите свой. Сумма подставится сама, её можно изменить в банке, если он это разрешает.</p>
    <details class="sh-qr"${phone ? "" : " open"}><summary>QR-код для оплаты с другого экрана</summary><div data-qr></div></details>
    <button type="button" class="sh-btn" data-paid>Я перевёл</button>
    <div class="sh-paid" hidden><label for="sum">Сколько вы перевели, сом</label>
      <input id="sum" inputmode="decimal" autocomplete="off" value="${esc(String(d.owed_now / 100).replace(".", ","))}">
      <button type="button" class="sh-btn main" data-send>Сообщить о переводе</button></div>
    <p class="sh-note neg" data-err role="alert" hidden></p>
  </section>`;
}
function bindPay(d) {
  const box = document.getElementById("pay");
  if (!box) return;
  const qrBox = box.querySelector(".sh-qr"), err = box.querySelector("[data-err]");
  const fail = msg => { err.textContent = msg; err.hidden = !msg; };
  const showQr = async () => {
    const host = box.querySelector("[data-qr]");
    if (!qrBox.open || host.firstChild) return;
    try {
      const q = (await import("./qr.js")).default(0, "M");
      q.addData(d.pay.link, "Byte"); q.make();
      const n = q.getModuleCount();
      let path = "";
      for (let r = 0; r < n; r++) for (let c = 0; c < n; c++) if (q.isDark(r, c)) path += `M${c + 4} ${r + 4}h1v1h-1z`;
      host.innerHTML = `<svg viewBox="0 0 ${n + 8} ${n + 8}" shape-rendering="crispEdges" role="img" aria-label="QR-код для оплаты"><path fill="#fff" d="M0 0h${n + 8}v${n + 8}H0z"/><path fill="#000" d="${path}"/></svg>`;
    } catch { fail("QR-код не загрузился. Обновите страницу."); }
  };
  qrBox.addEventListener("toggle", showQr);
  showQr();
  box.querySelector("[data-paid]")?.addEventListener("click", e => {
    e.target.hidden = true;
    box.querySelector(".sh-paid").hidden = false;
    box.querySelector("#sum").focus();
  });
  box.querySelector("[data-send]")?.addEventListener("click", async e => {
    const amount = parseSum(box.querySelector("#sum").value);
    if (!amount || amount > d.owed_now) return fail(`Укажите сумму не больше ${fmtNum(d.owed_now, { decimals: "auto" })} сом.`);
    fail("");
    e.target.disabled = true;
    try {
      const r = await fetch(address("paid"), { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ amount }), cache: "no-store", credentials: "omit", referrerPolicy: "no-referrer" });
      const j = await r.json().catch(() => null);
      if (r.status === 404) return invalid();
      if (!r.ok) return fail(j?.error?.message || "Не получилось. Попробуйте позже.");
      render(j?.data ?? j);
      document.querySelector(".sh-pay")?.scrollIntoView({ block: "center" });
    } catch { fail("Нет связи с сервером. Попробуйте ещё раз."); }
    finally { e.target.disabled = false; }
  });
}

function render(d) {
  const owed = d.owed_now ?? 0;
  const events = (d.events || []).slice().sort((a, b) => (d10(a.date) < d10(b.date) ? -1 : d10(a.date) > d10(b.date) ? 1 : 0));
  const t = d.totals || {};
  const series = events.map(e => ({ date: d10(e.date), value: e.balance_after ?? 0, note: KIND[e.kind] || "", down: e.kind === "forgiven" ? "Списано" : null }));
  document.title = `${d.name} · выписка по задолженности`;
  const big = owed > 0 ? som(owed) : owed < 0 ? som(-owed) : "погашена";
  page.innerHTML = `${brand(d.as_of)}
    <section class="sh-card sh-hero">
      <div class="sh-name">${esc(d.name)}</div>
      <div class="sh-k">${owed > 0 ? "Сумма задолженности" : owed < 0 ? "Переплата (вернули больше)" : "Задолженность"}</div>
      <div class="sh-big ${owed > 0 ? "" : "pos"}">${big}</div>
      <div class="sh-totals">
        <div><span>Выдано всего</span><b>${som(t.lent ?? 0)}</b></div>
        <div><span>Возвращено</span><b class="pos">${som(t.repaid ?? 0)}</b></div>
        ${t.forgiven ? `<div><span>Списано</span><b>${som(t.forgiven)}</b></div>` : ""}
      </div>
    </section>
    ${payBlock(d)}
    ${promiseBlock(d.promise, owed)}
    ${relBlock(d.reliability)}
    ${series.length > 1 ? `<section class="sh-card">
      <div class="sh-card-head"><span>Остаток по времени</span><span class="sh-muted">наведите или коснитесь</span></div>
      ${stepLine(series, { height: 96, color: owed > 0 ? "var(--accent)" : "var(--pos)", what: "Остаток" })}
      <div class="sh-axis"><span>${dateShort(series[0].date)}</span><span>${dateShort(series[series.length - 1].date)}</span></div>
    </section>` : ""}
    <section class="sh-card sh-hist">
      <div class="sh-card-head"><span>История</span><span class="sh-muted">${events.length} ${plural(events.length, "запись", "записи", "записей")}</span></div>
      ${events.length ? `<table class="sh-table">
        <thead><tr><th>Дата</th><th>Операция</th><th class="r">Сумма, сом</th><th class="r">Остаток</th></tr></thead>
        <tbody>${events.slice().reverse().map(e => `<tr class="${esc(e.kind)}">
          <td class="nw">${dateShort(e.date).replace(/\.(\d{2})(\d{2})$/, ".$2")}</td><td>${KIND[e.kind] || esc(e.kind)}</td>
          <td class="r ${e.kind === "lent" ? "" : "pos"}">${e.kind === "lent" ? "+" : "−"}${num(e.amount)}</td>
          <td class="r">${num(e.balance_after ?? 0)}</td></tr>`).join("")}</tbody></table>${events.some(e => (e.balance_after ?? 0) < 0) ? `<p class="sh-muted" style="margin-top:10px">Минус в столбце «Остаток» значит, что на эту дату возвращено или списано больше, чем было выдано до неё. Итоговая сумма — вверху страницы.</p>` : ""}` : `<p class="sh-muted">Записей нет.</p>`}
    </section>
    ${promisesList(d.promises)}
    <footer class="sh-foot">
      <p>Страница отражает данные на момент открытия.${d.expires_at ? ` Ссылка действует до ${dateLong(d.expires_at)}.` : ""}</p>
      <p>Если сумма или даты расходятся с вашими, напишите отправителю ссылки.</p>
    </footer>`;
  bindPay(d);
}

// ------------------------------------------------------------------ общие траты с соседом (§4.27)
const SHARED_KIND = { groceries: "Продукты", household: "Хозтовары", rent: "Аренда", internet: "Интернет", utilities: "Коммуналка", other: "Другое", deposit: "Депозит" };
const monthName = ym => { const n = new Date(`${ym}-15T12:00:00`).toLocaleDateString("ru", { month: "long", year: "numeric" }).replace(" г.", ""); return n[0].toUpperCase() + n.slice(1); };
function renderShared(d) {
  document.title = `${d.title} · общие траты`;
  const owe = d.you_owe;
  const months = [...new Set([...d.expenses, ...d.settlements].map(x => x.date.slice(0, 7)))].sort().reverse();
  const exp = e => `<tr><td class="nw">${dateShort(e.date).slice(0, 5)}</td>
    <td>${esc(e.title || SHARED_KIND[e.kind])}<div class="sh-muted">${e.title && e.title !== SHARED_KIND[e.kind] ? `${SHARED_KIND[e.kind]} · ` : ""}${e.paid_by_you ? "платили вы" : "платил сосед"}</div>
      ${e.items.length ? `<details class="sh-items"><summary>Позиции · ${e.items.length}</summary>${e.items.map(i => `<div><span>${esc(i.name)}</span><b>${num(i.amount)}</b></div>`).join("")}</details>` : ""}</td>
    <td class="r">${num(e.total)}</td><td class="r">${num(e.your_share)}</td></tr>`;
  const move = m => `<tr class="sh-move"><td class="nw">${dateShort(m.date).slice(0, 5)}</td><td>Перевод ${m.from_you ? "от вас" : "вам"}</td><td class="r">${num(m.amount)}</td><td></td></tr>`;
  page.innerHTML = `${brand(d.as_of, "Общие траты")}
    <section class="sh-card sh-hero"><div class="sh-name">${esc(d.title)} · ${esc(d.name)}</div>
      <div class="sh-k">${owe > 0 ? "Вы должны соседу" : owe < 0 ? "Сосед должен вам" : "Вы в расчёте"}</div>
      <div class="sh-big ${owe > 0 ? "" : "pos"}">${som(Math.abs(owe))}</div></section>
    ${months.map(m => {
      const es = d.expenses.filter(e => e.date.startsWith(m)), ms = d.settlements.filter(x => x.date.startsWith(m));
      const spent = es.filter(e => e.kind !== "deposit");
      return `<section class="sh-card"><div class="sh-card-head"><span>${monthName(m)}</span><span class="sh-muted">всего ${num(spent.reduce((a, e) => a + e.total, 0))} · ваша доля ${num(spent.reduce((a, e) => a + e.your_share, 0))}</span></div>
        <table class="sh-table"><thead><tr><th>Дата</th><th>Что</th><th class="r">Всего</th><th class="r">Ваша доля</th></tr></thead><tbody>${es.map(exp).join("")}${ms.map(move).join("")}</tbody></table></section>`;
    }).join("") || `<section class="sh-card"><p class="sh-muted">Общих трат пока нет.</p></section>`}
    <footer class="sh-foot"><p>Страница только для просмотра и отражает данные на момент открытия. Суммы в сомах, депозит в итог месяца не входит. Ссылка действует до ${dateLong(d.expires_at)}.</p></footer>`;
}

const DEMO = {
  name: "Иван П.", owed_now: 1500000, as_of: new Date(Date.now() + 6 * 3600e3).toISOString().slice(0, 16), expires_at: new Date(Date.now() + 30 * 864e5).toISOString(),
  promise: { amount: 1500000, date_from: "2026-12-04", date_to: "2026-12-06", status: "open" },
  promises: [
    { amount: 1500000, date_from: "2026-12-04", date_to: "2026-12-06", status: "open" },
    { amount: 500000, date_from: "2026-10-10", date_to: "2026-10-12", status: "kept" },
    { amount: 2000000, date_from: "2026-09-01", date_to: "2026-09-05", status: "broken" },
    { amount: 1000000, date_from: "2026-07-10", date_to: null, status: "kept" },
  ],
  reliability: { score: 72, label: "usually", on_time_share: 0.67, avg_days: 20 },
  totals: { lent: 4500000, repaid: 2000000, forgiven: 1000000 },
  events: [
    { date: "2026-06-05", kind: "lent", amount: 1000000, balance_after: 1000000 }, { date: "2026-07-10", kind: "repaid", amount: 1000000, balance_after: 0 },
    { date: "2026-08-14", kind: "lent", amount: 2000000, balance_after: 2000000 }, { date: "2026-09-30", kind: "forgiven", amount: 1000000, balance_after: 1000000 },
    { date: "2026-10-12", kind: "repaid", amount: 1000000, balance_after: 0 }, { date: "2026-11-03", kind: "lent", amount: 1000000, balance_after: 1000000 },
    { date: "2026-11-28", kind: "lent", amount: 500000, balance_after: 1500000 },
  ],
};

async function main() {
  installChartFx();
  const q = new URLSearchParams(location.search);
  if (q.get("demo") === "1") return render(DEMO);
  if (q.get("demo") === "404") return invalid();
  const t = token();
  if (!t) return invalid();
  try {
    const r = await fetch(address("data"), { cache: "no-store", credentials: "omit", referrerPolicy: "no-referrer" });
    if (r.status === 404 || r.status === 410 || r.status === 403) return invalid();
    if (r.status === 429) return failed("Слишком много запросов", "Подождите минуту и обновите страницу.");
    if (!r.ok) return failed("Не удалось загрузить", `Сервер ответил ошибкой ${r.status}. Обновите страницу позже.`);
    const j = await r.json();
    const d = j?.data ?? j;
    (d.view === "shared" ? renderShared : render)(d);
  } catch { failed("Не удалось загрузить", "Нет связи с сервером. Проверьте подключение и обновите страницу."); }
}
main();
