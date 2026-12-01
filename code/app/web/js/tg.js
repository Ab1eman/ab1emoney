// Telegram Mini App (contract.md §1.3, §3.3). Вне Telegram всё здесь — пустые заглушки.
// Внутри Telegram: тема из themeParams, BackButton, MainButton «Сохранить», HapticFeedback,
// initData — в заголовке X-Telegram-Init-Data (это делает api.js через tg.initData()).
//
// Как определяем Telegram: при запуске Mini App Telegram кладёт в hash адреса tgWebAppData=…;
// только тогда подгружаем официальный https://telegram.org/js/telegram-web-app.js (единственное
// внешнее подключение, вне Telegram интерфейс полностью офлайн). Для проверки без Telegram есть
// ?tgdemo=1 (или =dark / =light) — локальная заглушка js/tg-stub.js (тема Telegram + нарисованная MainButton).

const TG_SRC = "https://telegram.org/js/telegram-web-app.js";
let W = null;              // window.Telegram.WebApp
let backFn = null, needBackFn = () => false;
let mainFn = null;

function detect() {
  const h = location.hash || "";
  if (h.includes("tgWebAppData=")) { sessionStorage.setItem("tg_launch", "1"); return true; }
  return sessionStorage.getItem("tg_launch") === "1";
}

function loadScript(src) {
  return new Promise((res, rej) => {
    const s = document.createElement("script");
    s.src = src; s.async = true; s.onload = res; s.onerror = rej;
    document.head.appendChild(s);
  });
}

function applyTheme() {
  if (!W) return;
  const p = W.themeParams || {};
  const r = document.documentElement;
  const set = (v, val) => { if (val) r.style.setProperty(v, val); };
  r.dataset.theme = W.colorScheme === "dark" ? "dark" : "light";
  // сбросить прошлые значения (тема могла смениться на лету — событие themeChanged)
  ["--bg", "--surface", "--text", "--text-2", "--text-3", "--accent", "--accent-2", "--accent-soft", "--on-accent", "--link", "--neg", "--header-bg"].forEach(v => r.style.removeProperty(v));
  r.classList.add("tg");
  // Как в самом Telegram: фон экрана — secondary_bg, карточки — section_bg/bg.
  set("--bg", p.secondary_bg_color || p.bg_color);
  set("--surface", p.section_bg_color || p.bg_color);
  set("--text", p.text_color);
  set("--text-2", p.subtitle_text_color || p.hint_color);
  set("--text-3", p.hint_color);
  set("--accent", p.button_color || p.link_color);
  set("--accent-2", p.button_color || p.link_color);
  if (p.button_color) set("--accent-soft", `color-mix(in srgb, ${p.button_color} 16%, transparent)`);
  set("--on-accent", p.button_text_color);
  set("--link", p.link_color);
  set("--neg", p.destructive_text_color);
  set("--header-bg", p.header_bg_color || p.secondary_bg_color);
  // шапка, фон и нижняя панель Telegram — в цвет фона приложения (без полос другого цвета)
  const bg = p.secondary_bg_color || p.bg_color;
  r.style.background = bg || "";
  try {
    if (bg) { W.setHeaderColor?.(bg); W.setBackgroundColor?.(bg); W.setBottomBarColor?.(p.bottom_bar_bg_color || p.section_bg_color || p.bg_color || bg); }
    document.querySelectorAll('meta[name="theme-color"]').forEach(m => bg && m.setAttribute("content", bg));
    sessionStorage.setItem("tg_theme", JSON.stringify(p));
  } catch {}
}

export const tg = {
  get active() { return !!W; },
  async init() {
    const demo = !!new URLSearchParams(location.search).get("tgdemo");
    if (!demo && !detect()) return false;
    try {
      if (demo) await import("./tg-stub.js");
      else await loadScript(TG_SRC);
    } catch { return false; }
    W = window.Telegram?.WebApp || null;
    if (!W) return false;
    W.ready(); W.expand?.();
    try { W.disableVerticalSwipes?.(); } catch {}
    applyTheme();
    W.onEvent?.("themeChanged", applyTheme);
    W.BackButton?.onClick(() => backFn?.());
    // «Сохранить» — своя кнопка в клавиатуре над навигацией (отзыв: MainButton Telegram вставал ПОД нижней навигацией
    // и съедал высоту — клавиатура обрезалась). Кнопку Telegram прячем всегда.
    W.MainButton?.hide?.();
    // высота: стабильная высота вебвью Telegram (без «прыжков» при сворачивании) → --app-h; экраны слушают budget:viewport
    const setH = () => {
      const h = Math.round(W.viewportStableHeight || W.viewportHeight || innerHeight);
      document.documentElement.style.setProperty("--app-h", h + "px");
      dispatchEvent(new CustomEvent("budget:viewport", { detail: { h } }));
    };
    setH();
    W.onEvent?.("viewportChanged", e => { if (!e || e.isStateStable !== false) setH(); });
    return true;
  },
  initData() { return W?.initData || ""; },
  user() { return W?.initDataUnsafe?.user || null; },
  configureBack({ needBack, onBack }) { needBackFn = needBack; backFn = onBack; tg.syncBack(); },
  syncBack() {
    if (!W?.BackButton) return;
    if (needBackFn()) W.BackButton.show(); else W.BackButton.hide();
  },
  /** Показать MainButton; fn = null — скрыть. */
  main(text, fn) {
    // MainButton больше не показываем (см. init): экраны используют свою кнопку «Сохранить». Оставлено для совместимости.
    mainFn = null; void text; void fn;
    W?.MainButton?.hide?.();
    return false;
  },
  haptic(kind = "light") {
    const h = W?.HapticFeedback;
    if (h) {
      if (kind === "success" || kind === "error" || kind === "warning") h.notificationOccurred(kind);
      else if (kind === "select") h.selectionChanged();
      else h.impactOccurred(kind);
    } else if (navigator.vibrate && kind !== "select") {
      try { navigator.vibrate(kind === "error" ? [20, 40, 20] : kind === "success" ? 12 : 6); } catch {}
    }
  },
};
