"""FU (поток T, волна 2): статические проверки веба без браузера.

1. Режим просмотра: каждая кнопка записи из списка RO_WRITE (app.js, гасит нажатие) скрыта или отключена правилом `.ro`
   в screens.css — списки держатся одинаковыми, иначе кнопка видна, но молча не нажимается (или наоборот).
2. Экраны, закрытые в режиме просмотра (RO_CLOSED), существуют в маршрутах.
3. Контраст токенов (T2-7, WCAG AA): текст ≥ 4.5:1 на фоне карточки в обеих темах; текст на цветных кнопках (on-*).
4. T2-17: отступы Mini App читают переменные Telegram в дополнение к env().
"""
import re
from pathlib import Path

WEB = Path(__file__).resolve().parents[2] / "web"


def _read(rel: str) -> str:
    return (WEB / rel).read_text(encoding="utf-8")


def _ro_write() -> list[str]:
    m = re.search(r"const RO_WRITE = \[(.*?)\]\.join", _read("js/app.js"), re.S)
    assert m, "RO_WRITE не найден в app.js"
    return re.findall(r"'([^']+)'", m.group(1))


def test_ro_write_matches_css():
    css = _read("css/screens.css")
    # все правила, где селектор начинается с .ro (скрыть или погасить нажатие)
    ro_rules = " ".join(sel for sel, body in re.findall(r"([^{}]*\.ro\b[^{}]*)\{([^}]*)\}", css)
                        if "display: none" in body or "pointer-events: none" in body)
    missing = []
    for sel in _ro_write():
        acts = re.findall(r'data-act\^?="([^"]+)"', sel)
        key = f'data-act="{acts[0]}"' if acts and "^=" not in sel else (f'data-act^="{acts[0]}"' if acts else sel)
        if key not in ro_rules:
            missing.append(sel)
    assert not missing, f"кнопки записи без правила .ro в screens.css: {missing}"


def test_ro_closed_screens_exist():
    app = _read("js/app.js")
    closed = re.search(r"RO_CLOSED = new Set\(\[(.*?)\]\)", app).group(1)
    for name in re.findall(r'"([a-z]+)"', closed):
        assert re.search(rf"\b{name}: \(\) => import\(", app), f"нет экрана {name} в SCREENS"


def _hex(c: str) -> tuple[float, float, float]:
    c = c.lstrip("#")
    return tuple(int(c[i:i + 2], 16) / 255 for i in (0, 2, 4))


def _lum(c: str) -> float:
    ch = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in _hex(c)]
    return 0.2126 * ch[0] + 0.7152 * ch[1] + 0.0722 * ch[2]


def _ratio(a: str, b: str) -> float:
    la, lb = sorted((_lum(a), _lum(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def _tokens(block: str) -> dict[str, str]:
    return dict(re.findall(r"--([a-z0-9-]+):\s*(#[0-9A-Fa-f]{6})\b", block))


def test_contrast_tokens_aa():
    css = _read("css/app.css")
    light = _tokens(re.search(r":root \{(.*?)\n\}", css, re.S).group(1))
    dark = _tokens(re.search(r':root\[data-theme="dark"\] \{(.*?)\n\}', css, re.S).group(1))
    auto = _tokens(re.search(r"@media \(prefers-color-scheme: dark\) \{(.*?)\n\}", css, re.S).group(1))
    for name, t in (("светлая", light), ("тёмная", dark), ("тёмная (системная)", auto)):
        for fg in ("text-3", "accent", "pos", "neg", "warn"):
            for bg in ("surface", "surface-2"):
                r = _ratio(t[fg], t[bg])
                assert r >= 4.5, f"{name}: --{fg} на --{bg} {r:.2f}:1"
        for k in ("accent", "pos", "neg", "warn"):
            r = _ratio(t[f"on-{k}"], t[k])
            assert r >= 4.5, f"{name}: --on-{k} на --{k} {r:.2f}:1"


def test_tg_safe_area_vars():
    css = _read("css/app.css")
    for side in ("top", "bottom"):
        line = re.search(rf"--safe-{side[0]}:([^;]+);", css).group(1)
        assert f"env(safe-area-inset-{side}" in line
        assert f"--tg-safe-area-inset-{side}" in line and f"--tg-content-safe-area-inset-{side}" in line
    tg = _read("js/tg.js")
    assert "safeAreaChanged" in tg and "contentSafeAreaChanged" in tg
