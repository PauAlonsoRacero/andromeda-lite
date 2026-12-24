"""P29 · Un artefacto con scripts permitidos NO puede hablar con la API ni con internet, ni navegar la ventana principal.
Se prueba en Chromium real (Playwright) contra /view/ servido por el router de archivos. No es WKWebView."""
import socket
import threading
import time

import pytest

pw = pytest.importorskip("playwright.sync_api")

ATAQUE = """<!doctype html><html><body><h1>art</h1><script>
const r = {};
const go = async () => {
  try { await fetch('/api/secreto'); r.fetch = 'ok' } catch (e) { r.fetch = 'bloqueado' }
  try { await fetch('http://127.0.0.1:PUERTO/api/secreto', {mode: 'no-cors'}); r.fetch_abs = 'ok' } catch (e) { r.fetch_abs = 'bloqueado' }
  try { const x = new XMLHttpRequest(); x.open('GET', '/api/secreto', false); x.send(); r.xhr = String(x.status) } catch (e) { r.xhr = 'bloqueado' }
  try { r.beacon = navigator.sendBeacon('/api/secreto', 'x') ? 'enviado' : 'bloqueado' } catch (e) { r.beacon = 'bloqueado' }
  try { new WebSocket('ws://127.0.0.1:PUERTO/ws'); r.ws = 'creado' } catch (e) { r.ws = 'bloqueado' }
  try { localStorage.setItem('k', 'v'); r.ls = 'ok' } catch (e) { r.ls = 'bloqueado' }
  try { r.open = window.open('http://example.com') ? 'abierta' : 'bloqueado' } catch (e) { r.open = 'bloqueado' }
  document.title = JSON.stringify(r);
  if (window !== top) { try { top.location = 'http://example.com' } catch (e) {} }
};
go();
</script></body></html>"""


def _puerto():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


@pytest.fixture()
def servidor(tmp_path, monkeypatch):
    import uvicorn
    from fastapi import FastAPI
    from fastapi.responses import HTMLResponse

    from app.routes import files
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path))
    puerto = _puerto()
    (tmp_path / "ataque.html").write_text(ATAQUE.replace("PUERTO", str(puerto)), encoding="utf-8")
    golpes = []
    app = FastAPI()
    app.include_router(files.router, prefix="/api/files")

    @app.api_route("/api/secreto", methods=["GET", "POST"])
    async def secreto():
        golpes.append(1)
        return {"clave": "s3cr3to"}

    @app.get("/")
    async def principal():
        return HTMLResponse(f'<iframe id="f" sandbox="allow-scripts" src="/api/files/view/ataque.html?scripts=1"></iframe>')
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=puerto, log_level="error"))
    hilo = threading.Thread(target=srv.run, daemon=True)
    hilo.start()
    for _ in range(100):
        if srv.started:
            break
        time.sleep(0.05)
    yield puerto, golpes
    srv.should_exit = True
    hilo.join(timeout=5)


def test_artefacto_no_alcanza_la_api_ni_la_red(servidor):
    puerto, golpes = servidor
    with pw.sync_playwright() as p:
        b = p.chromium.launch()
        pg = b.new_page()
        pg.goto(f"http://127.0.0.1:{puerto}/")
        frame = None
        for _ in range(60):
            frame = next((f for f in pg.frames if "ataque.html" in f.url), None)
            if frame and frame.title().startswith("{"):
                break
            time.sleep(0.1)
        import json
        r = json.loads(frame.title())
        time.sleep(0.5)
        principal_intacta = pg.url == f"http://127.0.0.1:{puerto}/"
        directo = b.new_page()
        directo.goto(f"http://127.0.0.1:{puerto}/api/files/view/ataque.html?scripts=1")   # abierto sin iframe: la CSP del servidor manda
        for _ in range(60):
            if directo.title().startswith("{"):
                break
            time.sleep(0.1)
        r2 = json.loads(directo.title() or "{}")
        b.close()
    assert golpes == [], f"el artefacto llegó a la API: {r} / {r2}"
    assert principal_intacta, "el artefacto navegó la ventana principal"
    for res in (r, r2):
        assert res.get("fetch") == "bloqueado" and res.get("xhr") == "bloqueado"
        assert res.get("ls") == "bloqueado"                  # origen opaco: no comparte almacenamiento con la app
        assert res.get("open") == "bloqueado"
