"""UI-B: archivos de Code (crear carpeta, renombrar, borrar a la papelera con confirmación y permisos, vista previa de imágenes)
y el visor (dice si una página se puede enmarcar y sondea el servidor local aprobado). HTTP real con TestClient."""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from fastapi.testclient import TestClient

from app import create_app


@pytest.fixture
def c(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "data"))
    proj = tmp_path / "proj"
    (proj / "src").mkdir(parents=True)
    (proj / "src" / "a.py").write_text("print(1)\n")
    (proj / ".env").write_text("K=1\n")
    (proj / "logo.png").write_bytes(b"\x89PNG\r\n\x1a\nxx")
    with TestClient(create_app()) as cl:
        fid = cl.post("/api/code/folders", json={"path": str(proj)}).json()["id"]
        cl.fid, cl.proj, cl.data = fid, proj, tmp_path / "data"
        yield cl


def _fs(c, tail):
    return f"/api/code/folders/{c.fid}/fs/{tail}"


def test_crear_renombrar_y_borrar_a_la_papelera(c):
    assert c.post(_fs(c, "mkdir"), json={"path": "docs/nuevo"}).status_code == 200 and (c.proj / "docs/nuevo").is_dir()
    assert c.post(_fs(c, "mkdir"), json={"path": "docs/nuevo"}).json()["error_key"] == "err.doctor_exists"
    r = c.post(_fs(c, "rename"), json={"path": "src/a.py", "to": "src/b.py"})
    assert r.status_code == 200 and (c.proj / "src/b.py").is_file() and not (c.proj / "src/a.py").exists()
    (c.proj / "src/c.py").write_text("x")
    assert c.post(_fs(c, "rename"), json={"path": "src/b.py", "to": "src/c.py"}).status_code == 409      # nunca pisa
    assert c.post(_fs(c, "rename"), json={"path": "src/b.py", "to": "../fuera.py"}).status_code == 400   # no sale de la carpeta
    assert c.post(_fs(c, "delete"), json={"path": "src/b.py"}).status_code == 428                        # pide confirmación
    r = c.post(_fs(c, "delete"), json={"path": "src/b.py", "confirm": True})
    assert r.status_code == 200 and not (c.proj / "src/b.py").exists()
    assert list((c.data / "code_trash" / c.fid).rglob("b.py"))                                          # recuperable


def test_permisos_sensibles_y_politica_del_proyecto(c):
    for u, b in [("delete", {"path": ".env", "confirm": True}), ("rename", {"path": ".env", "to": "env.txt"})]:
        r = c.post(_fs(c, u), json=b)
        assert r.status_code == 403 and r.json()["error_key"] == "pane.files_readonly"
    from app.agent.policy import PolicyStore
    PolicyStore(c.data / "policies.json").put(c.proj.resolve(), {"paths": {"deny_write": ["src/**"]}})
    r = c.post(_fs(c, "delete"), json={"path": "src/a.py", "confirm": True})
    assert r.status_code == 403 and r.json()["error_key"] == "err.files_policy", r.text
    assert (c.proj / "src/a.py").exists()


def test_vista_previa_de_imagen(c):
    r = c.get(_fs(c, "raw"), params={"path": "logo.png"})
    assert r.status_code == 200 and r.headers["content-type"] == "image/png" and "sandbox" in r.headers["content-security-policy"]
    assert c.get(_fs(c, "raw"), params={"path": "src/a.py"}).status_code == 404       # solo imágenes
    assert c.get(_fs(c, "raw"), params={"path": "../x.png"}).status_code == 400


class _H(BaseHTTPRequestHandler):
    xfo = ""

    def do_GET(self):
        self.send_response(200)
        if _H.xfo:
            self.send_header("X-Frame-Options", _H.xfo)
        self.end_headers()
        self.wfile.write(b"<h1>ok</h1>")

    def log_message(self, *a):
        pass


def test_visor_dice_si_se_puede_enmarcar(c, monkeypatch):
    from app.browser import policy
    monkeypatch.setattr(policy, "reason", lambda u: None)                  # sin DNS real
    r = c.post("/api/browser/check", json={"url": "https://example.com/"}).json()
    assert r["allowed"] and r["embed"] is False and r["frame"] == "external"
    srv = HTTPServer(("127.0.0.1", 0), _H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{srv.server_port}/"
        r = c.post("/api/browser/check", json={"url": url}).json()
        assert r["embed"] and r["reachable"] and r["frame"] is None
        _H.xfo = "DENY"
        assert c.post("/api/browser/check", json={"url": url}).json()["frame"] == "frame_denied"
    finally:
        srv.shutdown()
    r = c.post("/api/browser/check", json={"url": "http://127.0.0.1:1/"}).json()
    assert r["embed"] and r["reachable"] is False


def test_frame_verdict_csp():
    from app.browser.policy import frame_verdict
    assert frame_verdict({"Content-Security-Policy": "frame-ancestors 'none'"}) == "frame_denied"
    assert frame_verdict({"Content-Security-Policy": "frame-ancestors 'self'"}) == "frame_denied"
    assert frame_verdict({"Content-Security-Policy": "frame-ancestors *"}) is None
    assert frame_verdict({}) is None


def test_csp_el_terminal_y_el_visor_caben_en_la_politica(c):
    """El WS del terminal va al mismo origen ('self' casa ws: en WebKit ≥ 15.4) y el visor solo enmarca loopback."""
    from app.middleware_security import content_security_policy as build_csp
    csp = build_csp("<html></html>")
    assert "connect-src 'self'" in csp and "frame-src 'self' http://localhost:*" in csp


def test_reader_public_text_and_links(c, monkeypatch):
    from app.browser import policy
    from app.core import safe_fetch

    async def allow(url):
        return None

    async def fixture(url, **opts):
        return {"content_type": "text/html", "url": url, "body": (
            b"<title>Guia</title><article>Leer este articulo</article>"
            b'<a href="/next">Siguiente</a><script>hidden</script>')}

    monkeypatch.setattr(policy, "areason", allow)
    monkeypatch.setattr(safe_fetch, "fetch", fixture)
    r = c.post("/api/browser/read", json={"url": "https://example.org/"})
    assert r.status_code == 200
    d = r.json()
    assert d["title"] == "Guia" and "Leer este articulo" in d["text"] and "hidden" not in d["text"]
    assert d["links"] == [{"url": "https://example.org/next", "label": "Siguiente"}]


def test_repo_scout(c, monkeypatch):
    from app.core import safe_fetch

    async def fixture(url, **opts):
        assert url.startswith("https://api.github.com/search/repositories?")
        assert opts["require_https"]
        return {"body": json.dumps({"items": [{"full_name": "demo/project", "stargazers_count": 4,
                                               "license": {"spdx_id": "MIT"}}]}).encode()}

    monkeypatch.setattr(safe_fetch, "fetch", fixture)
    result = c.post("/api/browser/repositories", json={"q": "demo"}).json()["items"][0]
    assert (result["name"], result["stars"], result["license"]) == ("demo/project", 4, "MIT")
    assert c.post("/api/browser/repositories", json={"q": " "}).status_code == 400
