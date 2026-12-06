// Графики — свой SVG без библиотек (contract.md §2). Все интерактивные (отзыв владельца №22):
// у каждого элемента данных — data-tip (подсказка: строки «заголовок» и «название\tзначение\tкласс»),
// data-href (куда ведёт тап/клик) или data-month (экран сам меняет месяц), tabindex для клавиатуры.
// Поведение (наведение, касание, подсветка, направляющая, центр пончика, стрелки) — в chartfx.js;
// анимация появления и переходы — в CSS (.chart.fx), с уважением prefers-reduced-motion.
import { fmtNum, fmtMonth, MONTHS_SHORT, MONTHS_GEN, WD_LONG } from "./format.js";

const r1 = n => Math.round(n * 10) / 10;
const kfmt = minor => {
  const v = Math.abs(minor) / 100;
  if (v >= 1e6) return (minor < 0 ? "−" : "") + r1(v / 1e6).toString().replace(".", ",") + " млн";
  if (v >= 1e3) return (minor < 0 ? "−" : "") + Math.round(v / 1e3) + "к";
  return (minor < 0 ? "−" : "") + Math.round(v);
};
export { kfmt, fmtMonth };

const ESC = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" };
const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ESC[c]);
export const som = v => `${fmtNum(Math.round(v / 100) * 100, { decimals: 0 })} сом`;
const signed = v => `${v > 0 ? "+" : v < 0 ? "−" : ""}${fmtNum(Math.abs(Math.round(v / 100) * 100), { decimals: 0 })} сом`;
/** Строка сравнения: «+1 200 сом · +12 %». goodDown — для расходов рост красный. */
export function deltaLine(label, now, base, { goodDown = true } = {}) {
  if (base == null || !Number.isFinite(base)) return null;
  const d = now - base;
  const p = base ? Math.round((100 * d) / Math.abs(base)) : null;
  const cls = !d ? "" : (d > 0) === goodDown ? "neg" : "pos";
  return [label, `${signed(d)}${p !== null && Number.isFinite(p) ? ` · ${p > 0 ? "+" : p < 0 ? "−" : ""}${Math.abs(p)} %` : ""}`, cls];
}
export const dayTitle = day => {
  const d = new Date(day + "T12:00:00");
  return `${d.getDate()} ${MONTHS_GEN[d.getMonth()]}, ${WD_LONG[d.getDay()]}`;
};
/** Атрибуты интерактивного элемента. lines: ["Заголовок", ["Название", "значение", "pos|neg"], …] */
export function fxAttrs(lines, { href = "", i = 0, extra = "" } = {}) {
  const ls = lines.filter(Boolean);
  const enc = ls.map(l => (Array.isArray(l) ? l.filter(x => x != null).join("\t") : l)).join("\n");
  const label = ls.map(l => (Array.isArray(l) ? `${l[0]} ${l[1]}` : l)).join(". ");
  return `data-tip="${esc(enc)}"${href ? ` data-href="${esc(href)}"` : ""} tabindex="${i === 0 ? 0 : -1}" role="${href ? "link" : "img"}" aria-label="${esc(label)}" ${extra}`;
}

/** Кольцо. items: [{key, value, color, name, share, prev, avg, href, center:{k,v,s}}] (value > 0). */
export function donut(items, { size = 196, stroke = 26, gap = 2.2 } = {}) {
  const total = items.reduce((s, x) => s + Math.max(0, x.value), 0) || 1;
  const R = (size - stroke) / 2, C = 2 * Math.PI * R, cx = size / 2;
  let off = 0;
  // T6-8: тонкий сегмент (≈0,3 %) — видимая дуга не меньше 3°, остальные чуть ужимаются; у дуг меньше 12° — невидимая
  // широкая зона захвата, и они рисуются поверх соседей (иначе наведение и палец попадают в соседний сегмент)
  const pos = items.filter(x => x.value > 0);
  const MIN = (C * 3) / 360, HIT = (C * 12) / 360;
  const raw0 = pos.map(x => (x.value / total) * C);
  const lack = raw0.reduce((s, l) => s + (l < MIN ? MIN - l : 0), 0), big = raw0.reduce((s, l) => s + (l >= MIN ? l : 0), 0);
  const k = pos.length > 1 && big > lack ? (big - lack) / big : 1;
  const lens = raw0.map(l => (l < MIN && k < 1 ? MIN : l * k));
  const thin = [];
  // зона захвата тонкого сегмента растёт только в сторону широкого соседа: у двух тонких рядом зоны не перекрываются
  const isThin = j => j >= 0 && j < lens.length && lens[j] < HIT;
  const ext = (j, dir) => (isThin(j + dir) ? 0 : (HIT - lens[j]) / 2);
  const hitLen = j => lens[j] + ext(j, -1) + ext(j, 1);
  const segs = pos.map((x, i) => {
    const len = lens[i];
    const dash = Math.max(0.5, len - (items.length > 1 ? gap : 0));
    const mid = ((off + len / 2) / C) * 2 * Math.PI - Math.PI / 2;
    const share = x.share ?? Math.round((1000 * x.value) / total) / 10;
    const shareTxt = `${String(share).replace(".", ",")} %`;
    const tip = [x.name || x.title || x.key, ["Потрачено", som(x.value)], ["Доля", shareTxt],
      x.prev != null ? deltaLine("К прошлому месяцу", x.value, x.prev) : null, x.avg ? deltaLine("К обычному", x.value, x.avg) : null,
      x.href ? "тап — разбивка группы" : null];
    const c = x.center || { k: x.name || x.key, v: fmtNum(x.value, { decimals: 0 }), s: shareTxt };
    const s = `<g class="fx-seg-g" style="--dx:${r1(Math.cos(mid) * 7)}px;--dy:${r1(Math.sin(mid) * 7)}px" ${fxAttrs(tip, { href: x.href, i, extra: `data-c1="${esc(c.k)}" data-c2="${esc(c.v)}" data-c3="${esc(c.s || "")}" data-key="${esc(x.key)}"` })}>
      <circle class="donut-seg fx-seg" style="--i:${i}" data-key="${esc(x.key)}" cx="${cx}" cy="${cx}" r="${R}" fill="none" stroke="${x.color}" stroke-width="${stroke}"
      stroke-dasharray="${r1(dash)} ${r1(C - dash)}" stroke-dashoffset="${r1(-off)}" transform="rotate(-90 ${cx} ${cx})" stroke-linecap="butt"/>${len < HIT
        ? `<circle class="fx-hit" cx="${cx}" cy="${cx}" r="${R}" fill="none" stroke="transparent" stroke-width="${stroke + 14}" pointer-events="stroke"
      stroke-dasharray="${r1(hitLen(i))} ${r1(C - hitLen(i))}" stroke-dashoffset="${r1(-(off - ext(i, -1)))}" transform="rotate(-90 ${cx} ${cx})"/>` : ""}</g>`;
    off += len;
    if (len < HIT) { thin.push(s); return ""; }
    return s;
  }).join("") + thin.join("");
  return `<svg class="chart fx donut" viewBox="-8 -8 ${size + 16} ${size + 16}" width="${size}" height="${size}" role="group" aria-label="Кольцо по группам">
    <circle cx="${cx}" cy="${cx}" r="${R}" fill="none" stroke="var(--surface-2)" stroke-width="${stroke}"/>${segs}</svg>`;
}

/** Столбики по месяцам: доход (зелёный) и расходы (синий); тап — открыть месяц (data-month ловит экран). */
export function barsIncomeExpense(rows, { width = 340, height = 170, current = null } = {}) {
  const pad = { l: 8, r: 8, t: 14, b: 22 };
  const max = Math.max(1, ...rows.flatMap(r => [r.income, r.expense]));
  const n = rows.length, cw = (width - pad.l - pad.r) / n, bw = Math.min(14, cw / 3.2);
  const h = height - pad.t - pad.b;
  const y = v => pad.t + h - (Math.max(0, v) / max) * h;
  let out = "";
  for (let i = 0; i <= 3; i++) {
    const yy = pad.t + (h * i) / 3;
    out += `<line class="grid" x1="${pad.l}" x2="${width - pad.r}" y1="${r1(yy)}" y2="${r1(yy)}" stroke-dasharray="${i === 3 ? "" : "2 4"}"/>`;
  }
  rows.forEach((r, i) => {
    const cx = pad.l + cw * i + cw / 2;
    const on = r.month === current;
    const prev = rows[i - 1];
    const tip = [fmtMonth(r.month), ["Доход", som(r.income), "pos"], ["Расходы", som(r.expense)],
      ["Разница", signed(r.income - r.expense), r.income - r.expense >= 0 ? "pos" : "neg"],
      prev ? deltaLine(`Расходы к ${MONTHS_SHORT[Number(prev.month.slice(5)) - 1]}`, r.expense, prev.expense) : null,
      on ? null : "тап — открыть месяц"];
    out += `<g class="fx-col ${on ? "cur" : ""}" data-month="${r.month}" style="cursor:pointer" ${fxAttrs(tip, { i })}>
      <rect class="fx-hitbox" x="${r1(cx - cw / 2)}" y="0" width="${r1(cw)}" height="${height}" fill="transparent"/>
      <rect class="fx-bar" style="--i:${i}" x="${r1(cx - bw - 1.5)}" y="${r1(y(r.income))}" width="${r1(bw)}" height="${r1(Math.max(1, pad.t + h - y(r.income)))}" rx="${r1(bw / 2.6)}" fill="var(--pos)" opacity="${current && !on ? 0.45 : 1}"/>
      <rect class="fx-bar" style="--i:${i}" x="${r1(cx + 1.5)}" y="${r1(y(r.expense))}" width="${r1(bw)}" height="${r1(Math.max(1, pad.t + h - y(r.expense)))}" rx="${r1(bw / 2.6)}" fill="var(--accent)" opacity="${current && !on ? 0.45 : 1}"/>
      <text x="${r1(cx)}" y="${height - 5}" text-anchor="middle" ${on ? 'style="fill:var(--text);font-weight:700"' : ""}>${MONTHS_SHORT[Number(r.month.slice(5)) - 1]}</text></g>`;
  });
  out += `<text x="${width - pad.r}" y="10" text-anchor="end">${kfmt(max)}</text>`;
  return `<svg class="chart fx" viewBox="0 0 ${width} ${height}" preserveAspectRatio="none" height="${height}" role="group" aria-label="Доход и расходы по месяцам">${out}</svg>`;
}

/** Линия по дням: area + линия + среднее пунктиром; направляющая и точка при наведении; тап — лента за день.
 *  points: [{day, value, count?}], href(p) — куда вести. */
export function lineDaily(points, { width = 340, height = 140, avg = null, color = "var(--accent)", href = null, what = "Потрачено" } = {}) {
  const pad = { l: 6, r: 6, t: 12, b: 20 };
  const n = points.length;
  if (!n) return "";
  const max = Math.max(1, ...points.map(p => p.value), avg || 0);
  const w = width - pad.l - pad.r, h = height - pad.t - pad.b;
  const x = i => pad.l + (n === 1 ? w / 2 : (w * i) / (n - 1));
  const y = v => pad.t + h - (Math.max(0, v) / max) * h;
  let d = "";
  points.forEach((p, i) => { d += (i ? "L" : "M") + r1(x(i)) + " " + r1(y(p.value)); });
  const area = d + `L${r1(x(n - 1))} ${pad.t + h}L${r1(x(0))} ${pad.t + h}Z`;
  const peak = points.reduce((a, p, i) => (p.value > a.v ? { v: p.value, i } : a), { v: -1, i: 0 });
  let ticks = "";
  [0, Math.floor((n - 1) / 2), n - 1].forEach(i => { ticks += `<text x="${r1(x(i))}" y="${height - 4}" text-anchor="${i === 0 ? "start" : i === n - 1 ? "end" : "middle"}">${Number(points[i].day.slice(8))}</text>`; });
  const id = "g" + Math.random().toString(36).slice(2, 7);
  let hits = "";
  points.forEach((p, i) => {
    const x0 = i === 0 ? 0 : (x(i - 1) + x(i)) / 2, x1 = i === n - 1 ? width : (x(i) + x(i + 1)) / 2;
    const tip = [dayTitle(p.day), [what, som(p.value)], p.count != null ? ["Сколько раз", String(p.count)] : null,
      avg ? deltaLine("К среднему за день", p.value, avg) : null, href && p.value ? "тап — траты этого дня" : null];
    hits += `<rect class="fx-hitbox" x="${r1(x0)}" y="0" width="${r1(x1 - x0)}" height="${height}" fill="transparent"
      data-gx="${r1(x(i))}" data-gy="${r1(y(p.value))}" data-gc="${esc(color)}" ${fxAttrs(tip, { href: href && p.value ? href(p) : "", i })}/>`;
  });
  return `<svg class="chart fx" viewBox="0 0 ${width} ${height}" preserveAspectRatio="none" height="${height}" role="group" aria-label="Траты по дням">
    <defs><linearGradient id="${id}" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stop-color="${color}" stop-opacity=".28"/><stop offset="1" stop-color="${color}" stop-opacity="0"/></linearGradient></defs>
    <line class="grid" x1="${pad.l}" x2="${width - pad.r}" y1="${pad.t + h}" y2="${pad.t + h}"/>
    ${avg ? `<line class="fx-avg" x1="${pad.l}" x2="${width - pad.r}" y1="${r1(y(avg))}" y2="${r1(y(avg))}" stroke="var(--warn)" stroke-width="1.5" stroke-dasharray="4 4"/>` : ""}
    <path class="fx-area" d="${area}" fill="url(#${id})"/>
    <path class="fx-line" d="${d}" fill="none" stroke="${color}" stroke-width="2.2" stroke-linejoin="round" stroke-linecap="round" vector-effect="non-scaling-stroke"/>
    <circle class="fx-peak" cx="${r1(x(peak.i))}" cy="${r1(y(peak.v))}" r="3.5" fill="${color}" stroke="var(--surface)" stroke-width="2"/>
    ${ticks}
    <g class="fx-guide" display="none"><line class="fx-gl" x1="0" x2="0" y1="${pad.t}" y2="${pad.t + h}" vector-effect="non-scaling-stroke"/></g>
    ${hits}</svg>`;
}

/** Ступенчатый спарклайн сальдо долга (события по датам); направляющая с датой и сальдо. */
export function stepLine(points, { width = 340, height = 90, color = "var(--accent)", what = "Долг" } = {}) {
  if (points.length < 2) return "";
  const pad = { l: 4, r: 4, t: 8, b: 8 };
  const ts = points.map(p => new Date(p.date + "T12:00:00").getTime());
  const t0 = Math.min(...ts), t1 = Math.max(...ts) || t0 + 1;
  const vmax = Math.max(1, ...points.map(p => p.value)), vmin = Math.min(0, ...points.map(p => p.value));
  const w = width - pad.l - pad.r, h = height - pad.t - pad.b;
  const x = t => pad.l + ((t - t0) / Math.max(1, t1 - t0)) * w;
  const y = v => pad.t + h - ((v - vmin) / (vmax - vmin || 1)) * h;
  let d = `M${r1(x(ts[0]))} ${r1(y(points[0].value))}`;
  for (let i = 1; i < points.length; i++) d += `H${r1(x(ts[i]))}V${r1(y(points[i].value))}`;
  const area = d + `V${pad.t + h}H${r1(x(ts[0]))}Z`;
  const id = "s" + Math.random().toString(36).slice(2, 7);
  const last = points[points.length - 1];
  let hits = "";
  points.forEach((p, i) => {
    const xi = x(ts[i]), x0 = i === 0 ? 0 : (x(ts[i - 1]) + xi) / 2, x1 = i === points.length - 1 ? width : (xi + x(ts[i + 1])) / 2;
    const prev = points[i - 1];
    const tip = [dayTitle(p.date), [what, som(p.value)],
      prev && p.value !== prev.value ? [p.value > prev.value ? "Добавилось" : p.down || "Вернули", som(Math.abs(p.value - prev.value)), p.value > prev.value ? "neg" : "pos"] : null, p.note || null];
    hits += `<rect class="fx-hitbox" x="${r1(x0)}" y="0" width="${r1(Math.max(1, x1 - x0))}" height="${height}" fill="transparent"
      data-gx="${r1(xi)}" data-gy="${r1(y(p.value))}" data-gc="${esc(color)}" ${fxAttrs(tip, { i })}/>`;
  });
  return `<svg class="chart fx" viewBox="0 0 ${width} ${height}" preserveAspectRatio="none" height="${height}" role="group" aria-label="Сальдо долга по времени">
    <defs><linearGradient id="${id}" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stop-color="${color}" stop-opacity=".22"/><stop offset="1" stop-color="${color}" stop-opacity="0"/></linearGradient></defs>
    <line class="grid" x1="${pad.l}" x2="${width - pad.r}" y1="${r1(y(0))}" y2="${r1(y(0))}"/>
    <path class="fx-area" d="${area}" fill="url(#${id})"/><path class="fx-line" d="${d}" fill="none" stroke="${color}" stroke-width="2" vector-effect="non-scaling-stroke"/>
    <circle cx="${r1(x(ts[ts.length - 1]))}" cy="${r1(y(last.value))}" r="3.5" fill="${color}" stroke="var(--surface)" stroke-width="2"/>
    <g class="fx-guide" display="none"><line class="fx-gl" x1="0" x2="0" y1="${pad.t}" y2="${pad.t + h}" vector-effect="non-scaling-stroke"/></g>
    ${hits}</svg>`;
}

/** Полукруглый индикатор 0–100 (надёжность). */
export function gauge(score, { size = 120, color = "var(--pos)", tip = null } = {}) {
  const R = size / 2 - 9, cx = size / 2, cy = size / 2 + 4;
  const C = Math.PI * R;
  const v = Math.max(0, Math.min(100, score ?? 0));
  return `<svg class="chart fx gauge" viewBox="0 0 ${size} ${size / 2 + 14}" width="${size}" height="${size / 2 + 14}" role="group" aria-label="Надёжность">
    <g ${fxAttrs(tip || [`Надёжность ${score ?? "—"} из 100`])}>
    <rect class="fx-hitbox" x="0" y="0" width="${size}" height="${size / 2 + 14}" fill="transparent"/>
    <path d="M${cx - R} ${cy} A${R} ${R} 0 0 1 ${cx + R} ${cy}" fill="none" stroke="var(--surface-3)" stroke-width="12" stroke-linecap="round"/>
    ${v > 0 ? `<path class="fx-arc" d="M${cx - R} ${cy} A${R} ${R} 0 0 1 ${cx + R} ${cy}" fill="none" stroke="${color}" stroke-width="12" stroke-linecap="round" stroke-dasharray="${r1((C * v) / 100)} ${r1(C)}"/>` : ""}
    </g></svg>`;
}

/** Столбики одной серии по месяцам (траты группы/места). rows: [{month, total, count?}]; тап — открыть месяц. */
export function barsMonths(rows, { width = 340, height = 150, current = null, color = "var(--accent)", avg = null, what = "Потрачено" } = {}) {
  const pad = { l: 6, r: 6, t: 16, b: 22 };
  const max = Math.max(1, ...rows.map(r => r.total), avg || 0);
  const n = rows.length || 1, cw = (width - pad.l - pad.r) / n, bw = Math.min(26, cw * 0.56);
  const h = height - pad.t - pad.b;
  const y = v => pad.t + h - (Math.max(0, v) / max) * h;
  let out = `<line class="grid" x1="${pad.l}" x2="${width - pad.r}" y1="${pad.t + h}" y2="${pad.t + h}"/>`;
  if (avg) out += `<line class="fx-avg" x1="${pad.l}" x2="${width - pad.r}" y1="${r1(y(avg))}" y2="${r1(y(avg))}" stroke="var(--warn)" stroke-width="1.5" stroke-dasharray="4 4"/>`;
  rows.forEach((r, i) => {
    const cx = pad.l + cw * i + cw / 2, on = r.month === current;
    const prev = rows[i - 1];
    const tip = [fmtMonth(r.month), [what, som(r.total)], r.count != null ? ["Покупок", String(r.count)] : null,
      r.count ? ["Средний чек", som(r.total / r.count)] : null,
      avg ? deltaLine("К среднему", r.total, avg) : null,
      prev ? deltaLine(`К ${MONTHS_SHORT[Number(prev.month.slice(5)) - 1]}`, r.total, prev.total) : null, on ? null : "тап — открыть месяц"];
    out += `<g class="fx-col ${on ? "cur" : ""}" data-month="${r.month}" style="cursor:pointer" ${fxAttrs(tip, { i })}>
      <rect class="fx-hitbox" x="${r1(cx - cw / 2)}" y="0" width="${r1(cw)}" height="${height}" fill="transparent"/>
      <rect class="fx-bar" style="--i:${i}" x="${r1(cx - bw / 2)}" y="${r1(y(r.total))}" width="${r1(bw)}" height="${r1(Math.max(1, pad.t + h - y(r.total)))}" rx="${r1(Math.min(6, bw / 3))}" fill="${color}" opacity="${current && !on ? 0.5 : 1}"/>
      <text class="fx-val" x="${r1(cx)}" y="${r1(y(r.total) - 4)}" text-anchor="middle" style="fill:var(--text);font-weight:700" opacity="${on && r.total > 0 ? 1 : 0}">${kfmt(r.total)}</text>
      <text x="${r1(cx)}" y="${height - 5}" text-anchor="middle" ${on ? 'style="fill:var(--text);font-weight:700"' : ""}>${MONTHS_SHORT[Number(r.month.slice(5)) - 1]}</text></g>`;
  });
  return `<svg class="chart fx" viewBox="0 0 ${width} ${height}" preserveAspectRatio="none" height="${height}" role="group" aria-label="Траты по месяцам">${out}</svg>`;
}

/** Простые столбики с подписями (дни недели, часы). values — числа; tips[i] — строки подсказки; пик выделен. */
export function barsSimple(values, labels, { width = 340, height = 110, color = "var(--accent)", every = 1, tips = null, hrefs = null, label = "" } = {}) {
  const pad = { l: 4, r: 4, t: 8, b: 20 };
  const max = Math.max(1, ...values), n = values.length;
  const cw = (width - pad.l - pad.r) / n, bw = Math.max(2, Math.min(22, cw * 0.62)), h = height - pad.t - pad.b;
  const peak = values.indexOf(Math.max(...values));
  let out = "";
  values.forEach((v, i) => {
    const cx = pad.l + cw * i + cw / 2, bh = (Math.max(0, v) / max) * h;
    const tip = tips?.[i] || [labels[i], ["Значение", String(v)]];
    out += `<g class="fx-col" ${fxAttrs(tip, { href: hrefs?.[i] || "", i })}>
      <rect class="fx-hitbox" x="${r1(cx - cw / 2)}" y="0" width="${r1(cw)}" height="${height}" fill="transparent"/>
      <rect class="fx-bar" style="--i:${i}" x="${r1(cx - bw / 2)}" y="${r1(pad.t + h - Math.max(1, bh))}" width="${r1(bw)}" height="${r1(Math.max(1, bh))}" rx="${r1(Math.min(4, bw / 3))}" fill="${v > 0 ? color : "var(--surface-3)"}" opacity="${i === peak || !v ? 1 : 0.55}"/>
      ${i % every === 0 ? `<text x="${r1(cx)}" y="${height - 5}" text-anchor="middle" ${i === peak ? 'style="fill:var(--text);font-weight:700"' : ""}>${esc(labels[i])}</text>` : ""}</g>`;
  });
  return `<svg class="chart fx" viewBox="0 0 ${width} ${height}" preserveAspectRatio="none" height="${height}" role="group" aria-label="${esc(label)}">${out}</svg>`;
}

/** Мини-график для строки списка: столбики по месяцам, последний — ярче; наведение — месяц и сумма.
 *  Не в порядке Tab (строка-ссылка сама фокусируется); тап по столбику — подсказка, второй — переход строки. */
export function spark(values, { width = 64, height = 24, color = "var(--accent)", months = null } = {}) {
  if (!values?.length) return "";
  const max = Math.max(1, ...values), n = values.length, cw = width / n, bw = Math.max(2, cw * 0.62);
  let out = "";
  values.forEach((v, i) => {
    const bh = Math.max(1.5, (Math.max(0, v) / max) * (height - 2));
    const m = months?.[months.length - n + i];
    const tip = [m ? fmtMonth(m) : `${n - 1 - i ? `${n - 1 - i} мес. назад` : "Этот месяц"}`, ["Потрачено", som(v)], i ? deltaLine("К прошлому", v, values[i - 1]) : null];
    out += `<g class="fx-col" ${fxAttrs(tip, { i: 1 })}><rect class="fx-hitbox" x="${r1(cw * i)}" y="0" width="${r1(cw)}" height="${height}" fill="transparent"/>
      <rect class="fx-bar" style="--i:${i}" x="${r1(cw * i + (cw - bw) / 2)}" y="${r1(height - bh)}" width="${r1(bw)}" height="${r1(bh)}" rx="1.5" fill="${color}" opacity="${i === n - 1 ? 1 : 0.4}"/></g>`;
  });
  return `<svg class="spark chart fx" viewBox="0 0 ${width} ${height}" width="${width}" height="${height}" role="group" aria-label="По месяцам">${out}</svg>`;
}
