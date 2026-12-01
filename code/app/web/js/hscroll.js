// Горизонтальные ряды на ноутбуке (отзыв владельца №2): вкладки, чипы, шаблоны, категории.
// * колесо мыши: вертикальная прокрутка → горизонтальная (если ряду есть куда ехать);
// * перетаскивание мышью (клик после перетаскивания не срабатывает);
// * стрелки ‹ › по краям при наведении (только для мыши), клавиши ← → на кнопках ряда.
// Ставится один раз на документ; новые ряды подхватываются сами (делегирование + MutationObserver).

const ROW = ".chips:not(.wrap)";
const fine = matchMedia("(hover: hover) and (pointer: fine)");

function scrollable(el) { return el.scrollWidth > el.clientWidth + 2; }
function sync(el) {
  if (!el.isConnected) return;
  const can = scrollable(el);
  el.classList.toggle("hs-l", can && el.scrollLeft > 4);
  el.classList.toggle("hs-r", can && el.scrollLeft < el.scrollWidth - el.clientWidth - 4);
}
function ensureArrows(el) {
  if (!fine.matches || el.querySelector(":scope > .hs-arrow")) return;
  const mk = (dir) => {
    const b = document.createElement("button");
    b.type = "button"; b.className = `hs-arrow ${dir}`; b.tabIndex = -1;
    b.setAttribute("aria-label", dir === "l" ? "Прокрутить влево" : "Прокрутить вправо");
    b.innerHTML = `<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="${dir === "l" ? "m15 18-6-6 6-6" : "m9 18 6-6-6-6"}"/></svg>`;
    b.addEventListener("click", e => { e.stopPropagation(); e.preventDefault(); el.scrollBy({ left: (dir === "l" ? -1 : 1) * el.clientWidth * 0.7, behavior: "smooth" }); });
    return b;
  };
  el.prepend(mk("l")); el.append(mk("r"));
  el.addEventListener("scroll", () => sync(el), { passive: true });
  sync(el);
}

export function installHScroll() {
  // колесо
  document.addEventListener("wheel", e => {
    if (e.ctrlKey) return;
    const el = e.target.closest?.(ROW);
    if (!el || !scrollable(el)) return;
    if (Math.abs(e.deltaY) <= Math.abs(e.deltaX)) return; // тачпад уже крутит вбок
    const max = el.scrollWidth - el.clientWidth;
    if ((e.deltaY < 0 && el.scrollLeft <= 0) || (e.deltaY > 0 && el.scrollLeft >= max)) return; // упёрлись — пусть крутится страница
    e.preventDefault();
    el.scrollLeft += e.deltaY * (e.deltaMode === 1 ? 32 : 1);
  }, { passive: false });

  // перетаскивание мышью
  let drag = null;
  document.addEventListener("pointerdown", e => {
    if (e.pointerType !== "mouse" || e.button !== 0) return;
    const el = e.target.closest?.(ROW);
    if (!el || !scrollable(el) || e.target.closest(".hs-arrow")) return;
    drag = { el, x: e.clientX, left: el.scrollLeft, moved: false };
  });
  document.addEventListener("pointermove", e => {
    if (!drag) return;
    const dx = e.clientX - drag.x;
    if (!drag.moved && Math.abs(dx) < 6) return;
    drag.moved = true;
    drag.el.classList.add("hs-drag");
    drag.el.scrollLeft = drag.left - dx;
  });
  const end = () => {
    if (!drag) return;
    const d = drag; drag = null;
    d.el.classList.remove("hs-drag");
    if (d.moved) { // гасим клик, который придёт после перетаскивания
      const kill = ev => { ev.stopPropagation(); ev.preventDefault(); };
      document.addEventListener("click", kill, { capture: true, once: true });
      setTimeout(() => document.removeEventListener("click", kill, { capture: true }), 50);
    }
  };
  document.addEventListener("pointerup", end);
  document.addEventListener("pointercancel", end);

  // клавиши ← → внутри ряда
  document.addEventListener("keydown", e => {
    if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
    const el = e.target.closest?.(ROW);
    if (!el || e.target.matches("input,textarea")) return;
    const items = [...el.querySelectorAll(":scope > button:not(.hs-arrow), :scope > a")];
    const i = items.indexOf(e.target);
    if (i < 0) return;
    const next = items[i + (e.key === "ArrowRight" ? 1 : -1)];
    if (next) { e.preventDefault(); next.focus(); next.scrollIntoView({ block: "nearest", inline: "nearest", behavior: "smooth" }); }
  });

  // стрелки при наведении — подхватываем новые ряды
  const scan = () => document.querySelectorAll(ROW).forEach(el => { ensureArrows(el); sync(el); });
  let t;
  new MutationObserver(() => { clearTimeout(t); t = setTimeout(scan, 60); }).observe(document.body, { childList: true, subtree: true });
  addEventListener("resize", () => { clearTimeout(t); t = setTimeout(scan, 100); });
  scan();
}
