// «Возврат долга по ссылке» (contract.md §4.28): личный QR ELQR, счёт для возвратов и выключатель.
// QR читается прямо в браузере, картинка никуда не уходит; на сервер — только текст из QR. Обратно он не приходит:
// видно лишь имя и последние 4 цифры.
import { html, render, ico, toggle, openSheet, toast, confirmSheet } from "../ui.js";
import { S } from "../store.js";
import { apiDirect } from "../api.js";
import { pickAccount } from "./common.js";

const errText = e => (e?.details?.fields ? Object.values(e.details.fields)[0] : "") || e?.message || "Не получилось";

let lib = null;
function loadReader() {
  lib ||= new Promise((ok, no) => {
    const s = document.createElement("script");
    s.src = "vendor/jsqr.js";
    s.onload = () => ok(window.jsQR);
    s.onerror = () => { lib = null; s.remove(); no(new Error("Нет связи — попробуй ещё раз")); };
    document.head.appendChild(s);
  });
  return lib;
}

/** Текст QR с картинки. Скриншот банка бывает мелким, крупным или цветным — пробуем несколько размеров. */
export async function readQr(file) {
  const [jsQR, img] = await Promise.all([loadReader(), createImageBitmap(file).catch(() => null)]);
  if (!img) throw new Error("Не открылась картинка — нужен скриншот или фото QR");
  const canvas = document.createElement("canvas"), g = canvas.getContext("2d", { willReadFrequently: true });
  const big = Math.max(img.width, img.height);
  for (const size of [Math.min(big, 1600), 1000, 700, 450]) {
    const k = size / big;
    canvas.width = Math.round(img.width * k); canvas.height = Math.round(img.height * k);
    g.fillStyle = "#fff"; g.fillRect(0, 0, canvas.width, canvas.height);
    g.drawImage(img, 0, 0, canvas.width, canvas.height);
    const px = g.getImageData(0, 0, canvas.width, canvas.height);
    for (const level of [0, 128, 170, 90]) {
      const d = new Uint8ClampedArray(px.data);
      if (level) for (let i = 0; i < d.length; i += 4) d[i] = d[i + 1] = d[i + 2] = 0.3 * d[i] + 0.59 * d[i + 1] + 0.11 * d[i + 2] < level ? 0 : 255;
      const found = jsQR(d, canvas.width, canvas.height);
      if (found?.data) return found.data;
    }
  }
  throw new Error("Не нашёл QR на картинке — обрежь её поближе к QR");
}

export const paySub = p => !p.qr_set ? "QR не добавлен — должник видит только сумму"
  : `${p.enabled ? "включено" : "выключено"} · ${[p.recipient, p.last4 && `••${p.last4}`].filter(Boolean).join(" ") || "QR добавлен"}`;

export function paySheet(state, onChange) {
  let p = state, busy = false;
  const s = openSheet({ roOk: true, title: "Возврат долга по ссылке", body: html`<div data-pay class="pay-sheet"></div>` });
  const host = s.body.querySelector("[data-pay]");
  const account = () => S.acc.get(p.account_id ?? S.meta.settings.default_account_id);
  function draw() {
    render(host, html`<p class="sheet-text">На странице должника появится кнопка «Оплатить» с уже вписанной суммой долга. Когда он нажмёт «Я перевёл», бот спросит тебя. Долг закроется только после твоего «Да, пришли».</p>
      ${p.qr_set ? html`<div class="note info">${ico("check", { size: 18 })}<span>QR добавлен${p.recipient ? ` · ${p.recipient}` : ""}${p.last4 ? ` · ••${p.last4}` : ""}</span></div>
        <div class="card">${toggle("pay_on", p.enabled, { label: "Показывать должникам", sub: "на всех страницах по твоим ссылкам, где есть долг" })}</div>
        <button type="button" class="pick" data-acc><span class="pick-main"><small>Возврат записывать на счёт</small>${account()?.name || "—"}</span>${ico("chevR", { size: 18 })}</button>` : ""}
      <label class="btn ${p.qr_set ? "btn-soft" : "btn-primary btn-lg"} btn-block">${ico("camera", { size: 18 })} ${busy ? "Читаю…" : p.qr_set ? "Заменить QR" : "Выбрать скриншот QR"}<input type="file" accept="image/*" data-file hidden></label>
      <p class="field-hint">Нужен твой постоянный QR для получения переводов из приложения банка. В нём есть номер телефона: его увидит каждый, у кого есть ссылка на долг.</p>
      ${p.qr_set ? html`<button class="btn btn-danger-soft btn-block" data-del>${ico("trash", { size: 18 })} Удалить QR</button>` : ""}`);
  }
  async function save(body, done) {
    try { p = await apiDirect("PATCH", "settings/pay", body); toast(done, { timeout: 1800 }); onChange(p); draw(); return true; }
    catch (e) { toast(errText(e), { kind: "err", timeout: 4000 }); draw(); return false; }
  }
  async function askAccount() {
    const id = await pickAccount({ title: "Куда приходят деньги", selected: p.account_id });
    if (id) await save({ account_id: id }, "Сохранил");
  }
  host.addEventListener("change", async e => {
    if (e.target.name === "pay_on") return save({ enabled: e.target.checked }, e.target.checked ? "Включил" : "Выключил");
    const file = e.target.matches("[data-file]") && e.target.files[0];
    if (!file || busy) return;
    e.target.value = "";
    busy = true; draw();
    let link = null;
    try { link = await readQr(file); } catch (err) { toast(err.message, { kind: "err", timeout: 4000 }); }
    busy = false;
    if (!link) return draw();
    // счёт по умолчанию может быть в другом банке, чем QR, — спрашиваем сразу
    if (await save({ link }, "QR добавлен")) await askAccount();
  });
  host.addEventListener("click", async e => {
    if (e.target.closest("[data-acc]")) askAccount();
    else if (e.target.closest("[data-del]")) {
      if (await confirmSheet({ roOk: true, title: "Удалить QR?", text: "Кнопка оплаты пропадёт со всех страниц должников.", ok: "Удалить", danger: true })) save({ link: "" }, "QR удалён");
    }
  });
  draw();
}
