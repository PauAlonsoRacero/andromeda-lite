"""1.3 — dictado local: selección de motor, límites, borrado del audio y API (con motor falso)."""
from pathlib import Path

import pytest

from app.media import voice as v


class Fake:
    name = "fake"

    def __init__(self, ok=True, text="hola mundo"):
        self._ok, self._text, self.seen = ok, text, []

    def available(self):
        return (self._ok, "" if self._ok else "no instalado")

    def transcribe(self, path, language):
        self.seen.append((Path(path).exists(), language, Path(path).read_bytes()))
        return self._text


def test_pick_first_available_or_reasons(tmp_path):
    a, b = Fake(False), Fake(True)
    assert v.pick(tmp_path, [a, b])[0] is b
    eng, reasons = v.pick(tmp_path, [a])
    assert eng is None and reasons == ["fake: no instalado"]


def test_default_engines_unavailable_without_install(tmp_path, monkeypatch):
    monkeypatch.delenv("ANDROMEDA_WHISPER_MODEL", raising=False)
    monkeypatch.delenv("ANDROMEDA_WHISPER_BIN", raising=False)
    eng, reasons = v.pick(tmp_path)
    if eng is None:                       # en un equipo con whisper instalado esto no aplica
        assert len(reasons) == 2


def test_transcribe_bytes_deletes_audio_even_on_error(tmp_path):
    f = Fake()
    assert v.transcribe_bytes(f, b"abc", "es", tmp_path / "t") == "hola mundo"
    assert f.seen[0][0] is True and f.seen[0][2] == b"abc"
    assert list((tmp_path / "t").iterdir()) == []

    class Boom(Fake):
        def transcribe(self, path, language):
            raise RuntimeError("fallo")
    with pytest.raises(RuntimeError):
        v.transcribe_bytes(Boom(), b"abc", None, tmp_path / "t")
    assert list((tmp_path / "t").iterdir()) == []


def test_transcribe_bytes_limits(tmp_path):
    with pytest.raises(v.VoiceError):
        v.transcribe_bytes(Fake(), b"", None, tmp_path)
    with pytest.raises(v.VoiceError):
        v.transcribe_bytes(Fake(), b"x" * (v.MAX_BYTES + 1), None, tmp_path)


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    monkeypatch.delenv("ANDROMEDA_WHISPER_MODEL", raising=False)
    from fastapi.testclient import TestClient

    from app import create_app
    app = create_app()
    with TestClient(app) as c:
        yield c, app, tmp_path


def test_api_status_and_503_without_engine(client):
    c, app, _ = client
    app.state.voice_engines = [Fake(False)]
    j = c.get("/api/voice/status").json()
    assert j["stt"]["available"] is False and j["tts"] == "system" and j["stt"]["reasons"]
    r = c.post("/api/voice/transcribe", files={"audio": ("a.webm", b"x", "audio/webm")})
    assert r.status_code == 503 and "no está disponible" in r.json()["detail"]


def test_api_transcribe_ok_language_and_cleanup(client):
    c, app, tmp = client
    f = Fake(True, "buenos días")
    app.state.voice_engines = [f]
    r = c.post("/api/voice/transcribe?language=es", files={"audio": ("a.wav", b"RIFFdata", "audio/wav")})
    assert r.status_code == 200 and r.json() == {"text": "buenos días", "provider": "fake"}
    assert f.seen[0][1] == "es"
    assert not list((tmp / "tmp").glob("*"))
    assert c.post("/api/voice/transcribe?language=xx", files={"audio": ("a.wav", b"x", "audio/wav")}).status_code == 422
    assert c.post("/api/voice/transcribe", files={"audio": ("a.webm", b"", "audio/webm")}).status_code == 422
    big = c.post("/api/voice/transcribe", files={"audio": ("a.webm", b"x" * (v.MAX_BYTES + 5), "audio/webm")})
    assert big.status_code in (413, 422)             # demasiado largo (lo corta el middleware o el endpoint)
    assert c.post("/api/voice/transcribe", content=b"x", headers={"content-type": "audio/webm"}).status_code == 415   # la regla F21 sigue vigente


# ── Instalación del modelo con consentimiento (servidor Hugging Face falso) ──────────────
import hashlib  # noqa: E402
import http.server  # noqa: E402
import json  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402

from app.media import voice_install as vi  # noqa: E402

FILES = {"config.json": b'{"a":1}', "model.bin": b"M" * 300_000, "tokenizer.json": b"{}", "vocabulary.txt": b"x\ny\n",
         ".gitattributes": b"*", "README.md": b"# r"}


@pytest.fixture
def fake_hf(monkeypatch):
    state = {"bad_sha": False, "slow": False, "hits": []}

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a): pass

        def do_GET(self):
            state["hits"].append(self.path)
            if self.path.endswith("/tree/main"):
                tree = []
                for n, b in FILES.items():
                    e = {"type": "file", "path": n, "size": len(b)}
                    if n == "model.bin":
                        e["lfs"] = {"oid": ("0" * 64) if state["bad_sha"] else hashlib.sha256(b).hexdigest()}
                    tree.append(e)
                body = json.dumps(tree).encode()
                self.send_response(200); self.send_header("content-length", str(len(body))); self.end_headers(); self.wfile.write(body)
                return
            name = self.path.rsplit("/", 1)[-1]
            if name in FILES:
                b = FILES[name]
                self.send_response(200); self.send_header("content-length", str(len(b))); self.end_headers()
                for i in range(0, len(b), 50_000):
                    self.wfile.write(b[i:i + 50_000])
                    if state["slow"]:
                        time.sleep(0.2)
                return
            self.send_response(404); self.end_headers()

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setenv("ANDROMEDA_HF_BASE", f"http://127.0.0.1:{srv.server_port}")
    yield state
    srv.shutdown()


def _wait(c, want, secs=10):
    end = time.time() + secs
    while time.time() < end:
        j = c.get("/api/voice/model").json()
        if j["job"]["status"] in want:
            return j
        time.sleep(0.05)
    raise AssertionError(c.get("/api/voice/model").json())


def test_install_needs_explicit_consent(client, fake_hf):
    c, _, tmp = client
    vi._reset()
    assert c.post("/api/voice/model/install", json={}).status_code == 422
    assert c.post("/api/voice/model/install", json={"consent": "yes"}).status_code == 422
    assert c.post("/api/voice/model/install", json={"consent": False}).status_code == 422
    assert fake_hf["hits"] == [] and not (tmp / "models").exists()
    assert c.post("/api/voice/model/install", json={"consent": True, "model": "gigante"}).status_code == 422


def test_install_downloads_verifies_and_lands(client, fake_hf):
    c, _, tmp = client
    vi._reset()
    j = c.get("/api/voice/model").json()
    assert j["installed"] is False and {m["id"] for m in j["models"]} == {"tiny", "base", "small"} and j["host"] == "127.0.0.1"
    assert c.post("/api/voice/model/install", json={"consent": True}).status_code == 202
    j = _wait(c, {"ready", "error"})
    assert j["job"]["status"] == "ready" and j["job"]["progress"] == 100 and j["installed"] is True
    d = tmp / "models" / "whisper"
    assert (d / "model.bin").read_bytes() == FILES["model.bin"] and (d / "config.json").exists()
    assert not (d / ".gitattributes").exists() and not (d / "README.md").exists()
    assert not (tmp / "models" / "whisper.partial").exists()
    assert c.post("/api/voice/model/install", json={"consent": True}).status_code == 409      # ya instalado
    assert any(x["purpose"] == "voice-model" and x["allowed"] for x in c.get("/api/network/log").json()["connections"])
    # El motor real exige model.bin: con el modelo puesto, solo falta el paquete
    assert vi.installed(tmp)
    assert c.delete("/api/voice/model").json() == {"removed": True} and not d.exists()


def test_install_rejects_corrupt_download_and_leaves_nothing(client, fake_hf):
    c, _, tmp = client
    vi._reset()
    fake_hf["bad_sha"] = True
    c.post("/api/voice/model/install", json={"consent": True})
    j = _wait(c, {"ready", "error"})
    assert j["job"]["status"] == "error" and "SHA-256" in j["job"]["error"]
    assert not (tmp / "models" / "whisper").exists() and not (tmp / "models" / "whisper.partial").exists()


def test_install_blocked_when_offline(client, fake_hf):
    from app.core.netpolicy import policy
    c, _, _ = client
    vi._reset()
    policy.set_offline(True)
    try:
        r = c.post("/api/voice/model/install", json={"consent": True})
        assert r.status_code == 409 and "Sin red" in r.json()["detail"]
        assert fake_hf["hits"] == []
    finally:
        policy.set_offline(None)


def test_install_can_be_cancelled_without_leftovers(client, fake_hf):
    c, _, tmp = client
    vi._reset()
    fake_hf["slow"] = True
    c.post("/api/voice/model/install", json={"consent": True})
    _wait(c, {"downloading"})
    assert c.post("/api/voice/model/install", json={"consent": True}).status_code == 409     # una a la vez
    assert c.post("/api/voice/model/cancel").json() == {"cancelled": True}
    j = _wait(c, {"cancelled"})
    assert j["installed"] is False
    assert not (tmp / "models" / "whisper").exists() and not (tmp / "models" / "whisper.partial").exists()


def test_install_only_accepts_json_bodies(client):
    """La regla F21 (solo JSON o multipart) también vale para estas rutas."""
    c, _, _ = client
    assert c.post("/api/voice/model/install", content=b"x", headers={"content-type": "text/plain"}).status_code == 415
