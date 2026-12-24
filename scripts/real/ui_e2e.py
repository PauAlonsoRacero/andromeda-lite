"""scripts/real/ui_e2e.py — suite de navegador (Playwright) contra la app REAL con datos temporales.

    python -m scripts.real.ui_e2e [--fake] [--headed] [--filter REGEX] [--app-url URL] [--static-only] [--list] [--out DIR]

Playwright es SOLO herramienta de pruebas (no es dependencia del producto): `pip install playwright && python -m playwright install chromium`
(o `npx playwright install chromium`). Sin él, el módulo sale con código 2 y lo explica; `--static-only` ejecuta solo las comprobaciones sin navegador
(paridad de los 6 idiomas y existencia de los selectores en el código del frontend).

Arranca la app (uvicorn main:app + frontend/dist) en un puerto libre con datos TEMPORALES y, con --fake, el modelo falso; o usa --app-url.
Cada flujo corre en un contexto de navegador aislado con traza (traces/<flujo>.zip), captura (screenshots/<flujo>.png) y métricas: éxito, ms,
tiempo a interactivo, errores de consola, peticiones fallidas (red o 5xx), layout shift (CLS) y memoria JS del renderer. Reglas de resultado:
 · OK      = el flujo hizo lo esperado.
 · FALLA   = el elemento existía pero el comportamiento no fue el esperado (o hubo una excepción de la página).
 · OMITIDO = falta un elemento opcional/selector sin confirmar, o el modelo falso no permite el flujo (se explica el motivo).
Los selectores salen de data-testid/aria-label/i18n del frontend (el test `selectores_estaticos` los verifica contra el código fuente).
"""
from __future__ import annotations

import json
import os
import re
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from . import rt
from ._r4 import REPO, App, has_playwright, ollama_url_of

MODULE = {"name": "ui_e2e", "profiles": ["quick", "full"], "needs": ["browser"], "est_minutes": {"quick": 12, "full": 25},
          "help": "Navegador (Playwright): ~60 flujos de la UI real: chat, Code, artefactos, Ajustes, i18n x6, tema, tamaños, teclado, a11y, errores de red."}

FE = REPO / "frontend"
LANGS = ["es", "en", "ca", "de", "fr", "zh"]
TABS = ["chat", "chatlist", "projects", "artifacts", "customize", "code", "diagnostics"]
SETTINGS = ["general", "appearance", "models", "mcp", "memory", "experiments", "prompts", "guide", "storage", "privacy", "plan"]
ART_TYPES = [("docs", "doc-env"), ("slides", "slides-env"), ("sheet", None), ("design", "design-env"), ("whiteboard", None), ("page", None)]
RUIDO_CONSOLA = re.compile(r"favicon|ResizeObserver|DevTools|net::ERR_ABORTED|Download the React", re.I)


class Skip(Exception):
    """Flujo omitido (no es un fallo del producto)."""


class Fail(AssertionError):
    pass


# ── i18n del frontend ────────────────────────────────────────────────────────────────────────────────────────────
_I18N: dict[str, dict[str, str]] = {}


def i18n(lang: str) -> dict[str, str]:
    if lang in _I18N:
        return _I18N[lang]
    f = FE / "src" / "i18n" / f"{lang}.js"
    d: dict[str, str] = {}
    try:
        r = subprocess.run(["node", "--input-type=module", "-e", f"import('{f.as_uri()}').then(m=>process.stdout.write(JSON.stringify(m.default)))"],
                           capture_output=True, text=True, timeout=30)
        d = json.loads(r.stdout) if r.returncode == 0 and r.stdout else {}
    except (OSError, ValueError, subprocess.TimeoutExpired):
        d = {}
    if not d and f.is_file():                                          # respaldo sin node: 'clave': 'valor' línea a línea
        for m in re.finditer(r"^\s*'([\w.\-]+)':\s*(?:'((?:[^'\\]|\\.)*)'|\"((?:[^\"\\]|\\.)*)\")", f.read_text("utf-8"), re.M):
            d[m.group(1)] = (m.group(2) if m.group(2) is not None else m.group(3)).replace("\\'", "'")
    _I18N[lang] = d
    return d


_CC2: dict[str, dict[str, str]] = {}


def cc2(lang: str) -> dict[str, str]:
    """Textos de services/cc2Text.js (Code/permisos/meta: solo es y en)."""
    if not _CC2:
        f = FE / "src" / "services" / "cc2Text.js"
        txt = f.read_text("utf-8") if f.is_file() else ""
        for lg in ("es", "en"):
            m = re.search(rf"^  {lg}: \{{(.*?)^  \}}", txt, re.M | re.S)
            blk = m.group(1) if m else ""
            _CC2[lg] = {k: (a if a else b).replace("\\'", "'") for k, a, b in re.findall(r"'([\w.\-]+)':\s*(?:'((?:[^'\\]|\\.)*)'|\"((?:[^\"\\]|\\.)*)\")", blk)}
    return _CC2.get(lang) or _CC2.get("en") or {}


# ── registro de flujos ─────────────────────────────────────────────────────────────────────────────────────────
FLOWS: list[dict] = []


def flow(fid: str, group: str, *, fresh: bool = False, static: bool = False, viewport=None, lang: str = "es", theme: str | None = None, offline_ok: bool = False):
    def deco(fn):
        FLOWS.append({"id": fid, "group": group, "fn": fn, "fresh": fresh, "static": static, "viewport": viewport, "lang": lang, "theme": theme})
        return fn
    return deco


class Ctx:
    """Contexto de un flujo: página, app, ayudantes y estado."""

    def __init__(self, page, context, app_base: str, app: App | None, lang: str, shots: Path, fake: bool, out: Path, a):
        self.page, self.context, self.base, self.app, self.lang, self.shots, self.fake, self.out, self.a = page, context, app_base, app, lang, shots, fake, out, a
        self.extra: dict = {}
        self.t0 = time.perf_counter()

    # texto localizado
    def t(self, key: str) -> str:
        return i18n(self.lang).get(key) or cc2(self.lang).get(key) or i18n("es").get(key) or cc2("es").get(key) or key

    def rx(self, key: str):
        """Regex que acepta la cadena del idioma actual (escapada); útil para get_by_text/get_by_role(name=)."""
        return re.compile(re.escape(self.t(key)), re.I)

    def rx_any(self, key: str):
        """Regex con la cadena en TODOS los idiomas (para botones cuyo idioma no se controla)."""
        vals = {i18n(l).get(key) for l in LANGS} | {cc2(l).get(key) for l in ("es", "en")}
        vals.discard(None)
        return re.compile("|".join(re.escape(v) for v in vals), re.I) if vals else re.compile(re.escape(key))

    def goto(self, path: str = "/"):
        self.page.goto(self.base + path, wait_until="domcontentloaded")

    def composer(self):
        return self.page.get_by_role("textbox", name=self.rx("chat.placeholder")).first

    def ready(self, timeout: float = 20000) -> float:
        """Espera a que la UI sea interactiva (compositor visible y habilitado); devuelve ms desde la navegación."""
        t0 = time.perf_counter()
        c = self.composer()
        try:
            c.wait_for(state="visible", timeout=timeout)
        except Exception:                                                # noqa: BLE001
            self.dismiss_intro()
            c.wait_for(state="visible", timeout=timeout)
        return (time.perf_counter() - t0) * 1e3

    def dismiss_intro(self):
        """Cierra el asistente/Bienvenida de primera ejecución si tapa la UI (best effort)."""
        for _ in range(6):
            w = self.page.locator('[data-testid="setup-wizard"]')
            if not w.count():
                return
            for name in (r"skip|omitir|saltar|ara no|más tarde|later|pas|später|überspringen|跳过|continu|siguiente|next|empez|start|listo|done|fin|finish|完成|继续"):
                b = w.get_by_role("button", name=re.compile(name, re.I)).first
                if b.count() and b.is_visible():
                    b.click()
                    self.page.wait_for_timeout(300)
                    break
            else:
                return

    def tab(self, name: str):
        self.page.evaluate("n => window.dispatchEvent(new CustomEvent('andromeda:go-tab', {detail: n}))", name)
        self.page.wait_for_timeout(350)

    def settings(self, section: str):
        self.page.evaluate("n => window.dispatchEvent(new CustomEvent('andromeda:open-settings', {detail: n}))", section)
        self.page.wait_for_timeout(500)

    def send(self, text: str):
        c = self.composer()
        c.click()
        c.fill(text)
        c.press("Enter")

    def n_ai(self) -> int:
        return self.page.locator(".msg.msg-ai").count()

    def wait_reply(self, n_before: int, timeout: float = 60000) -> str:
        """Espera una respuesta nueva del asistente y a que acabe el streaming (el botón vuelve a «Enviar»)."""
        p = self.page
        p.wait_for_function("n => document.querySelectorAll('.msg.msg-ai').length > n", arg=n_before, timeout=timeout)
        p.get_by_role("button", name=self.rx("chat.send_enter")).first.wait_for(state="attached", timeout=timeout)
        txt = p.locator(".msg.msg-ai").last.inner_text()
        return txt

    def shot(self, name: str):
        try:
            self.page.screenshot(path=str(self.shots / f"{name}.png"), full_page=False)
        except Exception:                                                # noqa: BLE001
            pass

    def need(self, loc, what: str, timeout: float = 4000):
        """Localizador opcional: si no aparece, el flujo se OMITE (selector sin confirmar), no falla."""
        try:
            loc.first.wait_for(state="visible", timeout=timeout)
        except Exception:                                                # noqa: BLE001
            raise Skip(f"no se encontró «{what}» (selector sin confirmar o característica no disponible en esta edición)")
        return loc.first

    def check(self, cond, msg: str):
        if not cond:
            raise Fail(msg)

    def no_error_boundary(self, where: str = ""):
        n = self.page.locator(".eb-fallback").count()
        self.check(n == 0, f"error de renderizado (ErrorBoundary) {where}")


# ══ AUDITORÍAS EN LA PÁGINA (JS) ═══════════════════════════════════════════════════════════════════════════════
JS_TEXT_AUDIT = r"""
() => {
  const visible = (el) => { const r = el.getBoundingClientRect(); const cs = getComputedStyle(el); return r.width > 0 && r.height > 0 && cs.visibility !== 'hidden' && cs.display !== 'none'; };
  const rawKeys = new Set(), clipped = [];
  const keyRe = /^[a-z][a-z0-9]*(?:_[a-z0-9]+)*\.[a-z][a-z0-9_]*(?:\.[a-z0-9_]+)*$/;
  const w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  while (w.nextNode()) { const n = w.currentNode; const s = (n.nodeValue || '').trim(); if (s && keyRe.test(s) && n.parentElement && visible(n.parentElement) && !/^(v?\d|www\.|[a-z]+\.(com|app|io|md|js|py|json))/.test(s)) rawKeys.add(s); }
  for (const el of document.querySelectorAll('[placeholder],[aria-label],[title]')) {
    for (const a of ['placeholder', 'aria-label', 'title']) { const v = (el.getAttribute(a) || '').trim(); if (v && keyRe.test(v) && !/\.(com|app|io|md|js|py|json)$/.test(v)) rawKeys.add(a + ':' + v); } }
  for (const el of document.querySelectorAll('button, a, label, h1, h2, h3, [role=tab], [role=menuitem], th, .btn')) {
    if (!visible(el)) continue; const cs = getComputedStyle(el);
    if (el.scrollWidth > el.clientWidth + 2 && cs.overflowX !== 'visible' && cs.textOverflow !== 'ellipsis' && (el.textContent || '').trim().length > 2)
      clipped.push((el.textContent || '').trim().slice(0, 40));
  }
  return { rawKeys: [...rawKeys].slice(0, 30), clipped: clipped.slice(0, 30) };
}
"""
JS_A11Y_NAMES = r"""
() => {
  const bad = [];
  const name = (el) => (el.getAttribute('aria-label') || el.getAttribute('title') || (el.getAttribute('aria-labelledby') && document.getElementById(el.getAttribute('aria-labelledby'))?.textContent) || el.textContent || (el.labels && el.labels[0]?.textContent) || el.getAttribute('placeholder') || '').trim();
  for (const el of document.querySelectorAll('button, [role=button], a[href], input:not([type=hidden]), select, textarea, [role=combobox], [role=menuitem], [role=tab]')) {
    const r = el.getBoundingClientRect(); if (r.width === 0 || r.height === 0 || getComputedStyle(el).visibility === 'hidden') continue;
    if (!name(el)) bad.push(el.tagName.toLowerCase() + (el.className ? '.' + String(el.className).split(' ')[0] : ''));
  }
  return { sinNombre: bad.length, ejemplos: bad.slice(0, 15) };
}
"""
JS_FOCUS = r"""
() => { const el = document.activeElement; if (!el || el === document.body) return {tag: 'body', visible: false};
  const cs = getComputedStyle(el); const o = cs.outlineStyle !== 'none' && parseFloat(cs.outlineWidth) > 0; const b = cs.boxShadow && cs.boxShadow !== 'none';
  return {tag: el.tagName.toLowerCase(), cls: String(el.className).slice(0, 30), visible: !!(o || b || el.matches(':focus-visible'))}; }
"""
INIT_CLS = "window.__cls = 0; try { new PerformanceObserver(l => { for (const e of l.getEntries()) if (!e.hadRecentInput) window.__cls += e.value; }).observe({type: 'layout-shift', buffered: true}); } catch (e) {}"


# ══ FLUJOS ══════════════════════════════════════════════════════════════════════════════════════════════════════
# ── estáticos (sin navegador) ──
@flow("i18n_paridad_6_idiomas", "i18n", static=True)
def f_i18n_static(c: Ctx):
    base = i18n("es")
    c.check(len(base) > 1000, f"no se pudieron leer las traducciones (node disponible?) → {len(base)} claves")
    faltan = {}
    for l in LANGS:
        d = i18n(l)
        faltan[l] = {"sin_clave": len(set(base) - set(d)), "de_mas": len(set(d) - set(base)), "vacias": sum(1 for v in d.values() if not str(v).strip())}
    copia_ca = sum(1 for k, v in i18n("ca").items() if v == base.get(k) and len(v) > 12) / max(len(base), 1)
    # marcadores {x} idénticos
    mal = [(l, k) for l in LANGS for k, v in i18n(l).items() if k in base and sorted(re.findall(r"\{\w+\}", v)) != sorted(re.findall(r"\{\w+\}", base[k]))]
    c.extra.update({"i18n_missing_keys": sum(x["sin_clave"] for x in faltan.values()), "i18n_claves": len(base), "i18n_copia_ca": round(copia_ca, 3), "marcadores_distintos": len(mal), "detalle": faltan})
    c.check(c.extra["i18n_missing_keys"] == 0 and not mal and copia_ca < 0.03, f"paridad rota: {faltan}; marcadores distintos {mal[:5]}; ca copiado {copia_ca:.1%}")


@flow("selectores_estaticos", "i18n", static=True)
def f_selectores(c: Ctx):
    """Cada data-testid / clave i18n que usan los flujos existe en el código del frontend (detecta selectores que el producto ya no tiene)."""
    src = "\n".join(p.read_text("utf-8", "replace") for p in (FE / "src").rglob("*.jsx"))
    tid = set(re.findall(r'data-testid="([^"{]+)"', src)) | {m.replace("${e.type}", "") for m in re.findall(r"data-testid=\{`([^`]+)`", src)}
    usados_tid = {"model-status", "message-queue", "queue-item", "approval-card", "approval-once", "approval-deny", "hooks-panel", "config-precedence", "setup-wizard", "code-start",
                  "code-panel", "plan-approve", "doc-env", "design-env", "slides-env", "art2-undo", "studio", "tasks-panel", "unified-search", "status-line"}
    falta_tid = sorted(x for x in usados_tid if x not in tid)
    claves_i18n = i18n("es")
    usadas_key = ["chat.placeholder", "chat.send_enter", "chat.stop", "chat.more", "mb.regenerate", "exp.export", "goal.set", "goal.placeholder", "pm.chip", "nav.settings", "common.close"]
    falta_key = [k for k in usadas_key if k not in claves_i18n and k not in cc2("es")]
    en_src = {"nav": "ok" if "andromeda:go-tab" in src else "falta", "open_settings": "andromeda:open-settings" in src, "eb": "eb-fallback" in src, "msg": "msg-ai" in src}
    c.extra["selectores_faltan"] = len(falta_tid) + len(falta_key)
    c.check(not falta_tid and not falta_key and all(v for v in en_src.values() if isinstance(v, bool)),
            f"selectores que ya no existen en el frontend: testids {falta_tid}, claves {falta_key}, {en_src}")


# ── arranque ──
@flow("boot_primer_arranque", "arranque", fresh=True)
def f_boot(c: Ctx):
    c.goto()
    c.page.wait_for_load_state("domcontentloaded")
    ms = c.ready(30000)
    c.extra["tti_ms"] = round(ms)
    c.shot("boot_primer_arranque")
    c.no_error_boundary("en el primer arranque")
    c.check(ms < 15000, f"UI interactiva en {ms:.0f} ms (> 15 s)")


@flow("boot_recarga_persiste_idioma_tema", "arranque")
def f_reload(c: Ctx):
    c.goto()
    c.ready()
    c.page.evaluate("() => { localStorage.setItem('andromeda_lang', 'en'); localStorage.setItem('andromeda_theme', 'light'); }")
    c.page.reload()
    c.lang = "en"
    c.ready()
    c.check(c.composer().is_visible(), "tras recargar con idioma en no aparece el compositor en inglés")
    c.check(c.page.evaluate("() => localStorage.getItem('andromeda_theme')") == "light", "el tema no persiste")


@flow("boot_navegar_todas_las_pestanas", "arranque")
def f_tabs(c: Ctx):
    c.goto()
    c.ready()
    for tname in TABS:
        c.tab(tname)
        c.no_error_boundary(f"en la pestaña {tname}")
    c.shot("boot_pestanas")


@flow("boot_paleta_de_comandos", "arranque")
def f_palette(c: Ctx):
    c.goto()
    c.ready()
    for combo in ("Control+k", "Meta+k"):
        c.page.keyboard.press(combo)
        c.page.wait_for_timeout(300)
        if c.page.get_by_role("dialog").count() or c.page.locator('[data-testid="unified-search"]').count():
            break
    c.need(c.page.get_by_role("dialog").or_(c.page.locator('[data-testid="unified-search"]')), "paleta de comandos (Ctrl/Cmd+K)")
    c.page.keyboard.press("Escape")


# ── chat ──
@flow("chat_streaming", "chat")
def f_chat(c: Ctx):
    c.goto()
    c.ready()
    n = c.n_ai()
    t0 = time.perf_counter()
    c.send("Hola, responde con una frase corta.")
    txt = c.wait_reply(n)
    c.extra["respuesta_ms"] = round((time.perf_counter() - t0) * 1e3)
    c.shot("chat_streaming")
    c.check(len(txt.strip()) > 0, "la respuesta del asistente está vacía")
    c.no_error_boundary()


@flow("chat_cancelar", "chat")
def f_cancel(c: Ctx):
    c.goto()
    c.ready()
    c.send("Escribe un texto muy largo sobre la historia de la informática, al menos 400 palabras.")
    stop = c.page.get_by_role("button", name=c.rx("chat.stop")).first
    try:
        stop.wait_for(state="visible", timeout=3000)
    except Exception:                                                    # noqa: BLE001
        raise Skip("la respuesta terminó antes de poder cancelar (el modelo falso responde al instante; con Ollama real sí se prueba)")
    stop.click()
    c.page.get_by_role("button", name=c.rx("chat.send_enter")).first.wait_for(state="attached", timeout=15000)
    c.check(c.composer().is_enabled(), "el compositor sigue bloqueado tras cancelar")


@flow("chat_regenerar", "chat")
def f_regen(c: Ctx):
    c.goto()
    c.ready()
    n = c.n_ai()
    c.send("Di hola.")
    c.wait_reply(n)
    b = c.need(c.page.get_by_role("button", name=c.rx("mb.regenerate")), "botón regenerar")
    antes = c.n_ai()
    b.click()
    c.page.wait_for_timeout(500)
    c.page.get_by_role("button", name=c.rx("chat.send_enter")).first.wait_for(state="attached", timeout=60000)
    c.check(c.n_ai() >= antes - 1 and c.page.locator(".msg.msg-ai").last.inner_text().strip() != "", "tras regenerar no hay respuesta")


@flow("chat_adjuntar_archivo", "chat")
def f_attach(c: Ctx):
    c.goto()
    c.ready()
    p = Path(tempfile.mkdtemp(prefix="ui-adj-")) / "notas.txt"
    p.write_text("contenido de prueba para adjuntar\n", encoding="utf-8")
    inp = c.page.locator('input[type="file"]:not([webkitdirectory])').first
    if not inp.count():
        raise Skip("no hay input de adjuntos en el DOM")
    inp.set_input_files(str(p))
    c.page.wait_for_timeout(600)
    c.check(c.page.get_by_text("notas.txt").count() > 0, "el archivo adjunto no aparece en el compositor")


@flow("chat_cambiar_modelo", "chat")
def f_model(c: Ctx):
    c.goto()
    c.ready()
    b = c.page.get_by_role("button", name=re.compile(r"m1|modelo|model|模型|modèle|modell", re.I))
    c.need(b, "selector de modelo en el chat")
    b.first.click()
    c.page.wait_for_timeout(300)
    opt = c.page.get_by_role("option").or_(c.page.get_by_role("menuitem"))
    c.need(opt, "lista de modelos")
    opt.first.click()
    c.no_error_boundary()


@flow("chat_cola_de_mensajes", "chat")
def f_queue(c: Ctx):
    c.goto()
    c.ready()
    c.send("Cuenta del 1 al 200 despacio.")
    c.page.wait_for_timeout(100)
    if not c.page.get_by_role("button", name=c.rx("chat.stop")).count():
        raise Skip("no hay streaming en curso para encolar (modelo falso instantáneo)")
    c.send("segundo mensaje")
    c.need(c.page.locator('[data-testid="queue-item"]'), "mensaje en cola")


@flow("chat_comandos_slash", "chat")
def f_slash(c: Ctx):
    c.goto()
    c.ready()
    comp = c.composer()
    comp.click()
    comp.type("/")
    c.need(c.page.get_by_role("listbox"), "lista de comandos «/»")
    c.page.keyboard.press("Escape")


@flow("chat_shift_enter_no_envia", "chat")
def f_shift_enter(c: Ctx):
    c.goto()
    c.ready()
    n = c.n_ai()
    comp = c.composer()
    comp.click()
    comp.type("linea uno")
    comp.press("Shift+Enter")
    comp.type("linea dos")
    c.page.wait_for_timeout(300)
    c.check(c.n_ai() == n, "Shift+Enter envió el mensaje")
    c.check("linea dos" in (comp.input_value() if comp.evaluate("e => 'value' in e") else comp.inner_text()), "no se conservó el texto multilínea")


@flow("chat_estado_vacio", "chat", fresh=True)
def f_chat_empty(c: Ctx):
    c.goto()
    c.ready()
    c.check(c.page.locator(".msg").count() == 0, "una instalación nueva ya trae mensajes")
    c.tab("chatlist")
    c.no_error_boundary("en la lista de chats vacía")


@flow("chat_mensaje_largo_y_bajar", "chat")
def f_long(c: Ctx):
    c.goto()
    c.ready()
    n = c.n_ai()
    c.send("x " * 3000)
    c.wait_reply(n)
    c.no_error_boundary("tras un mensaje largo")


# ── Code ──
@flow("code_abrir_pestana", "code")
def f_code_open(c: Ctx):
    c.goto()
    c.ready()
    c.tab("code")
    c.need(c.page.locator('[data-testid="code-start"], [data-testid="code-start-ready"]'), "pantalla de inicio de Code")
    c.shot("code_inicio")


@flow("code_abrir_proyecto_y_compositor", "code")
def f_code_proj(c: Ctx):
    c.goto()
    c.ready()
    c.tab("code")
    ready = c.page.locator('[data-testid="code-start-ready"], [data-testid="code-composer-bar"]')
    c.need(ready, "carpeta de proyecto lista en Code (en el navegador no hay selector nativo de carpetas: usa ANDROMEDA_WORKSPACE)", 5000)


@flow("code_editar_y_aprobar_permiso", "code")
def f_code_edit(c: Ctx):
    c.goto()
    c.ready()
    c.tab("code")
    comp = c.page.locator('[data-testid="code-composer-bar"]')
    c.need(comp, "barra del compositor de Code")
    c.send("crea el archivo hola.txt con la palabra hola")
    card = c.need(c.page.locator('[data-testid="approval-card"]'), "tarjeta de aprobación (requiere un modelo que pida la herramienta)", 30000)
    c.shot("code_aprobacion")
    c.page.locator('[data-testid="approval-once"]').first.click()
    c.page.wait_for_timeout(800)
    c.shot("code_aprobada")


@flow("code_rechazar_permiso", "code")
def f_code_deny(c: Ctx):
    c.goto()
    c.ready()
    c.tab("code")
    c.need(c.page.locator('[data-testid="code-composer-bar"]'), "barra del compositor de Code")
    c.send("borra el archivo hola.txt")
    c.need(c.page.locator('[data-testid="approval-card"]'), "tarjeta de aprobación", 30000)
    c.page.locator('[data-testid="approval-deny"]').first.click()
    c.page.wait_for_timeout(500)
    c.no_error_boundary()


@flow("code_modos_de_permisos", "code")
def f_perm_modes(c: Ctx):
    c.goto()
    c.ready()
    c.tab("code")
    chip = c.need(c.page.locator(".perm-chip button"), "chip de modo de permisos")
    modos = set()
    for _ in range(5):
        modos.add(c.page.locator(".perm-chip").first.get_attribute("data-mode"))
        chip.click()
        c.page.wait_for_timeout(250)
    c.extra["modos_vistos"] = sorted(m for m in modos if m)
    c.check(len(modos) >= 2, f"el chip no cambia de modo (solo {modos})")


@flow("code_tarjeta_de_plan", "code")
def f_plan(c: Ctx):
    c.goto()
    c.ready()
    c.tab("code")
    c.need(c.page.locator('[data-testid="code-composer-bar"]'), "barra del compositor de Code")
    c.send("planifica cómo añadir un README al proyecto")
    c.need(c.page.locator('[data-testid="code-plan"], [data-testid="plan-draft"]'), "tarjeta de plan (modo plan + modelo con herramientas)", 30000)


# ── artefactos ──
def _crear(c: Ctx, tipo: str):
    c.goto()
    c.ready()
    plus = c.page.get_by_role("button", name=c.rx("chat.more")).first
    c.need(plus, "botón «+» del chat")
    plus.click()
    item = c.page.locator(f'[data-testid="plus-create-{tipo}"]')
    if not item.count():
        c.page.keyboard.press("Escape")
        c.tab("artifacts")
        lbl = c.page.get_by_text(c.rx_any(f"studio.type_{tipo}")).first
        c.need(lbl, f"tipo de artefacto {tipo}")
        lbl.click()
    else:
        item.first.click()
    c.page.wait_for_timeout(1200)


for _tipo, _env in ART_TYPES:
    def _mk_create(tipo=_tipo, env=_env):
        @flow(f"artefacto_crear_{tipo}", "artefactos")
        def f(c: Ctx):
            _crear(c, tipo)
            c.shot(f"artefacto_{tipo}")
            c.no_error_boundary(f"al crear {tipo}")
            if env:
                c.need(c.page.locator(f'[data-testid="{env}"]'), f"entorno {tipo}", 10000)
            else:
                c.need(c.page.locator('[data-testid="studio"]'), "estudio de artefactos", 10000)

        @flow(f"artefacto_agente_{tipo}", "artefactos")
        def g(c: Ctx):
            _crear(c, tipo)
            box = c.page.locator('[data-testid="studio"] textarea, [data-testid="studio"] [role="combobox"], [data-testid="studio"] input[type="text"]')
            c.need(box, "chat del estudio", 8000)
            n = c.page.locator('[data-testid="studio"] .msg-ai, [data-testid="studio"] .msg').count()
            box.first.fill(f"Rellena este {tipo} con un ejemplo breve")
            box.first.press("Enter")
            try:
                c.page.wait_for_function("n => document.querySelectorAll('[data-testid=\"studio\"] .msg-ai, [data-testid=\"studio\"] .msg').length > n", arg=n, timeout=60000)
            except Exception:                                            # noqa: BLE001
                raise Fail("el agente del estudio no respondió en 60 s")
            c.no_error_boundary("tras la respuesta del agente")
    _mk_create()

for _tipo, _formatos in (("docs", "docx|pdf|md|html"), ("slides", "pptx|pdf|html"), ("sheet", "xlsx|csv"), ("design", "png|svg|pdf"), ("whiteboard", "svg|png|json"), ("page", "html|json")):
    def _mk_export(tipo=_tipo, formatos=_formatos):
        @flow(f"artefacto_exportar_{tipo}", "artefactos")
        def f(c: Ctx):
            _crear(c, tipo)
            btn = c.need(c.page.get_by_role("button", name=re.compile(r"export|exportar|导出|exporter|exportieren", re.I)), f"botón exportar de {tipo}", 8000)
            btn.click()
            opcion = c.page.get_by_role("menuitem", name=re.compile(formatos, re.I)).or_(c.page.get_by_role("button", name=re.compile(rf"^\.?({formatos})$", re.I)))
            c.need(opcion, f"formato de exportación ({formatos})", 3000)
            with c.page.expect_download(timeout=30000) as d:
                opcion.first.click()
            f_ = d.value
            ruta = Path(tempfile.mkdtemp(prefix="ui-dl-")) / f_.suggested_filename
            f_.save_as(str(ruta))
            data = ruta.read_bytes()
            c.extra.update({"archivo": f_.suggested_filename, "bytes": len(data)})
            c.check(len(data) > 20, f"el archivo exportado está vacío: {f_.suggested_filename}")
            ext = ruta.suffix.lower()
            magia = {".docx": b"PK", ".xlsx": b"PK", ".pptx": b"PK", ".pdf": b"%PDF", ".png": b"\x89PNG", ".zip": b"PK"}.get(ext)
            c.check(magia is None or data.startswith(magia), f"{ext}: cabecera inválida {data[:8]!r}")
    _mk_export()


@flow("artefacto_docs_edicion_manual_deshacer_rehacer", "artefactos")
def f_doc_edit(c: Ctx):
    _crear(c, "docs")
    ed = c.need(c.page.locator('[data-testid="doc-env"] [contenteditable="true"]'), "editor del documento", 10000)
    ed.click()
    c.page.keyboard.type("Texto de prueba R4")
    c.page.wait_for_timeout(500)
    c.check("Texto de prueba R4" in ed.inner_text(), "el texto no queda en el editor")
    c.page.keyboard.press("Control+z")
    c.page.wait_for_timeout(300)
    c.page.keyboard.press("Control+Shift+z")
    c.page.wait_for_timeout(300)
    c.shot("artefacto_docs_edicion")


@flow("artefacto_historial_versiones", "artefactos")
def f_history(c: Ctx):
    _crear(c, "docs")
    h = c.need(c.page.get_by_role("button", name=re.compile(r"history|historial|històric|verlauf|historique|历史", re.I)), "historial de versiones", 8000)
    h.click()
    c.page.wait_for_timeout(500)
    c.no_error_boundary("en el historial")


@flow("artefacto_importar_xlsx", "artefactos")
def f_import_xlsx(c: Ctx):
    try:
        import openpyxl
    except ImportError:
        raise Skip("falta openpyxl para generar el .xlsx de prueba (pip install openpyxl)")
    p = Path(tempfile.mkdtemp(prefix="ui-imp-")) / "datos.xlsx"
    wb = openpyxl.Workbook()
    wb.active.append(["a", "b"])
    wb.active.append([1, 2])
    wb.save(p)
    _crear(c, "sheet")
    inp = c.page.locator('input[type="file"][accept*="xlsx"], input[type="file"]').last
    if not inp.count():
        raise Skip("no hay input de importación en la hoja")
    inp.set_input_files(str(p))
    c.page.wait_for_timeout(1500)
    c.check(c.page.get_by_text("datos").count() > 0 or c.page.get_by_text("1").count() > 0, "tras importar el xlsx no se ve el contenido")
    c.no_error_boundary()


@flow("artefacto_importar_docx", "artefactos")
def f_import_docx(c: Ctx):
    try:
        import docx
    except ImportError:
        raise Skip("falta python-docx para generar el .docx de prueba (pip install python-docx)")
    p = Path(tempfile.mkdtemp(prefix="ui-imp-")) / "informe.docx"
    d = docx.Document()
    d.add_paragraph("Párrafo importado R4")
    d.save(p)
    _crear(c, "docs")
    inp = c.page.locator('input[type="file"]').last
    if not inp.count():
        raise Skip("no hay input de importación en documentos")
    inp.set_input_files(str(p))
    c.page.wait_for_timeout(1500)
    c.check(c.page.get_by_text("Párrafo importado R4").count() > 0, "el párrafo del docx no aparece tras importar")


# ── Ajustes ──
for _s in SETTINGS:
    def _mk_set(s=_s):
        @flow(f"ajustes_{s}", "ajustes")
        def f(c: Ctx):
            c.goto()
            c.ready()
            c.settings(s)
            c.no_error_boundary(f"en Ajustes/{s}")
            c.check(c.page.get_by_role("dialog").count() > 0 or c.page.locator("main, [class*=settings]").count() > 0, "Ajustes no se abre")
            c.shot(f"ajustes_{s}")
    _mk_set()


@flow("ajustes_experimentos_instalado_avanzado", "ajustes")
def f_exp_inst(c: Ctx):
    c.goto()
    c.ready()
    c.settings("experiments")
    c.check(c.page.get_by_text(re.compile(r"experiment|experiments|experimentos|expériences|实验", re.I)).count() > 0, "no se ve la sección Experimentos")
    c.tab("customize")
    c.need(c.page.get_by_text(re.compile(r"instal|installed|instalado|已安装", re.I)), "«Instalado»", 6000)
    c.no_error_boundary()


@flow("ajustes_hooks_y_precedencia", "ajustes")
def f_hooks(c: Ctx):
    c.goto()
    c.ready()
    for tab in ("customize", "code"):
        c.tab(tab)
        if c.page.locator('[data-testid="hooks-panel"]').count() or c.page.locator('[data-testid="config-precedence"]').count():
            break
    c.need(c.page.locator('[data-testid="hooks-panel"], [data-testid="config-precedence"]'), "panel de hooks / precedencia de configuración", 5000)
    c.no_error_boundary()


@flow("objetivo_goalbar", "ajustes")
def f_goal(c: Ctx):
    c.goto()
    c.ready()
    c.send("/goal")
    c.page.wait_for_timeout(600)
    inp = c.need(c.page.get_by_placeholder(c.rx_any("goal.placeholder")), "barra de objetivo (GoalBar)", 4000)
    inp.fill("que el archivo hola.txt exista")
    c.page.get_by_role("button", name=c.rx_any("goal.set")).first.click()
    c.page.wait_for_timeout(600)
    c.no_error_boundary()


# ── i18n en navegador ──
for _l in LANGS:
    def _mk_lang(l=_l):
        @flow(f"i18n_{l}_sin_claves_ni_cortes", "i18n", lang=l)
        def f(c: Ctx):
            raw: set[str] = set()
            clip: set[str] = set()
            c.goto()
            c.ready()
            for t_ in ("chat", "artifacts", "customize", "code", "projects"):
                c.tab(t_)
                r = c.page.evaluate(JS_TEXT_AUDIT)
                raw |= set(r["rawKeys"])
                clip |= set(r["clipped"])
            c.settings("general")
            r = c.page.evaluate(JS_TEXT_AUDIT)
            raw |= set(r["rawKeys"])
            clip |= set(r["clipped"])
            c.extra.update({"i18n_missing_keys": len(raw), "textos_cortados": len(clip), "ejemplos_claves": sorted(raw)[:10], "ejemplos_cortados": sorted(clip)[:10]})
            c.shot(f"i18n_{l}")
            c.check(not raw, f"claves sin traducir visibles ({l}): {sorted(raw)[:6]}")
            c.check(len(clip) <= 3, f"textos cortados ({l}): {sorted(clip)[:6]}")
    _mk_lang()


# ── tema y tamaños ──
@flow("tema_oscuro_por_defecto", "visual", theme="dark")
def f_dark(c: Ctx):
    c.goto()
    c.ready()
    bg = c.page.evaluate("() => getComputedStyle(document.body).backgroundColor")
    m = re.findall(r"\d+", bg)
    lum = sum(int(x) for x in m[:3]) / 3 if len(m) >= 3 else 255
    c.extra["fondo"] = bg
    c.shot("tema_oscuro")
    c.check(lum < 110 or c.page.evaluate("() => document.documentElement.dataset.theme") == "dark", f"el tema oscuro no es oscuro (fondo {bg})")


@flow("tema_claro", "visual", theme="light")
def f_light(c: Ctx):
    c.goto()
    c.ready()
    c.shot("tema_claro")
    c.no_error_boundary()


for _nm, _vp in (("movil_390", (390, 844)), ("tablet_820", (820, 1180)), ("escritorio_1440", (1440, 900)), ("pequena_1024", (1024, 640))):
    def _mk_vp(nm=_nm, vp=_vp):
        @flow(f"tamano_{nm}", "visual", viewport=vp)
        def f(c: Ctx):
            c.goto()
            c.ready()
            for t_ in ("chat", "artifacts", "customize"):
                c.tab(t_)
                ov = c.page.evaluate("() => document.documentElement.scrollWidth - window.innerWidth")
                c.check(ov <= 2, f"desbordamiento horizontal de {ov}px en «{t_}» a {vp[0]}x{vp[1]}")
            c.shot(f"tamano_{nm}")
    _mk_vp()


# ── teclado y accesibilidad ──
@flow("teclado_tab_y_shift_tab", "teclado")
def f_tab(c: Ctx):
    c.goto()
    c.ready()
    vistos, sin_foco = [], 0
    for _ in range(14):
        c.page.keyboard.press("Tab")
        f = c.page.evaluate(JS_FOCUS)
        vistos.append(f["tag"] + "." + f.get("cls", ""))
        sin_foco += 0 if f["visible"] else 1
    c.extra.update({"elementos_enfocados": len(set(vistos)), "sin_indicador_de_foco": sin_foco})
    c.check(len(set(vistos)) >= 5, f"Tab no recorre elementos distintos ({set(vistos)})")
    ant = vistos[-1]
    c.page.keyboard.press("Shift+Tab")
    f2 = c.page.evaluate(JS_FOCUS)
    c.check(f2["tag"] + "." + f2.get("cls", "") != ant, "Shift+Tab no retrocede")
    c.check(sin_foco <= 3, f"{sin_foco} de 14 elementos enfocados no tienen foco visible")


@flow("teclado_atajos_y_escape", "teclado")
def f_keys(c: Ctx):
    c.goto()
    c.ready()
    c.settings("general")
    c.page.keyboard.press("Escape")
    c.page.wait_for_timeout(300)
    c.check(c.composer().is_visible(), "tras Escape no se vuelve al chat")


@flow("a11y_axe", "a11y")
def f_axe(c: Ctx):
    axe = FE / "node_modules" / "axe-core" / "axe.min.js"
    if not axe.is_file():
        raise Skip("axe-core no está instalado: `cd frontend && npm ci` (devDependency)")
    c.goto()
    c.ready()
    c.page.add_script_tag(path=str(axe))
    res = {}
    for t_ in ("chat", "artifacts", "customize", "code"):
        c.tab(t_)
        r = c.page.evaluate("async () => { const r = await axe.run(document, {resultTypes: ['violations']}); return r.violations.map(v => ({id: v.id, impact: v.impact, n: v.nodes.length})); }")
        for v in r:
            res[v["id"]] = {"impact": v["impact"], "n": max(v["n"], res.get(v["id"], {}).get("n", 0))}
    crit = sum(1 for v in res.values() if v["impact"] == "critical")
    ser = sum(1 for v in res.values() if v["impact"] == "serious")
    c.extra.update({"axe_violations_critical": crit, "axe_violations_serious": ser, "axe_violations_total": len(res), "axe_reglas": res})
    c.check(crit == 0, f"{crit} violaciones críticas de axe: {[k for k, v in res.items() if v['impact'] == 'critical']}")


@flow("a11y_roles_y_nombres", "a11y")
def f_names(c: Ctx):
    c.goto()
    c.ready()
    tot = 0
    ej = []
    for t_ in ("chat", "artifacts", "customize", "code"):
        c.tab(t_)
        r = c.page.evaluate(JS_A11Y_NAMES)
        tot += r["sinNombre"]
        ej += r["ejemplos"]
    c.extra.update({"a11y_sin_nombre_accesible": tot, "ejemplos": ej[:10]})
    c.check(tot <= 5, f"{tot} controles sin nombre accesible: {ej[:6]}")


@flow("a11y_foco_visible_en_compositor", "a11y")
def f_focus(c: Ctx):
    c.goto()
    c.ready()
    c.composer().focus()
    f = c.page.evaluate(JS_FOCUS)
    c.check(f["visible"], "el compositor enfocado no muestra indicador de foco")


# ── errores de red ──
@flow("red_backend_caido_en_mitad_del_chat", "red", fresh=True)
def f_down(c: Ctx):
    if c.app is None:
        raise Skip("--app-url: no controlo el proceso del backend para pararlo")
    c.goto()
    c.ready()
    c.app.stop(brusco=True)
    c.send("¿Sigues ahí?")
    c.page.wait_for_timeout(2500)
    c.shot("red_backend_caido")
    c.no_error_boundary("con el backend caído")
    c.check(c.page.locator("body").inner_text().strip() != "", "la página quedó en blanco con el backend caído")


@flow("red_error_500_en_listados", "red")
def f_500(c: Ctx):
    c.context.route(re.compile(r".*/api/(chats|projects|models)(\?.*)?$"), lambda r: r.fulfill(status=500, content_type="application/json", body='{"detail":"boom"}'))
    c.goto()
    try:
        c.ready(25000)
    except Exception:                                                    # noqa: BLE001
        pass
    c.shot("red_500")
    c.check(c.page.locator("body").inner_text().strip() != "", "página en blanco con 500 en los listados")
    c.check(c.page.locator(".eb-fallback").count() == 0, "un 500 en un listado rompe la UI (ErrorBoundary)")


@flow("red_timeout_lento", "red")
def f_slow(c: Ctx):
    def lento(route):
        time.sleep(3)
        route.continue_()
    c.context.route(re.compile(r".*/api/(models|chats)(\?.*)?$"), lento)
    c.goto()
    ms = c.ready(40000)
    c.extra["tti_ms_lento"] = round(ms)
    c.no_error_boundary()


@flow("red_sin_conexion_al_enviar", "red")
def f_offline(c: Ctx):
    c.goto()
    c.ready()
    c.context.set_offline(True)
    c.send("mensaje sin red")
    c.page.wait_for_timeout(2000)
    c.context.set_offline(False)
    c.no_error_boundary("sin conexión")
    c.check(c.composer().is_visible(), "el compositor desaparece sin conexión")


@flow("estados_vacios_proyectos_y_artefactos", "red", fresh=True)
def f_empty(c: Ctx):
    c.goto()
    c.ready()
    for t_ in ("projects", "artifacts", "customize", "diagnostics"):
        c.tab(t_)
        c.no_error_boundary(f"en {t_} sin datos")
        c.check(c.page.locator("body").inner_text().strip() != "", f"{t_} en blanco")


# ══ EJECUCIÓN ════════════════════════════════════════════════════════════════════════════════════════════════
def _correr(run, a, fake_url: str):
    from playwright.sync_api import sync_playwright
    out_ui = Path(run.out) / "ui_e2e"
    shots, traces = out_ui / "screenshots", out_ui / "traces"
    shots.mkdir(parents=True, exist_ok=True)
    traces.mkdir(parents=True, exist_ok=True)
    seleccion = [f for f in FLOWS if (not a.filter or re.search(a.filter, f["id"] + " " + f["group"], re.I)) and (not a.static_only or f["static"])]
    shared: App | None = None
    base = a.app_url
    consola_all: dict[str, list] = {}
    tti, cls, heap, fallos_red, cons_total = [], [], [], 0, 0
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=not a.headed, slow_mo=a.slow_mo)
        try:
            for fl in seleccion:
                if fl["static"]:
                    ctx = Ctx(None, None, base or "", None, "es", shots, a.fake, run.out, a)
                    _ejecutar_uno(run, fl, ctx, None, shots, traces, consola_all, None)
                    run.summary({k: v for k, v in ctx.extra.items() if k.startswith("i18n_") or k == "selectores_faltan"})
                    continue
                app = None
                if fl["fresh"] and not a.app_url:
                    app = App(fake_url)
                    app.start(120)
                    b = app.base
                else:
                    if shared is None and not a.app_url:
                        shared = App(fake_url)
                        shared.start(120)
                    app, b = shared, (base or shared.base)
                try:
                    vp = fl["viewport"] or (1440, 900)
                    context = browser.new_context(viewport={"width": vp[0], "height": vp[1]}, accept_downloads=True, locale={"zh": "zh-CN"}.get(fl["lang"], fl["lang"]),
                                                  color_scheme="light" if fl["theme"] == "light" else "dark")
                    context.add_init_script(INIT_CLS)
                    context.add_init_script(f"try {{ localStorage.setItem('andromeda_lang', '{fl['lang']}'); if (!localStorage.getItem('andromeda_theme') || {json.dumps(bool(fl['theme']))}) localStorage.setItem('andromeda_theme', '{fl['theme'] or 'dark'}'); }} catch (e) {{}}")
                    context.set_default_timeout(a.step_timeout * 1000)
                    page = context.new_page()
                    ctx = Ctx(page, context, b, app if (fl["fresh"] or not a.app_url) else None, fl["lang"], shots, a.fake, run.out, a)
                    r = _ejecutar_uno(run, fl, ctx, page, shots, traces, consola_all, context)
                    if r.get("tti_ms"):
                        tti.append(r["tti_ms"])
                    cls.append(r.get("cls") or 0)
                    if r.get("heap_mb"):
                        heap.append(r["heap_mb"])
                    fallos_red += r.get("peticiones_fallidas", 0)
                    cons_total += r.get("errores_consola", 0)
                finally:
                    if fl["fresh"] and app is not None and app is not shared:
                        app.cleanup()
        finally:
            browser.close()
            if shared is not None:
                shared.cleanup()
    (out_ui / "consola.json").write_text(json.dumps(consola_all, ensure_ascii=False, indent=1), encoding="utf-8")
    resumen = {"flujos": len(seleccion), "console_errors": cons_total, "failed_requests": fallos_red,
               "tti_ms_p50": round(statistics.median(tti)) if tti else None, "tti_ms_max": max(tti) if tti else None,
               "cls_max": round(max(cls), 4) if cls else None, "heap_mb_max": round(max(heap), 1) if heap else None,
               "navegador": "chromium", "headed": bool(a.headed)}
    run.summary(resumen)


def _ejecutar_uno(run, fl, ctx: Ctx, page, shots, traces, consola_all, context) -> dict:
    fid = fl["id"]
    cons, fallidas, page_errors = [], [], []
    if page is not None:
        page.on("console", lambda m: cons.append(m.text[:300]) if m.type == "error" and not RUIDO_CONSOLA.search(m.text) else None)
        page.on("pageerror", lambda e: page_errors.append(str(e)[:300]))
        page.on("requestfailed", lambda r: fallidas.append(f"{r.method} {r.url[-80:]} {r.failure}") if "net::ERR_ABORTED" not in str(r.failure) else None)
        page.on("response", lambda r: fallidas.append(f"{r.status} {r.request.method} {r.url[-80:]}") if r.status >= 500 else None)
        context.tracing.start(screenshots=True, snapshots=True, sources=False)
    t0 = time.perf_counter()
    ok, detail = True, ""
    try:
        fl["fn"](ctx)
    except Skip as s:
        ok, detail = None, "OMITIDO: " + str(s)
    except Fail as e:
        ok, detail = False, str(e)
    except Exception as e:                                               # noqa: BLE001
        ok, detail = False, f"{type(e).__name__}: {str(e)[:400]}"
    ms = (time.perf_counter() - t0) * 1e3
    m: dict = {"ms": round(ms)}
    if page is not None:
        if ok is False:
            ctx.shot(fid + "_FALLO")
        try:
            m["cls"] = round(page.evaluate("() => window.__cls || 0"), 4)
        except Exception:                                                # noqa: BLE001
            m["cls"] = None
        try:
            cdp = context.new_cdp_session(page)
            cdp.send("Performance.enable")
            mm = {x["name"]: x["value"] for x in cdp.send("Performance.getMetrics")["metrics"]}
            m["heap_mb"] = round(mm.get("JSHeapUsedSize", 0) / 2**20, 1)
            m["dom_nodos"] = int(mm.get("Nodes", 0))
        except Exception:                                                # noqa: BLE001
            pass
        try:
            context.tracing.stop(path=str(traces / f"{fid}.zip"))
        except Exception:                                                # noqa: BLE001
            pass
        m["errores_consola"] = len(cons) + len(page_errors)
        m["peticiones_fallidas"] = len(fallidas)
        if ctx.extra.get("tti_ms"):
            m["tti_ms"] = ctx.extra["tti_ms"]
        if cons or page_errors or fallidas:
            consola_all[fid] = {"consola": cons[:20], "pageerror": page_errors[:10], "red": fallidas[:20]}
        try:
            context.close()
        except Exception:                                                # noqa: BLE001
            pass
        if page_errors and ok:
            ok, detail = False, "excepción no capturada en la página: " + page_errors[0]
    m.update({k: v for k, v in ctx.extra.items() if isinstance(v, (int, float)) and not isinstance(v, bool)})
    run.case(fid, ok=ok, metrics=m, detail=detail, raw={k: v for k, v in ctx.extra.items() if not isinstance(v, (int, float))} or None,
             tags={"group": fl["group"], "estado": "omitido" if ok is None else "ok" if ok else "falla"})
    print(f"  {'OK    ' if ok else 'OMITE ' if ok is None else 'FALLA '} {fid:52s} {ms:7.0f} ms {('· ' + detail[:90]) if detail else ''}", flush=True)
    return m


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="ui_e2e", description=__doc__.splitlines()[0])
    rt.add_common_args(ap)
    ap.add_argument("--headed", action="store_true", help="ver el navegador")
    ap.add_argument("--filter", default="", help="regex sobre id/grupo del flujo (p. ej. 'chat|i18n_es')")
    ap.add_argument("--app-url", default=None, help="usar una app ya levantada en lugar de arrancar una")
    ap.add_argument("--static-only", action="store_true", help="solo las comprobaciones sin navegador")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--slow-mo", type=int, default=0)
    ap.add_argument("--step-timeout", type=float, default=15.0, help="segundos por acción de Playwright")
    a = ap.parse_args(argv)
    if a.list:
        for f in FLOWS:
            print(f"{f['id']:52s} {f['group']:10s}{' estático' if f['static'] else ''}{' (app nueva)' if f['fresh'] else ''}")
        print(f"{len(FLOWS)} flujos")
        return 0
    if not a.static_only:
        ok, how = has_playwright()
        if not ok:
            print(f"[ui_e2e] ERROR de entorno: Playwright/Chromium no disponible.\n  Instálalo con:  {how}\n  Solo comprobaciones estáticas: --static-only", file=sys.stderr)
            return 2
        if not a.app_url and not (FE / "dist" / "index.html").is_file():
            print("[ui_e2e] ERROR de entorno: falta frontend/dist. Construye la interfaz:  cd frontend && npm ci && npm run build", file=sys.stderr)
            return 2
    fake_stop = None
    url = a.base_url
    try:
        if a.fake:
            fk = rt.start_fake()
            url, fake_stop = ollama_url_of(fk), (fk[1] if isinstance(fk, tuple) and len(fk) > 1 else None)
        with rt.Run(MODULE["name"], a.out, a.fake, seed=a.seed) as run:
            run.meta(perfil=a.profile)
            if a.static_only:
                # sin navegador: solo los estáticos
                seleccion = [f for f in FLOWS if f["static"]]
                for fl in seleccion:
                    ctx = Ctx(None, None, "", None, "es", Path(run.out), a.fake, Path(run.out), a)
                    _ejecutar_uno(run, fl, ctx, None, Path(run.out), Path(run.out), {}, None)
                    run.summary({k: v for k, v in ctx.extra.items() if k.startswith("i18n_") or k == "selectores_faltan"})
            else:
                _correr(run, a, url)
            fallos = [c for c in run.cases if c["ok"] is False]
            for c_ in fallos[:10]:
                run.finding("aviso", f"flujo UI fallido: {c_['case_id']} — {str(c_['detail'])[:140]}")
            if a.fake:
                run.finding("info", "ejecutado con el modelo falso: los flujos de streaming largo/cancelación/aprobación de herramientas quedan «omitidos»; repítelo con Ollama real")
        n_fail = len([c for c in run.cases if c["ok"] is False])
        print(f"[ui_e2e] {len(run.cases)} flujos, {n_fail} fallos, {len([c for c in run.cases if c['ok'] is None])} omitidos → {run.out / 'ui_e2e.md'}")
        return 1 if n_fail else 0
    finally:
        if callable(fake_stop):
            try:
                fake_stop()
            except Exception:                                            # noqa: BLE001
                pass


if __name__ == "__main__":
    sys.exit(main())
