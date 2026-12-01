// Интерактив графиков (отзыв владельца №22). Ставится один раз на документ (делегирование), графики — из charts.js:
// элементы данных несут data-tip / data-href / data-month, линии — data-gx/gy/gc для направляющей, пончик — data-c1..3.
// * мышь: наведение — подсказка у курсора, элемент подсвечен, остальные приглушены; клик — переход (data-href)
//   или обработчик экрана (data-month);
// * касание: первый тап — подсказка, второй тап по тому же — переход, тап мимо — скрыть;
// * клавиатура: Tab заходит в график, ←/→ (↑/↓, Home/End) — по элементам, подсказка с фокуса, Enter — переход, Esc — скрыть.
// Подсказка не вылезает за край экрана.

const HIT = ".chart.fx [data-tip]";
let pop = null, active = null, pointer = "mouse", centerEl = null;

const hit = el => el?.closest?.(HIT) || null;
const svgOf = t => t.ownerSVGElement || t.closest("svg");

function lines(t) {
  return (t.dataset.tip || "").split("\n").map(l => l.split("\t"));
}
function fill(t) {
  const ls = lines(t);
  pop.replaceChildren();
  ls.forEach((cells, i) => {
    const row = document.createElement("div");
    if (cells.length === 1) {
      row.className = i === 0 ? "cp-title" : "cp-note";
      row.textContent = cells[0];
    } else {
      row.className = "cp-row";
      const k = document.createElement("span"); k.textContent = cells[0];
      const v = document.createElement("b"); v.textContent = cells[1];
      if (cells[2]) v.className = cells[2];
      row.append(k, v);
    }
    pop.append(row);
  });
}
function place(px, py) {
  pop.hidden = false;
  const w = pop.offsetWidth, h = pop.offsetHeight, m = 8;
  const vw = document.documentElement.clientWidth, vh = window.innerHeight;
  let x = px - w / 2, y = py - h - 14;
  if (y < m) y = py + 18;                       // сверху нет места — под точкой
  if (y + h > vh - m) y = Math.max(m, vh - h - m);
  x = Math.max(m, Math.min(vw - w - m, x));     // не за край
  pop.style.transform = `translate(${Math.round(x)}px, ${Math.round(y)}px)`;
}
function anchor(t) {
  // точка привязки: у линии — точка данных, у столбика/сегмента — верх элемента
  const svg = svgOf(t);
  if (t.dataset.gx && svg) {
    const ctm = svg.getScreenCTM();
    if (ctm) {
      const p = svg.createSVGPoint(); p.x = Number(t.dataset.gx); p.y = Number((t.dataset.gy || "0").split(",")[0]);
      const s = p.matrixTransform(ctm);
      return [s.x, s.y];
    }
  }
  const vis = t.querySelector?.(".fx-bar, .fx-seg") || t;
  const r = vis.getBoundingClientRect();
  return [r.left + r.width / 2, r.top];
}
function guide(t, on) {
  const svg = svgOf(t);
  const g = svg?.querySelector(".fx-guide");
  if (!g) return;
  if (!on || !t.dataset.gx) { g.style.display = "none"; return; }
  const x = t.dataset.gx;
  const ln = g.querySelector(".fx-gl");
  ln.setAttribute("x1", x); ln.setAttribute("x2", x);
  const ys = (t.dataset.gy || "").split(",").filter(Boolean), cs = (t.dataset.gc || "").split(",");
  [...g.querySelectorAll(".fx-dot")].forEach((c, i) => { if (i >= ys.length) c.remove(); });
  ys.forEach((y, i) => {
    let c = g.querySelectorAll(".fx-dot")[i];
    if (!c) { c = document.createElementNS("http://www.w3.org/2000/svg", "circle"); c.setAttribute("class", "fx-dot"); c.setAttribute("r", "4.5"); g.append(c); }
    c.setAttribute("cx", x); c.setAttribute("cy", y); c.setAttribute("fill", cs[i] || cs[0] || "var(--accent)");
  });
  g.style.display = "inline"; // в разметке display="none" (атрибут, не style — CSP страницы должника)
}
function center(t, on) {
  if (on && t.dataset.c1 != null) {
    const c = t.closest(".donut-wrap")?.querySelector(".donut-center");
    if (!c) return;
    if (!c.__orig) c.__orig = c.innerHTML;
    c.replaceChildren(...[["k", t.dataset.c1], ["v", t.dataset.c2], ["s", t.dataset.c3]].filter(x => x[1]).map(([cls, txt]) => {
      const d = document.createElement("div"); d.className = cls; d.textContent = txt; return d;
    }));
    c.classList.add("fx-on");
    centerEl = c;
  } else if (centerEl) {
    if (centerEl.__orig != null) centerEl.innerHTML = centerEl.__orig;
    centerEl.__orig = null; centerEl.classList.remove("fx-on"); centerEl = null;
  }
}
function show(t, ev) {
  if (active && active !== t) unmark(active);
  active = t;
  const svg = svgOf(t);
  svg?.classList.add("has-hl");
  t.classList.add("hl");
  guide(t, true);
  center(t, true);
  fill(t);
  const [x, y] = ev && ev.clientX != null && pointer === "mouse" && !t.dataset.gx ? [ev.clientX, ev.clientY] : anchor(t);
  place(x, y);
}
function unmark(t) {
  t.classList.remove("hl");
  svgOf(t)?.classList.remove("has-hl");
  guide(t, false);
  center(t, false);
}
export function hideChartTip() {
  if (active) unmark(active);
  active = null;
  if (pop) pop.hidden = true;
}
function go(href) {
  hideChartTip();
  if (href.startsWith("#")) { if (location.hash !== href) location.hash = href; } else location.href = href;
}

export function installChartFx() {
  if (pop) return;
  pop = document.createElement("div");
  pop.className = "chart-pop";
  pop.setAttribute("role", "tooltip");
  pop.hidden = true;
  document.body.append(pop);

  document.addEventListener("pointerdown", e => {
    pointer = e.pointerType || "mouse";
    if (pointer !== "mouse" && active && !hit(e.target)) hideChartTip(); // тап мимо — скрыть
  }, true);
  document.addEventListener("pointerover", e => {
    if (e.pointerType !== "mouse") return;
    const t = hit(e.target);
    if (t && t !== active) show(t, e);
  });
  document.addEventListener("pointermove", e => {
    if (e.pointerType !== "mouse" || !active) return;
    const t = hit(e.target);
    if (!t) return;
    if (t !== active) show(t, e);
    else if (!t.dataset.gx) place(e.clientX, e.clientY);
  }, { passive: true });
  document.addEventListener("pointerout", e => {
    if (e.pointerType !== "mouse" || !active) return;
    const from = hit(e.target), to = hit(e.relatedTarget);
    if (from === active && to !== active && !to) hideChartTip();
  });
  // клик: касанием — первый тап только показывает; мышью/клавиатурой — сразу переход
  document.addEventListener("click", e => {
    const t = hit(e.target);
    if (!t) return;
    if (pointer !== "mouse" && pointer !== "keyboard" && active !== t) {
      e.preventDefault(); e.stopImmediatePropagation();
      show(t);
      return;
    }
    if (t.dataset.href) { e.preventDefault(); e.stopImmediatePropagation(); go(t.dataset.href); return; }
    hideChartTip(); // data-month и прочее — обработает экран
  }, true);
  document.addEventListener("focusin", e => { const t = hit(e.target); if (t && t.matches(":focus-visible")) { pointer = "keyboard"; show(t); } });
  document.addEventListener("focusout", e => { if (hit(e.target) && !hit(e.relatedTarget) && pointer === "keyboard") hideChartTip(); });
  document.addEventListener("keydown", e => {
    const t = hit(e.target);
    if (!t) { if (e.key === "Escape" && active) hideChartTip(); return; }
    const all = [...svgOf(t).querySelectorAll("[data-tip]")];
    const i = all.indexOf(t);
    let j = null;
    if (e.key === "ArrowRight" || e.key === "ArrowDown") j = Math.min(all.length - 1, i + 1);
    if (e.key === "ArrowLeft" || e.key === "ArrowUp") j = Math.max(0, i - 1);
    if (e.key === "Home") j = 0;
    if (e.key === "End") j = all.length - 1;
    if (j !== null) {
      e.preventDefault();
      all.forEach(x => x.setAttribute("tabindex", "-1"));
      all[j].setAttribute("tabindex", "0");
      pointer = "keyboard";
      all[j].focus({ preventScroll: true });
      show(all[j]);
      return;
    }
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      pointer = "keyboard";
      if (t.dataset.href) go(t.dataset.href);
      else t.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true }));
    }
    if (e.key === "Escape") hideChartTip();
  });
  addEventListener("scroll", () => { if (active && pointer !== "mouse") { const [x, y] = anchor(active); place(x, y); } else if (active) hideChartTip(); }, { passive: true, capture: true });
  addEventListener("resize", hideChartTip);
  addEventListener("hashchange", hideChartTip);
  // перерисовка экрана убрала активный элемент — подсказку тоже
  new MutationObserver(() => { if (active && !active.isConnected) hideChartTip(); }).observe(document.body, { childList: true, subtree: true });
}
