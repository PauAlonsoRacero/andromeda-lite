"""page_check.py — abre una página en un navegador sin ventana y dice qué falla: errores de consola y de JavaScript, peticiones rotas, página en
blanco y desbordes, a tamaño de escritorio y de móvil.

  · Usa un navegador Chromium que ya esté en el equipo (Chrome, Edge, Chromium o el de Playwright) por el protocolo de depuración (CDP).
    Playwright no va dentro de la app empaquetada; `websockets` sí, porque lo instala uvicorn.
  · La página no sale a la red: solo se atiende su propio origen. Los archivos de la carpeta se sirven aquí mismo con un origen inventado
    (así funcionan los módulos de JavaScript, que con `file://` fallan) y lo externo se corta y se dice, sin contarlo como error.
  · Perfil temporal, entorno mínimo, plazo total y cierre del árbol de procesos. No escribe en la carpeta.
"""
from __future__ import annotations

import asyncio
import base64
import json
import mimetypes
import os
import shutil
import subprocess  # nosec B404 — argv sin shell=True
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import unquote, urlsplit

ORIGIN = "http://pagina.andromeda.invalid"
VIEWS = {"desktop": (1280, 800, 1, False), "mobile": (390, 844, 2, True)}
TOTAL_S = 40.0
LOAD_S = 10.0
SETTLE_S = 0.6
MAX_ROWS = 12
LOOPBACK = ("127.0.0.1", "localhost", "::1")
_TYPES = {".js": "text/javascript", ".mjs": "text/javascript", ".css": "text/css", ".html": "text/html", ".htm": "text/html", ".svg": "image/svg+xml",
          ".json": "application/json", ".wasm": "application/wasm", ".webp": "image/webp", ".woff2": "font/woff2"}
_PROBE = """(() => {
  const d = document.documentElement, b = document.body, w = d.clientWidth
  const seen = b ? [...b.querySelectorAll('*')].filter(e => { const r = e.getBoundingClientRect(); return r.width > 1 && r.height > 1 && getComputedStyle(e).visibility !== 'hidden' }) : []
  const name = e => e.tagName.toLowerCase() + (e.id ? '#' + e.id : typeof e.className === 'string' && e.className.trim() ? '.' + e.className.trim().split(/\\s+/)[0] : '')
  const over = d.scrollWidth - w
  return { title: document.title, text: b ? b.innerText.trim().length : 0, media: seen.filter(e => /^(img|svg|canvas|video|iframe|input|button)$/i.test(e.tagName)).length,
    over, wide: over > 2 ? [...new Set(seen.filter(e => e.getBoundingClientRect().right > w + 2).map(name))].slice(0, 4) : [],
    images: [...document.images].filter(i => i.complete && !i.naturalWidth && i.getAttribute('src')).map(i => i.getAttribute('src').slice(0, 120)).slice(0, 6),
    viewport: !!document.querySelector('meta[name=viewport]') }
})()"""


class PageCheckError(RuntimeError):
    """No se pudo comprobar (sin navegador, no arranca…). No dice nada de la página."""


@dataclass
class PageReport:
    target: str
    title: str = ""
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    blocked: list[str] = field(default_factory=list)              # direcciones externas que no se cargaron
    shots: dict[str, bytes] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.errors

    def text(self) -> str:
        rows = [f"PÁGINA {self.target}: " + ("sin errores" if self.ok else f"{len(self.errors)} error(es)") + (f" · «{self.title}»" if self.title else "")]
        rows += [f"✘ {e}" for e in self.errors[:MAX_ROWS]] + [f"⚠ {w}" for w in self.warnings[:MAX_ROWS]]
        if self.blocked:
            rows.append("Sin comprobar, porque la revisión no sale a la red: " + ", ".join(self.blocked[:6]))
        return "\n".join(rows)


# ── navegador ────────────────────────────────────────────────────────────────
def _candidates() -> list[Path]:
    home = Path.home()
    if sys.platform == "darwin":
        names = ("Google Chrome", "Chromium", "Microsoft Edge", "Brave Browser")
        out = [base / f"{n}.app" / "Contents" / "MacOS" / n for base in (Path("/Applications"), home / "Applications") for n in names]
        cache, tail = home / "Library" / "Caches" / "ms-playwright", ("chrome-mac*/*.app/Contents/MacOS/*",)
    elif os.name == "nt":
        roots = [Path(v) for k in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA") if (v := os.environ.get(k))]
        out = [r / p for r in roots for p in ("Google/Chrome/Application/chrome.exe", "Microsoft/Edge/Application/msedge.exe", "Chromium/Application/chrome.exe")]
        cache, tail = Path(os.environ.get("LOCALAPPDATA") or home) / "ms-playwright", ("chrome-win*/chrome.exe",)
    else:
        found = (shutil.which(n) for n in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "microsoft-edge"))
        out = [Path(p) for p in found if p]
        cache, tail = home / ".cache" / "ms-playwright", ("chrome-linux*/chrome",)
    custom = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
    for base in [Path(custom)] if custom and custom != "0" else [cache]:
        out += sorted((p for t in tail for p in base.glob(f"chromium-*/{t}")), reverse=True)
    return out


def find_browser() -> Path | None:
    own = os.environ.get("ANDROMEDA_BROWSER")
    if own:
        return Path(own) if Path(own).is_file() else None
    return next((p for p in _candidates() if p.is_file()), None)


def _argv(browser: Path, profile: str, loopback: bool) -> list[str]:
    rules = "MAP * ~NOTFOUND" + (" , EXCLUDE 127.0.0.1 , EXCLUDE localhost , EXCLUDE ::1" if loopback else "")
    argv = [str(browser), "--headless=new", "--remote-debugging-port=0", f"--user-data-dir={profile}", f"--host-resolver-rules={rules}", "--no-first-run",
            "--no-default-browser-check", "--disable-extensions", "--disable-background-networking", "--disable-component-update", "--disable-sync",
            "--disable-default-apps", "--mute-audio", "--no-proxy-server", "--password-store=basic", "--use-mock-keychain", "--hide-scrollbars"]
    if sys.platform.startswith("linux") and hasattr(os, "geteuid") and os.geteuid() == 0:
        argv.append("--no-sandbox")                               # Chromium no arranca como root con su sandbox (contenedores)
    return [*argv, "about:blank"]


# ── protocolo ────────────────────────────────────────────────────────────────
class _Cdp:
    def __init__(self, ws):
        self.ws, self.n, self.waiting, self.on_event = ws, 0, {}, lambda method, params: None
        self.session: str | None = None
        self.tasks: set[asyncio.Task] = set()

    async def pump(self) -> None:
        try:
            async for raw in self.ws:
                m = json.loads(raw)
                if "id" in m:
                    fut = self.waiting.pop(m["id"], None)
                    if fut is not None and not fut.done():
                        fut.set_exception(PageCheckError(str(m["error"].get("message")))) if "error" in m else fut.set_result(m.get("result") or {})
                elif m.get("sessionId") == self.session:
                    self.on_event(m["method"], m.get("params") or {})
        finally:
            for fut in self.waiting.values():
                if not fut.done():
                    fut.set_exception(PageCheckError("el navegador se cerró"))

    async def send(self, method: str, params: dict | None = None, timeout: float = LOAD_S) -> dict:
        self.n += 1
        fut = asyncio.get_running_loop().create_future()
        self.waiting[self.n] = fut
        await self.ws.send(json.dumps({"id": self.n, "method": method, "params": params or {}, **({"sessionId": self.session} if self.session else {})}))
        return await asyncio.wait_for(fut, timeout)

    def later(self, method: str, params: dict) -> None:
        """Responder a un evento sin parar la lectura."""
        async def go() -> None:
            try:
                await self.send(method, params)
            except Exception:                                     # noqa: BLE001 — la petición ya no existe: la página siguió su camino
                return
        task = asyncio.ensure_future(go())
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)


def _origin(url: str) -> str:
    u = urlsplit(url)
    return f"{u.scheme}://{u.netloc}".lower()


class _Page:
    """Una visita: qué se deja cargar y qué se apunta."""

    def __init__(self, cdp: _Cdp, report: PageReport, origin: str, read: Callable[[str], bytes | None] | None):
        self.cdp, self.report, self.origin, self.read = cdp, report, origin, read
        self.loaded = asyncio.Event()
        self.urls: dict[str, str] = {}

    def _add(self, rows: list[str], text: str) -> None:
        text = " ".join(str(text).split())[:400]
        if text and text not in rows and len(rows) < 40:
            rows.append(text)

    def short(self, url: str) -> str:
        return url[len(self.origin):] or "/" if url.startswith(self.origin) else url[:160]

    def event(self, method: str, p: dict) -> None:
        r = self.report
        if method == "Page.loadEventFired":
            self.loaded.set()
        elif method == "Page.javascriptDialogOpening":
            self.cdp.later("Page.handleJavaScriptDialog", {"accept": True})
        elif method == "Fetch.requestPaused":
            self.request(p["requestId"], p["request"]["url"])
        elif method == "Runtime.exceptionThrown":
            d = p.get("exceptionDetails") or {}
            what = str((d.get("exception") or {}).get("description") or d.get("text") or "excepción").split("\n")[0]
            where = f" ({self.short(d['url'])}:{int(d.get('lineNumber') or 0) + 1})" if d.get("url") else ""
            self._add(r.errors, f"JavaScript: {what}{where}")
        elif method == "Runtime.consoleAPICalled" and p.get("type") in ("error", "assert"):
            self._add(r.errors, "Consola: " + " ".join(str(a.get("value", a.get("description", ""))) for a in p.get("args") or []))
        elif method == "Log.entryAdded" and (p.get("entry") or {}).get("level") == "error" and p["entry"].get("source") != "network":
            self._add(r.errors, f"Navegador: {p['entry'].get('text')}")
        elif method == "Network.requestWillBeSent":
            self.urls[p["requestId"]] = p["request"]["url"]
        elif method == "Network.responseReceived" and int(p["response"].get("status") or 0) >= 400:
            url = p["response"]["url"]
            if not urlsplit(url).path.endswith("/favicon.ico"):
                self._add(r.errors, f"No carga {self.short(url)} (HTTP {p['response']['status']})")
        elif method == "Network.loadingFailed" and not p.get("canceled"):
            url = self.urls.get(p.get("requestId"), "")
            if url and _origin(url) == self.origin:
                self._add(r.errors, f"No carga {self.short(url)} ({p.get('errorText')})")

    def request(self, rid: str, url: str) -> None:
        if _origin(url) != self.origin:
            self._add(self.report.blocked, _origin(url))
            self.cdp.later("Fetch.failRequest", {"requestId": rid, "errorReason": "BlockedByClient"})
        elif self.read is None:
            self.cdp.later("Fetch.continueRequest", {"requestId": rid})
        else:
            path = unquote(urlsplit(url).path).lstrip("/")
            data = self.read(path)
            kind = _TYPES.get(Path(path).suffix.lower()) or mimetypes.guess_type(path)[0] or "application/octet-stream"
            if kind.startswith("text/") or kind.endswith(("json", "xml")):
                kind += "; charset=utf-8"
            self.cdp.later("Fetch.fulfillRequest", {"requestId": rid, "responseCode": 404 if data is None else 200, "body": base64.b64encode(data or b"").decode(),
                                                    "responseHeaders": [{"name": "Content-Type", "value": kind}, {"name": "Cache-Control", "value": "no-store"}]})


async def _visit(cdp: _Cdp, report: PageReport, url: str, read) -> None:
    for name, (w, h, scale, mobile) in VIEWS.items():
        page = _Page(cdp, report, _origin(url), read)
        cdp.session = None
        target = (await cdp.send("Target.createTarget", {"url": "about:blank"}))["targetId"]
        cdp.session = (await cdp.send("Target.attachToTarget", {"targetId": target, "flatten": True}))["sessionId"]
        cdp.on_event = page.event
        await cdp.send("Fetch.enable", {"patterns": [{"urlPattern": "*"}]})          # antes de navegar: nada sale sin pasar por aquí
        for domain in ("Page", "Runtime", "Log", "Network"):
            await cdp.send(f"{domain}.enable")
        await cdp.send("Emulation.setDeviceMetricsOverride", {"width": w, "height": h, "deviceScaleFactor": scale, "mobile": mobile})
        label = "" if name == "desktop" else " (móvil)"
        try:
            went = await cdp.send("Page.navigate", {"url": url})
            if went.get("errorText"):
                page._add(report.errors, f"La página no abre: {went['errorText']}")
                return
            try:
                await asyncio.wait_for(page.loaded.wait(), LOAD_S)
            except asyncio.TimeoutError:
                page._add(report.warnings, f"No termina de cargar en {LOAD_S:g} s{label}")
            await asyncio.sleep(SETTLE_S)
            seen = (await cdp.send("Runtime.evaluate", {"expression": _PROBE, "returnByValue": True}))["result"].get("value") or {}
            shot = await cdp.send("Page.captureScreenshot", {"format": "jpeg", "quality": 70})
            report.shots[name] = base64.b64decode(shot["data"])
        except asyncio.TimeoutError:
            page._add(report.errors, f"La página no responde{label}: puede haber un bucle sin fin")
            return
        report.title = report.title or str(seen.get("title") or "")[:120]
        if not seen.get("text") and not seen.get("media"):
            page._add(report.errors, f"La página se ve en blanco{label}")
        if (seen.get("over") or 0) > 2:
            page._add(report.warnings, f"Se sale {seen['over']} px por la derecha{label}" + (f": {', '.join(seen['wide'])}" if seen.get("wide") else ""))
        for src in seen.get("images") or []:
            if not src.startswith(("http:", "https:", "//")):
                page._add(report.errors, f"Imagen rota: {src}")
        if mobile and not seen.get("viewport"):
            page._add(report.warnings, "Falta <meta name=\"viewport\">: en el móvil se verá en miniatura")
        cdp.session = None
        await cdp.send("Target.closeTarget", {"targetId": target})


async def _run(browser: Path, report: PageReport, url: str, read) -> None:
    from websockets.asyncio.client import connect

    from app.core import processes
    from app.execution.commands import kill_tree, minimal_env
    from app.platform_support.subprocess import NO_WINDOW_FLAGS, no_window_startupinfo
    profile = tempfile.mkdtemp(prefix="andromeda-pagina-")
    proc = subprocess.Popen(_argv(browser, profile, read is None), env=minimal_env(), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,       # nosec B603
                            stderr=subprocess.DEVNULL, cwd=profile, start_new_session=os.name != "nt", creationflags=NO_WINDOW_FLAGS,
                            startupinfo=no_window_startupinfo())
    processes.register(proc, "page_check")
    try:
        ready = Path(profile) / "DevToolsActivePort"
        for _ in range(150):
            if ready.is_file() and len(lines := ready.read_text(encoding="utf-8").split()) == 2:
                break
            if proc.poll() is not None:
                raise PageCheckError("el navegador no arranca")
            await asyncio.sleep(0.1)
        else:
            raise PageCheckError("el navegador no responde")
        async with connect(f"ws://127.0.0.1:{lines[0]}{lines[1]}", max_size=64 << 20, proxy=None) as ws:
            cdp = _Cdp(ws)
            pump = asyncio.ensure_future(cdp.pump())
            try:
                await _visit(cdp, report, url, read)
            finally:
                pump.cancel()
                for task in list(cdp.tasks):
                    task.cancel()
                await asyncio.gather(pump, *cdp.tasks, return_exceptions=True)
    finally:
        kill_tree(proc)
        await asyncio.to_thread(proc.wait)
        processes.unregister(proc)
        shutil.rmtree(profile, ignore_errors=True)


def check(target: str, *, read: Callable[[str], bytes | None] | None = None, browser: Path | None = None) -> PageReport:
    """`target`: ruta relativa a la carpeta (con `read`, que devuelve el contenido o None) o la dirección de un servidor local."""
    if read is None:
        u = urlsplit(target)
        if u.scheme not in ("http", "https") or u.hostname not in LOOPBACK:
            raise PageCheckError("solo se comprueban páginas de la carpeta o de un servidor de este equipo")
        url = target
    else:
        url = f"{ORIGIN}/{target.lstrip('/')}"
    browser = browser or find_browser()
    if browser is None:
        raise PageCheckError("no hay ningún navegador Chrome, Edge o Chromium instalado")
    report = PageReport(target)
    try:
        asyncio.run(asyncio.wait_for(_run(browser, report, url, read), TOTAL_S))
    except asyncio.TimeoutError as exc:
        raise PageCheckError(f"la comprobación superó {TOTAL_S:g} s") from exc
    except (OSError, ValueError) as exc:
        raise PageCheckError(f"no se pudo usar el navegador: {exc}") from exc
    return report
