// Service worker — B3 (contract.md §2, §5.5). Scope — относительный (./).
// Оболочка (index.html, js/, css/, icons/) — заранее в кэше; отдаём «сеть, а если её нет за 3 с — кэш»,
// чтобы обновления приходили сразу, а без сети всё открывалось.
// Запросы к API (api/v1/…, в том числе /tg/api/v1/…) service worker НЕ трогает вообще: браузер шлёт их сам, со всеми
// заголовками (X-Telegram-Init-Data). Раньше SW пересобирал запрос по одному адресу — заголовок терялся, и Telegram Desktop
// (там SW активен, в отличие от iPhone) получал 401. Офлайн-копия данных — в IndexedDB (api.js), не здесь.
// Моки (docs/fixtures, docs/examples) — сеть с запасным кэшем.
// Записи (POST/PATCH/PUT/DELETE) НЕ трогаем: очередь — в api.js / IndexedDB.
const VERSION = "budget-b3-v71"; // = BUILD в js/version.js
// Кэш — свой у каждой области: корень приложения и Mini App (/tg/) — два service worker на одном origin. Раньше у них было
// одно имя кэша, а activate удалял «все чужие»: обновившийся первым стирал кэш второго (T6-11). Теперь имя с областью,
// и activate трогает только свои старые кэши (и общие старого образца, без области).
const SCOPE = new URL(self.registration.scope).pathname;
const CACHE = `${VERSION}@${SCOPE}`, DATA = `${CACHE}-data`;
const OLD_SHARED = /^budget-b3-v\d+(-data)?$/;
const mine = k => OLD_SHARED.test(k) || k.endsWith(`@${SCOPE}`) || k.endsWith(`@${SCOPE}-data`);
const SHELL = [
  "./", "index.html", "manifest.webmanifest", "styleguide.html",
  "css/app.css", "css/screens.css",
  "js/app.js", "js/version.js", "js/hscroll.js", "js/chartfx.js", "js/breakdown.js", "js/api.js", "js/store.js", "js/ui.js", "js/format.js", "js/icons.js", "js/cats.js", "js/charts.js", "js/tg.js", "js/tg-early.js", "js/accounts.js", "js/split.js", "js/groupplan.js", "js/quickparse.js",
  "js/screens/common.js", "js/screens/planforms.js", "js/screens/quick.js", "js/screens/feed.js", "js/screens/month.js", "js/screens/onhand.js",
  "js/screens/people.js", "js/screens/person.js", "js/screens/plan.js", "js/screens/hints.js", "js/screens/import.js", "js/screens/settings.js", "js/screens/paysheet.js", "js/screens/stats.js", "js/screens/sharelink.js", "js/screens/telegram.js", "js/screens/categories.js", "js/screens/access.js", "js/screens/goals.js", "js/screens/shared.js", "js/screens/setup.js",
  "icons/icon.svg", "icons/icon-192.png", "icons/icon-512.png", "icons/maskable-512.png", "icons/apple-touch-icon.png",
];

self.addEventListener("install", e => {
  // первая установка — сразу в работу; обновление — ждёт, пока пользователь нажмёт «Обновить» (баннер в приложении)
  // переход со старых сборок (до v12 в приложении не было баннера) — тоже сразу, иначе вкладка жила бы на старой версии
  e.waitUntil(caches.open(CACHE).then(c => Promise.all(SHELL.map(u => c.add(new Request(u, { cache: "reload" })).catch(() => null))))
    .then(() => caches.keys())
    .then(keys => {
      // до v45 SW терял заголовки API-запросов — такую версию заменяем сразу, без баннера «Обновить» (на экране ошибки входа его не видно)
      const oldNoBanner = keys.some(k => { const m = /^budget-b3-v(\d+)$/.exec(k); return m && Number(m[1]) < 45; });
      if (!self.registration.active || oldNoBanner) return self.skipWaiting();
    }));
});
self.addEventListener("activate", e => {
  e.waitUntil(caches.keys().then(keys => Promise.all(keys.filter(k => mine(k) && k !== CACHE && k !== DATA).map(k => caches.delete(k)))).then(() => self.clients.claim()));
});

function timeout(ms) { return new Promise((_, rej) => setTimeout(() => rej(new Error("timeout")), ms)); }
async function networkFirst(req, cacheName, ms) {
  const cache = await caches.open(cacheName);
  try {
    // no-cache: всегда сверяемся с сервером (If-Modified-Since), чтобы обновления не залипали в HTTP-кэше
    const f = req.mode === "navigate" ? fetch(req) : fetch(req.url, { cache: "no-cache", credentials: "same-origin" });
    const res = await (ms ? Promise.race([f, timeout(ms)]) : f);
    if (res && res.ok) cache.put(req, res.clone());
    return res;
  } catch (err) {
    const hit = await cache.match(req, { ignoreSearch: false });
    if (hit) return hit;
    if (req.mode === "navigate") { const idx = await cache.match("index.html") || await caches.match("index.html"); if (idx) return idx; }
    throw err;
  }
}

self.addEventListener("fetch", e => {
  const req = e.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (url.origin !== location.origin) return; // telegram.org и прочее — мимо
  const p = url.pathname;
  if (p.includes("/s/") || p.includes("/share/")) return; // страница должника — без SW приложения (отзыв №24)
  if (p.includes("/join/")) return; // приглашение: токен в адресе не должен попасть в кэш (ревью C1, B3-2)
  if (p.includes("/api/")) return; // API — мимо SW, запрос уходит как есть, с заголовками
  if (p.includes("/docs/fixtures/") || p.includes("/docs/examples/")) {
    e.respondWith(networkFirst(req, DATA, 0));
    return;
  }
  e.respondWith(networkFirst(req, CACHE, 3000));
});

// «Обновить» из баннера → skipWaiting; Настройки спрашивают версию активного service worker
self.addEventListener("message", e => {
  if (e.data?.type === "SKIP_WAITING") self.skipWaiting();
  if (e.data?.type === "GET_VERSION") e.ports?.[0]?.postMessage({ version: VERSION });
});
