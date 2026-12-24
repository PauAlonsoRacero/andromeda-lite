"""1.3 — generación de imágenes local (Ollama experimental): validación, extracción y API."""
import base64
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from app.media import imagegen as ig

# PNG válido de 1x1
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")
PNG_B64 = base64.b64encode(PNG).decode()


def test_validate_params_limits_and_rounding():
    assert ig.validate_params(" hola ", None, None, None) == ("hola", 1024, 1024, 0)
    assert ig.validate_params("x", 1000, 700, 8)[1:] == (960, 640, 8)       # múltiplos de 64
    for bad in ((" ", None, None, None), ("x" * 2001, None, None, None), ("x", 100, None, None),
                ("x", None, 4096, None), ("x", None, None, 101)):
        with pytest.raises(ig.ImageGenError):
            ig.validate_params(*bad)


def test_extract_accepts_known_shapes_and_rejects_the_rest():
    assert ig.extract_image_b64({"image": PNG_B64}) == PNG_B64
    assert ig.extract_image_b64({"images": [PNG_B64]}) == PNG_B64
    assert ig.extract_image_b64({"image": "data:image/png;base64," + PNG_B64}) == PNG_B64
    for bad in ({}, {"response": "texto"}, {"error": "model does not support image generation"}, [], {"image": 5}):
        with pytest.raises(ig.ImageGenError):
            ig.extract_image_b64(bad)


def test_decode_png_rejects_non_png_and_huge():
    assert ig.decode_png(PNG_B64) == PNG
    with pytest.raises(ig.ImageGenError):
        ig.decode_png(base64.b64encode(b"<html>no soy png</html>").decode())
    with pytest.raises(ig.ImageGenError):
        ig.decode_png(PNG_B64, max_bytes=10)


def test_build_request_seed_and_steps():
    b = ig.build_request("m", "p", 512, 512, 0, None)
    assert "steps" not in b and "options" not in b and b["stream"] is False
    b = ig.build_request("m", "p", 512, 512, 8, 7)
    assert b["steps"] == 8 and b["options"] == {"seed": 7}


# ── API con un Ollama falso ────────────────────────────────────────────────
MODE = {"generate": "ok"}


class _H(BaseHTTPRequestHandler):
    def log_message(self, *a):  # silencio
        pass

    def _send(self, obj, code=200):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        if self.path.startswith("/api/tags"):
            return self._send({"models": [{"name": "chat:1"}, {"name": "img:1"}]})
        self._send({}, 404)

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n) or b"{}")
        if self.path.startswith("/api/show"):
            return self._send({"capabilities": ["image"] if body.get("model") == "img:1" else ["completion"]})
        if self.path.startswith("/api/generate"):
            if MODE["generate"] == "text":
                return self._send({"response": "solo texto"})
            return self._send({"image": PNG_B64, "seen": body})
        self._send({}, 404)


@pytest.fixture
def client(tmp_path, monkeypatch):
    srv = HTTPServer(("127.0.0.1", 0), _H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setenv("ANDROMEDA_OLLAMA_BASE_URL", f"http://127.0.0.1:{srv.server_port}")
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    MODE["generate"] = "ok"
    from fastapi.testclient import TestClient

    from app import create_app
    with TestClient(create_app()) as c:
        yield c, tmp_path
    srv.shutdown()


def test_models_lists_only_image_capable(client):
    c, _ = client
    j = c.get("/api/images/models").json()
    assert j["image_models"] == ["img:1"] and j["suggested"]


def test_generate_saves_png_and_serves_it_safely(client):
    c, tmp = client
    r = c.post("/api/images/generate", json={"prompt": "un gato astronauta", "width": 512, "height": 512})
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["model"] == "img:1" and j["saved"] is True and j["url"].startswith("/api/images/file/")
    f = c.get(j["url"])
    assert f.status_code == 200 and f.content == PNG
    assert f.headers["x-content-type-options"] == "nosniff" and "sandbox" in f.headers["content-security-policy"]
    assert len(list((tmp / "generated").glob("*.png"))) == 1


def test_incognito_leaves_nothing_on_disk(client):
    c, tmp = client
    j = c.post("/api/images/generate", json={"prompt": "secreto", "incognito": True}).json()
    assert j["saved"] is False and j["url"].startswith("data:image/png;base64,")
    assert not (tmp / "generated").exists()


def test_file_endpoint_rejects_traversal_and_unknown_names(client):
    c, _ = client
    for n in ("../secret.png", "abc.png", "0123456789abcdef.txt", "0123456789abcdef.png"):
        assert c.get(f"/api/images/file/{n}").status_code in (404, 422)


def test_generate_errors_are_readable(client):
    c, _ = client
    assert c.post("/api/images/generate", json={"prompt": "  "}).status_code == 422
    MODE["generate"] = "text"
    r = c.post("/api/images/generate", json={"prompt": "x"})
    assert r.status_code == 502 and "imagen" in r.json()["detail"]
