// Заглушка Telegram.WebApp для проверки Mini App без Telegram (?tgdemo=1). Только для разработки:
// тёмная тема Telegram, нарисованные BackButton и MainButton, haptic — в консоль. initData пустая
// (ядро без подписи ответит 401 — поэтому tgdemo имеет смысл вместе с ?mock=1).
// ?tgdemo=1 / ?tgdemo=dark — тёмная тема Telegram, ?tgdemo=light — светлая
const LIGHT = {
  bg_color: "#ffffff", secondary_bg_color: "#efeff3", section_bg_color: "#ffffff", text_color: "#000000",
  hint_color: "#707579", subtitle_text_color: "#707579", link_color: "#3390ec", button_color: "#3390ec",
  button_text_color: "#ffffff", header_bg_color: "#ffffff", destructive_text_color: "#e53935", bottom_bar_bg_color: "#ffffff",
};
const mode = new URLSearchParams(location.search).get("tgdemo") === "light" ? "light" : "dark";
const DARK = {
  bg_color: "#17212b", secondary_bg_color: "#0e1621", section_bg_color: "#17212b", text_color: "#f5f5f5",
  hint_color: "#708499", subtitle_text_color: "#708499", link_color: "#6ab3f3", button_color: "#5288c1",
  button_text_color: "#ffffff", header_bg_color: "#17212b", destructive_text_color: "#ec3942", bottom_bar_bg_color: "#17212b",
};
const theme = mode === "light" ? LIGHT : DARK;
const handlers = { back: [], main: [], themeChanged: [] };
function bar() {
  let b = document.getElementById("tg-stub-main");
  if (!b) {
    b = document.createElement("button");
    b.id = "tg-stub-main";
    b.style.cssText = `position:fixed;left:0;right:0;bottom:0;z-index:200;height:56px;border:0;font:600 16px system-ui;color:#fff;background:${theme.button_color};display:none`;
    b.onclick = () => handlers.main.forEach(f => f());
    document.body.appendChild(b);
    const back = document.createElement("button");
    back.id = "tg-stub-back";
    back.textContent = "‹ Назад";
    back.style.cssText = "position:fixed;left:8px;top:8px;z-index:200;height:34px;padding:0 12px;border:0;border-radius:17px;font:600 14px system-ui;color:#6ab3f3;background:#17212bcc;display:none";
    back.onclick = () => handlers.back.forEach(f => f());
    document.body.appendChild(back);
  }
  return b;
}
const main = {
  text: "", isVisible: false, isActive: true,
  setText(t) { this.text = t; bar().textContent = t; },
  show() { this.isVisible = true; const b = bar(); b.style.display = "block"; const t = document.getElementById("tabbar"); if (t) t.style.bottom = "56px"; document.body.style.paddingBottom = "56px"; },
  hide() { this.isVisible = false; bar().style.display = "none"; const t = document.getElementById("tabbar"); if (t) t.style.bottom = ""; document.body.style.paddingBottom = ""; },
  enable() { this.isActive = true; bar().style.opacity = 1; }, disable() { this.isActive = false; bar().style.opacity = .5; },
  onClick(f) { handlers.main.push(f); },
};
window.Telegram = {
  WebApp: {
    initData: "", initDataUnsafe: { user: { id: 1, first_name: "Демо" } }, version: "8.0", platform: "stub",
    colorScheme: mode, themeParams: theme,
    ready() {}, expand() {}, disableVerticalSwipes() {},
    setHeaderColor(c) { this._header = c; }, setBackgroundColor(c) { this._bg = c; }, setBottomBarColor(c) { this._bottom = c; },
    onEvent(ev, f) { (handlers[ev] ||= []).push(f); },
    BackButton: { isVisible: false, show() { this.isVisible = true; bar(); document.getElementById("tg-stub-back").style.display = "block"; }, hide() { this.isVisible = false; bar(); document.getElementById("tg-stub-back").style.display = "none"; }, onClick(f) { handlers.back.push(f); } },
    MainButton: main,
    HapticFeedback: { impactOccurred(k) { console.debug("haptic", k); }, notificationOccurred(k) { console.debug("haptic", k); }, selectionChanged() {} },
  },
};
