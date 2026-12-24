#!/usr/bin/env python3
"""capturas_ui05.py — capturas reales de la pantalla de Proyectos (UI-05 del Plan Maestro v10) en 6 idiomas × tema claro/oscuro.

Levanta la app REAL (uvicorn + frontend/dist) con el Ollama falso de tests/e2e, siembra un proyecto por API y lo recorre con Chromium
(Playwright). Una pila nueva por idioma, sin tocar tus datos (todo en una carpeta temporal). Escribe PNG + README.md en docs/screenshots/ui05/.

Requisitos: frontend/dist compilado (`cd frontend && npm run build`), playwright con Chromium y Pillow (opcional).
  PYTHONPATH=/ruta/a/playwright python scripts/qa/capturas_ui05.py [--out DIR] [--langs es,en,de,zh,fr,ca] [--themes dark,light]

Limitaciones (también en el README generado): es Chromium sobre Linux, no WKWebView de macOS ni Windows; las tipografías y el suavizado
son los del equipo que ejecuta el script; la sección «Ejecuciones» se captura en su estado vacío (no hay un modelo real que lance trabajos).
"""
from __future__ import annotations

import argparse
import base64
import http.client
import json
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "e2e"))
LANGS = ["es", "en", "de", "zh", "fr", "ca"]
THEMES = ["dark", "light"]
VIEWPORT = {"width": 1280, "height": 800}
NARROW = {"width": 700, "height": 900}
FREEZE_CSS = "*,*::before,*::after{animation:none!important;transition:none!important;caret-color:transparent!important;scroll-behavior:auto!important}"

# (id, descripción de lo que se ve, ¿solo en inglés?)
SCREENS = [
    ("01-lista-vacia", "Lista de Proyectos sin ningún proyecto: estado vacío que explica para qué sirve y qué hacer", False),
    ("02-lista", "Lista con dos proyectos (tarjetas con descripción y nº de conversaciones)", False),
    ("03-proyecto-vacio", "Proyecto recién creado: cabecera con resumen en cero, vacíos útiles por sección y la primera sección sugerida", False),
    ("04-proyecto-completo", "Proyecto con datos: cabecera, resumen, conversaciones recientes, ejecuciones e inspector con Instrucciones abiertas", False),
    ("05-proyecto-archivos", "El mismo proyecto con la sección Contexto (archivos) abierta", False),
    ("06-proyecto-estrecho", "Proyecto en ventana estrecha (700 px): el inspector pasa debajo, sin desbordamiento horizontal", True),
]

TEXTOS = {
    "es": ("Informe trimestral", "Cierre del T3 con ventas y gastos", "Responde siempre en español y con cifras en euros.", "El cliente prefiere resúmenes de cinco líneas.", "ventas.txt", "T1;120\nT2;150\nT3;90\n", "Resume las ventas del trimestre"),
    "en": ("Quarterly report", "Q3 close with sales and expenses", "Always answer in English and show figures in euros.", "The client prefers five-line summaries.", "sales.txt", "Q1;120\nQ2;150\nQ3;90\n", "Summarise this quarter's sales"),
    "de": ("Quartalsbericht", "Q3-Abschluss mit Umsatz und Ausgaben", "Antworte immer auf Deutsch und nenne Beträge in Euro.", "Der Kunde bevorzugt Zusammenfassungen in fünf Zeilen.", "umsatz.txt", "Q1;120\nQ2;150\nQ3;90\n", "Fasse den Umsatz des Quartals zusammen"),
    "zh": ("季度报告", "第三季度结算：销售与支出", "始终用中文回答，金额以欧元显示。", "客户偏好五行以内的摘要。", "销售.txt", "Q1;120\nQ2;150\nQ3;90\n", "总结本季度的销售情况"),
    "fr": ("Rapport trimestriel", "Clôture du T3 : ventes et dépenses", "Réponds toujours en français et affiche les montants en euros.", "Le client préfère des résumés de cinq lignes.", "ventes.txt", "T1;120\nT2;150\nT3;90\n", "Résume les ventes du trimestre"),
    "ca": ("Informe trimestral", "Tancament del T3 amb vendes i despeses", "Respon sempre en català i amb xifres en euros.", "El client prefereix resums de cinc línies.", "vendes.txt", "T1;120\nT2;150\nT3;90\n", "Resumeix les vendes del trimestre"),
}
VACIO = {"es": "Proyecto nuevo", "en": "New project", "de": "Neues Projekt", "zh": "新项目", "fr": "Nouveau projet", "ca": "Projecte nou"}


class Api:
    """Cliente mínimo de la app local (http.client: solo http a 127.0.0.1, sin esquemas arbitrarios)."""

    def __init__(self, port: int):
        self.port = port
        _, html = self._raw("GET", "/", None, {})
        m = re.search(r'andromeda-token[^>]*content="([^"]+)"', html.decode("utf-8", "replace"))
        self.h = {"Content-Type": "application/json", **({"X-Andromeda-Token": m.group(1)} if m else {})}

    def _raw(self, method: str, path: str, body: bytes | None, headers: dict) -> tuple[int, bytes]:
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        try:
            c.request(method, path, body=body, headers=headers)
            r = c.getresponse()
            return r.status, r.read()
        finally:
            c.close()

    def call(self, method: str, path: str, body: dict | None = None) -> dict:
        status, data = self._raw(method, path, None if body is None else json.dumps(body).encode(), self.h)
        if status >= 400:
            raise RuntimeError(f"{method} {path} → HTTP {status}: {data[:200]!r}")
        return json.loads(data or b"{}")


def lang_text(lang: str, key: str) -> str:
    """Texto traducido de la interfaz leído de frontend/src/i18n (para localizar botones sin depender del idioma)."""
    src = (ROOT / "frontend" / "src" / "i18n" / f"{lang}.js").read_text(encoding="utf-8")
    m = re.search(r"^\s*'" + re.escape(key) + r"':\s*(['\"])(.*)\1,", src, re.M)
    return m.group(2) if m else key


FULL_COLOR = False       # --full-color: PNG sin reducir (≈ 500 KB cada una en vez de ≈ 130 KB)


def shot(pg, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    pg.evaluate("document.fonts.ready")
    pg.wait_for_timeout(350)
    pg.screenshot(path=str(path), animations="disabled", caret="hide")
    if FULL_COLOR:
        return
    try:                                                   # paleta de 256 colores con tramado: el repo no carga con 30 MB de capturas
        from PIL import Image
        Image.open(path).convert("RGB").quantize(256, dither=Image.Dither.FLOYDSTEINBERG).save(path, "PNG", optimize=True)
    except ImportError:
        pass


def new_page(browser, lang: str, theme: str, viewport: dict):
    ctx = browser.new_context(viewport=viewport, device_scale_factor=1, reduced_motion="reduce", locale={"zh": "zh-CN"}.get(lang, lang), timezone_id="UTC")
    ctx.add_init_script(f"localStorage.setItem('andromeda_lang', JSON.stringify('{lang}')); localStorage.setItem('andromeda_theme', JSON.stringify('{theme}'));")
    pg = ctx.new_page()
    return ctx, pg


def open_projects(pg, port: int) -> None:
    pg.goto(f"http://127.0.0.1:{port}/")
    pg.wait_for_selector("textarea", timeout=30000)
    pg.add_style_tag(content=FREEZE_CSS)
    pg.evaluate("() => window.dispatchEvent(new CustomEvent('andromeda:go-tab', { detail: 'projects' }))")
    pg.wait_for_selector(".mac-page", timeout=15000)


def overflow_ok(pg) -> bool:
    return bool(pg.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1"))


def run_lang(browser, lang: str, themes: list[str], out: Path, tmp_root: Path, done: list[dict]) -> list[str]:
    from harness import stack
    problems: list[str] = []
    name, desc, instr, mem, fname, fcontent, prompt = TEXTOS[lang]
    (tmp_root / lang).mkdir(parents=True, exist_ok=True)
    with stack(tmp_root / lang, fake_ollama=True) as (port, _ws):
        api = Api(port)

        def add(screen: str, theme: str, vp: dict) -> None:
            done.append({"file": f"{lang}/{theme}/{screen}.png", "screen": screen, "lang": lang, "theme": theme, "viewport": f"{vp['width']}×{vp['height']}"})

        # 01 · sin proyectos
        for theme in themes:
            ctx, pg = new_page(browser, lang, theme, VIEWPORT)
            open_projects(pg, port)
            pg.wait_for_selector(".mac-empty", timeout=10000)
            shot(pg, out / lang / theme / "01-lista-vacia.png")
            add("01-lista-vacia", theme, VIEWPORT)
            ctx.close()
        # siembra por API (independiente del idioma de la interfaz)
        a = api.call("POST", "/api/projects", {"id": f"ui05-{lang}", "name": name, "description": desc})
        vacio = api.call("POST", "/api/projects", {"id": f"ui05-{lang}-vacio", "name": VACIO[lang], "description": ""})
        api.call("PUT", f"/api/projects/{a['id']}", {"revision": a["revision"], "changes": {"instructions": instr}})
        api.call("PUT", f"/api/projects/{a['id']}/memory", {"memory": mem})
        api.call("POST", f"/api/projects/{a['id']}/files", {"files": [{"path": fname, "content_b64": base64.b64encode(fcontent.encode()).decode()}]})
        first = True
        for theme in themes:
            ctx, pg = new_page(browser, lang, theme, VIEWPORT)
            open_projects(pg, port)
            pg.wait_for_selector(".proj-card", timeout=10000)
            shot(pg, out / lang / theme / "02-lista.png")
            add("02-lista", theme, VIEWPORT)
            pg.locator(".proj-card").filter(has_text=VACIO[lang]).first.click()
            pg.wait_for_selector(".pj-title", timeout=10000)
            shot(pg, out / lang / theme / "03-proyecto-vacio.png")
            add("03-proyecto-vacio", theme, VIEWPORT)
            pg.locator(".mac-btn.back").click()
            pg.locator(".proj-card").filter(has_text=name).first.click()
            pg.wait_for_selector(".pj-title", timeout=10000)
            if first:                                           # una conversación REAL en el proyecto (Ollama falso), una sola vez por idioma
                pg.locator(".pj-compose textarea").fill(prompt)
                pg.keyboard.press("Enter")                      # abre el chat con el texto ya escrito; se envía desde allí
                pg.wait_for_function("(t) => [...document.querySelectorAll('textarea')].some(x => x.value === t)", arg=prompt, timeout=15000)
                pg.locator("textarea").first.click()
                pg.keyboard.press("Enter")
                pg.get_by_text("Listo: he creado informe.md con el resumen.").wait_for(timeout=30000)
                pg.evaluate("() => window.dispatchEvent(new CustomEvent('andromeda:go-tab', { detail: 'projects' }))")
                pg.wait_for_selector(".proj-card", timeout=10000)
                pg.locator(".proj-card").filter(has_text=name).first.click()
                pg.wait_for_selector(".pj-title", timeout=10000)
                first = False
            if not pg.locator(".pj-rec").count():
                problems.append(f"{lang}/{theme}: el proyecto no muestra la conversación reciente")
            pg.locator('[data-section=instr] .pj-row-h').click()
            pg.wait_for_timeout(300)
            shot(pg, out / lang / theme / "04-proyecto-completo.png")
            add("04-proyecto-completo", theme, VIEWPORT)
            pg.locator('[data-section=ctx] .pj-row-h').click()
            pg.wait_for_selector(".pj-file", timeout=10000)
            shot(pg, out / lang / theme / "05-proyecto-archivos.png")
            add("05-proyecto-archivos", theme, VIEWPORT)
            if not overflow_ok(pg):
                problems.append(f"{lang}/{theme}: desbordamiento horizontal a {VIEWPORT['width']} px")
            ctx.close()
            if lang == "en":                                      # ventana estrecha: solo en inglés (la maquetación no depende del idioma)
                ctx, pg = new_page(browser, lang, theme, NARROW)
                open_projects(pg, port)
                pg.wait_for_selector(".proj-card", timeout=10000)
                pg.locator(".proj-card").filter(has_text=name).first.click()
                pg.wait_for_selector(".pj-title", timeout=10000)
                pg.locator('[data-section=instr] .pj-row-h').click()
                pg.wait_for_timeout(300)
                if not overflow_ok(pg):
                    problems.append(f"{lang}/{theme}: desbordamiento horizontal a {NARROW['width']} px")
                shot(pg, out / lang / theme / "06-proyecto-estrecho.png")
                add("06-proyecto-estrecho", theme, NARROW)
                ctx.close()
    return problems


def write_readme(out: Path, done: list[dict], problems: list[str]) -> None:
    desc = {s[0]: s[1] for s in SCREENS}
    nombres = {"es": "español", "en": "inglés", "de": "alemán", "zh": "chino", "fr": "francés", "ca": "catalán"}
    L = ["# Capturas de UI-05 — Proyectos rediseñado", "",
         "Generadas por `scripts/qa/capturas_ui05.py` desde la app real (backend + `frontend/dist`) con el Ollama falso de `tests/e2e`; "
         "no son maquetas. Para regenerarlas: `cd frontend && npm run build`, y luego "
         "`PYTHONPATH=<ruta a playwright> python scripts/qa/capturas_ui05.py`.", "",
         "## Límites (leer antes de dar por buena una captura)", "",
         "- Chromium sobre un contenedor Linux: no se ha visto en WKWebView (macOS), Windows ni en otros navegadores; tipografías y suavizado son los del equipo que genera.",
         "- Animaciones congeladas y movimiento reducido para que las capturas sean estables. Los PNG van reducidos a 256 colores con tramado (≈ 130 KB cada uno); `--full-color` los deja sin reducir.",
         "- La sección **Ejecuciones** aparece en su estado vacío: no hay un modelo real que lance trabajos largos.",
         "- Los datos (nombre, instrucciones, memoria, archivo) son de ejemplo, sembrados por API; la conversación reciente es real pero con respuesta del Ollama falso.",
         "- La ventana estrecha se captura solo en inglés (la maquetación no depende del idioma).",
         "- La aprobación visual final es de una persona: esto es evidencia, no una revisión.", "",
         f"Capturas: **{len(done)}** · idiomas: {', '.join(nombres[x] for x in LANGS if any(d['lang'] == x for d in done))} · "
         f"temas: {', '.join(sorted({d['theme'] for d in done}))}.", ""]
    if problems:
        L += ["## Problemas detectados por el script", ""] + [f"- {p}" for p in problems] + [""]
    L += ["## Pantallas", "", "| Id | Qué se ve |", "|---|---|"] + [f"| `{k}` | {v} |" for k, v in desc.items()] + [""]
    L += ["## Archivos", "", "Ruta: `<idioma>/<tema>/<pantalla>.png`.", "", "| Archivo | Pantalla | Idioma | Tema | Ventana |", "|---|---|---|---|---|"]
    for d in sorted(done, key=lambda x: (x["lang"], x["theme"], x["screen"])):
        L.append(f"| [`{d['file']}`]({d['file']}) | {d['screen']} | {d['lang']} | {d['theme']} | {d['viewport']} |")
    (out / "README.md").write_text("\n".join(L) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", default=str(ROOT / "docs" / "screenshots" / "ui05"))
    ap.add_argument("--langs", default=",".join(LANGS))
    ap.add_argument("--themes", default=",".join(THEMES))
    ap.add_argument("--full-color", action="store_true", help="no reducir los PNG a 256 colores")
    a = ap.parse_args(argv)
    global FULL_COLOR
    FULL_COLOR = a.full_color
    langs = [x for x in a.langs.split(",") if x in LANGS]
    themes = [x for x in a.themes.split(",") if x in THEMES]
    if not (ROOT / "frontend" / "dist" / "index.html").exists():
        print("falta frontend/dist: ejecuta `npm run build` en frontend/", file=sys.stderr)
        return 2
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("falta playwright (usa PYTHONPATH o `pip install playwright && playwright install chromium`)", file=sys.stderr)
        return 2
    out = Path(a.out)
    done: list[dict] = []
    problems: list[str] = []
    with tempfile.TemporaryDirectory(prefix="ui05-") as tmp, sync_playwright() as p:
        browser = p.chromium.launch()
        for lang in langs:
            print("·", lang, flush=True)
            problems += run_lang(browser, lang, themes, out, Path(tmp), done)
        browser.close()
    write_readme(out, done, problems)
    print(f"{len(done)} capturas en {out}" + (f" · {len(problems)} problema(s)" if problems else ""))
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
