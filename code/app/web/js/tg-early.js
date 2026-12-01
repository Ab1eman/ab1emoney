// Самый ранний скрипт (обычный, не модуль; в index.html — до CSS и модулей): узнать запуск из Telegram ДО того,
// как приложение тронет адрес, сохранить исходный hash с tgWebAppData и сразу начать грузить telegram-web-app.js.
// Признаки Telegram: tgWebAppData в hash; tgWebApp* в адресе; мост TelegramWebviewProxy (iOS/Android) или
// external.notify (Windows Phone/старые клиенты); уже отмеченный в этой вкладке запуск (sessionStorage).
(function () {
  try {
    var ss = window.sessionStorage, h = location.hash || "", q = location.search || "";
    if (h.indexOf("tgWebAppData=") >= 0) {
      ss.setItem("tg_launch", "1");
      ss.setItem("tg_hash", h);           // initData про запас: если скрипт Telegram не отдаст её, возьмём отсюда
    } else if (/[?&#]tgWebApp(StartParam|Platform|Version)=/.test(q + h) || window.TelegramWebviewProxy ||
               (window.external && typeof window.external.notify === "function")) {
      ss.setItem("tg_launch", "1");
    }
    if (ss.getItem("tg_launch") === "1" && !(window.Telegram && window.Telegram.WebApp) && !document.getElementById("tg-sdk")) {
      var s = document.createElement("script");
      s.id = "tg-sdk"; s.src = "https://telegram.org/js/telegram-web-app.js"; s.async = false;
      s.onload = function () { s.setAttribute("data-state", "loaded"); };
      s.onerror = function () { s.setAttribute("data-state", "error"); };
      document.head.appendChild(s);
    }
  } catch (e) { /* без sessionStorage — tg.js определит по hash сам */ }
})();
