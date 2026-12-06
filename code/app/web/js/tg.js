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

// Запуск из Telegram отмечает js/tg-early.js (самый ранний скрипт, до роутера); здесь — повтор на случай, если его не было.
function detect() {
  const h = location.hash || "";
  try {
    if (h.includes("tgWebAppData=")) { sessionStorage.setItem("tg_launch", "1"); sessionStorage.setItem("tg_hash", h); return true; }
    if (window.TelegramWebviewProxy) { sessionStorage.setItem("tg_launch", "1"); return true; }
    return sessionStorage.getItem("tg_launch") === "1";
  } catch { return h.includes("tgWebAppData=") || !!window.TelegramWebviewProxy; }
}

/** initData из исходного адреса запуска (сохранён tg-early.js до того, как приложение сменило hash). */
function launchInitData() {
  try {
    const h = sessionStorage.getItem("tg_hash") || (location.hash.includes("tgWebAppData=") ? location.hash : "");
    if (!h) return "";
    return new URLSearchParams(h.replace(/^#/, "")).get("tgWebAppData") || "";
  } catch { return ""; }
}

function loadScript(src) {
  return new Promise((res, rej) => {
    // tg-early.js уже начал грузить скрипт — ждём его, а не грузим второй раз
    const early = document.getElementById("tg-sdk");
    if (early) {
      if (window.Telegram?.WebApp || early.dataset.state === "loaded") return res();
      if (early.dataset.state === "error") return rej(new Error("tg sdk"));
      early.addEventListener("load", () => res(), { once: true });
      early.addEventListener("error", () => rej(new Error("tg sdk")), { once: true });
      return;
    }
    const s = document.createElement("script");
    s.src = src; s.async = true; s.onload = res; s.onerror = rej;
    document.head.appendChild(s);
  });
}
const withTimeout = (p, ms) => Promise.race([p, new Promise((_, rej) => setTimeout(() => rej(new Error("timeout")), ms))]);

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
      else if (!window.Telegram?.WebApp) await withTimeout(loadScript(TG_SRC), 8000);
    } catch { /* скрипт Telegram не загрузился — initData всё равно возьмём из адреса запуска (launchInitData) */ }
    W = window.Telegram?.WebApp || null;
    if (!W) return !!launchInitData();
    // некоторые клиенты (Telegram Desktop) отдают initData не сразу — ждём до 1,5 с, прежде чем решать
    for (let i = 0; i < 15 && !W.initData && !launchInitData(); i++) await new Promise(r => setTimeout(r, 100));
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
    // T2-17: Mini App во весь экран — шапка Telegram (кнопки «Закрыть» / «⋯») поверх страницы. Отступы берём из
    // safeAreaInset + contentSafeAreaInset (Bot API 8.0); скрипт Telegram и сам ставит эти переменные, мы дублируем —
    // на случай старого кэшированного скрипта. CSS: --safe-t в app.css.
    const setSafe = () => {
      const st = document.documentElement.style;
      for (const [pre, v] of [["--tg-safe-area-inset-", W.safeAreaInset], ["--tg-content-safe-area-inset-", W.contentSafeAreaInset]]) {
        if (!v) continue;
        for (const k of ["top", "bottom", "left", "right"]) st.setProperty(pre + k, (Number(v[k]) || 0) + "px");
      }
    };
    setSafe();
    ["safeAreaChanged", "contentSafeAreaChanged", "fullscreenChanged"].forEach(ev => W.onEvent?.(ev, setSafe));
    return true;
  },
  /** Есть ли признаки запуска из Telegram (даже если скрипт Telegram не загрузился). */
  get launched() { return detect(); },
  initData() { return W?.initData || launchInitData(); },
  /** Диагностика входа для экрана «Откройте через кнопку бота» — только признаки и длины, без самих значений. */
  diag() {
    const sdk = document.getElementById("tg-sdk");
    let saved = "", plat = "";
    try { saved = sessionStorage.getItem("tg_hash") || ""; } catch {}
    try { plat = new URLSearchParams((saved || location.hash).replace(/^#/, "")).get("tgWebAppPlatform") || ""; } catch {}
    const w = window.Telegram?.WebApp;
    return {
      platform: w?.platform || plat || "—", version: w?.version || "—",
      sdk: sdk ? (sdk.dataset.state || "грузится") : (w ? "есть" : "нет"),
      webApp: !!w, initData: (w?.initData || "").length, fromLaunch: launchInitData().length,
      hashData: (location.hash || "").includes("tgWebAppData="), savedHash: !!saved,
      searchTg: /tgWebApp/.test(location.search), proxy: !!window.TelegramWebviewProxy,
      notify: typeof window.external?.notify === "function", path: location.pathname,
    };
  },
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
    } else if (navigator.vibrate && kind !== "select" && navigator.userActivation?.hasBeenActive !== false) {
      // T6-10: до первого касания Chrome блокирует vibrate и пишет предупреждение в консоль — не зовём
      try { navigator.vibrate(kind === "error" ? [20, 40, 20] : kind === "success" ? 12 : 6); } catch {}
    }
  },
};
