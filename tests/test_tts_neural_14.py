"""Voz neuronal local (Piper): instalación con consentimiento y verificación, síntesis, y rutas. Con un servidor que imita GitHub y
Hugging Face y un «piper» de pega (un script que devuelve PCM). NO prueba voces ni calidad reales."""
import hashlib
import http.server
import io
import json
import os
import sys
import tarfile
import threading
import time
import wave

import pytest

from app.media import tts_neural as tts

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="el piper de pega es un script de shell")
VID = "es_ES-davefx-medium"
PCM = b"\x01\x00" * 4000                      # 4000 muestras de 16 bit
VOICE_JSON = json.dumps({"audio": {"sample_rate": 16000}}).encode()
VOICE_ONNX = b"onnx" * 30000


def _fake_engine_tar() -> bytes:
    buf = io.BytesIO()
    script = ("#!/bin/sh\n# piper de pega: lee stdin y devuelve PCM; guarda los argumentos para que el test los vea\n"
              "cat > /dev/null\nprintf '%s ' \"$@\" > \"$(dirname \"$0\")/args.txt\"\n"
              "[ -f \"$(dirname \"$0\")/fail\" ] && { echo 'boom' >&2; exit 3; }\n"
              "head -c 8000 /dev/zero | tr '\\0' '\\001'\n")
    with tarfile.open(fileobj=buf, mode="w:gz") as t:
        data = script.encode()
        ti = tarfile.TarInfo("piper/piper"); ti.size = len(data); ti.mode = 0o755
        t.addfile(ti, io.BytesIO(data))
    return buf.getvalue()


ENGINE_TAR = _fake_engine_tar()


@pytest.fixture
def fake(tmp_path, monkeypatch):
    state = {"bad_sha": False, "hits": [], "slow": False}
    asset = tts.ENGINE[tts.platform_key()][0]
    path = tts.CATALOG[VID]["path"]

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a): pass

        def _send(self, b):
            self.send_response(200); self.send_header("content-length", str(len(b))); self.end_headers()
            for i in range(0, len(b), 40_000):
                self.wfile.write(b[i:i + 40_000])
                if state["slow"]:
                    time.sleep(0.2)

        def do_GET(self):
            state["hits"].append(self.path)
            if self.path.endswith(f"/tree/main/{path}"):
                files = {f"{VID}.onnx": VOICE_ONNX, f"{VID}.onnx.json": VOICE_JSON}
                tree = [{"type": "file", "path": f"{path}/{n}", "size": len(b), "lfs": {"oid": ("0" * 64) if (state["bad_sha"] and n.endswith(".onnx")) else hashlib.sha256(b).hexdigest()}}
                        for n, b in files.items()]
                self._send(json.dumps(tree).encode()); return
            if self.path.endswith(asset):
                self._send(ENGINE_TAR); return
            if self.path.endswith(f"{VID}.onnx"):
                self._send(VOICE_ONNX); return
            if self.path.endswith(f"{VID}.onnx.json"):
                self._send(VOICE_JSON); return
            self.send_response(404); self.end_headers()

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_port}"
    monkeypatch.setenv("ANDROMEDA_HF_BASE", base)
    monkeypatch.setenv("ANDROMEDA_PIPER_BASE", base + "/gh")
    monkeypatch.setenv("ANDROMEDA_PIPER_SHA256", hashlib.sha256(ENGINE_TAR).hexdigest())
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("ANDROMEDA_TTS_DIR", raising=False)
    tts._reset()
    yield state
    srv.shutdown()


@pytest.fixture
def client(tmp_path, monkeypatch, fake):
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    from fastapi.testclient import TestClient

    from app import create_app
    with TestClient(create_app()) as c:
        yield c, tmp_path


def _wait(c, want, secs=20):
    end = time.time() + secs
    while time.time() < end:
        j = c.get("/api/voice/tts").json()
        if j["job"]["status"] in want:
            return j
        time.sleep(0.05)
    raise AssertionError(c.get("/api/voice/tts").json())


def _install(c):
    assert c.post("/api/voice/tts/install", json={"voice": VID, "consent": True}).status_code == 202
    return _wait(c, {"ready", "error"})


def test_catalogo_cubre_los_seis_idiomas_y_los_hashes_del_motor_son_sha256():
    assert {v["lang"] for v in tts.CATALOG.values()} == {"es", "en", "de", "zh", "fr", "ca"}
    for asset, sha, mb in tts.ENGINE.values():
        assert len(sha) == 64 and int(sha, 16) >= 0 and mb > 0 and asset.startswith("piper_")


def test_sin_consentimiento_no_se_descarga_nada(client, fake):
    c, tmp = client
    for body in ({}, {"voice": VID}, {"voice": VID, "consent": "yes"}, {"voice": VID, "consent": False}):
        assert c.post("/api/voice/tts/install", json=body).status_code == 422
    assert c.post("/api/voice/tts/install", json={"voice": "inventada", "consent": True}).status_code == 422
    assert fake["hits"] == [] and not (tmp / "tts").exists()


def test_instala_motor_y_voz_verificados_y_se_puede_sintetizar(client, fake):
    c, tmp = client
    j = c.get("/api/voice/tts").json()
    assert j["engine"]["installed"] is False and len(j["voices"]) == 6 and j["hf_host"] == "127.0.0.1"
    assert c.post("/api/voice/speak", json={"text": "hola", "lang": "es"}).status_code == 404       # sin voz: avisa
    j = _install(c)
    assert j["job"]["status"] == "ready" and j["engine"]["installed"] is True
    assert [v["id"] for v in j["voices"] if v["installed"]] == [VID]
    assert not (tmp / "tts" / ".partial").exists()
    assert c.post("/api/voice/tts/install", json={"voice": VID, "consent": True}).status_code == 409     # ya instalada
    r = c.post("/api/voice/speak", json={"text": "Hola, ¿qué tal?", "lang": "es-ES", "rate": 1.25})
    assert r.status_code == 200 and r.headers["content-type"] == "audio/wav"
    with wave.open(io.BytesIO(r.content)) as w:
        assert w.getframerate() == 16000 and w.getnchannels() == 1 and w.getsampwidth() == 2 and w.getnframes() == 4000
    args = (tmp / "tts" / "piper" / "args.txt").read_text()
    assert "--output_raw" in args and "--length_scale 0.8" in args and f"{VID}.onnx" in args       # 1/1.25 = 0.8
    assert any(x["purpose"] == "tts-engine" and x["allowed"] for x in c.get("/api/network/log").json()["connections"])


def test_descarga_corrupta_no_deja_nada(client, fake):
    c, tmp = client
    fake["bad_sha"] = True
    j = _install(c)
    assert j["job"]["status"] == "error" and "SHA-256" in j["job"]["error"]
    assert not tts.voice_installed(tmp, VID) and not (tmp / "tts" / ".partial").exists()


def test_motor_con_suma_incorrecta_se_rechaza(client, fake, monkeypatch):
    c, tmp = client
    monkeypatch.setenv("ANDROMEDA_PIPER_SHA256", "f" * 64)
    j = _install(c)
    assert j["job"]["status"] == "error" and not (tmp / "tts" / "piper").exists()


def test_sin_red_no_descarga(client, fake):
    from app.core.netpolicy import policy
    c, _ = client
    policy.set_offline(True)
    try:
        r = c.post("/api/voice/tts/install", json={"voice": VID, "consent": True})
        assert r.status_code == 409 and "Sin red" in r.json()["detail"] and fake["hits"] == []
    finally:
        policy.set_offline(None)


def test_cancelar_no_deja_restos(client, fake):
    c, tmp = client
    fake["slow"] = True
    c.post("/api/voice/tts/install", json={"voice": VID, "consent": True})
    _wait(c, {"downloading"})
    assert c.post("/api/voice/tts/install", json={"voice": VID, "consent": True}).status_code == 409     # una a la vez
    assert c.post("/api/voice/tts/cancel").json() == {"cancelled": True}
    _wait(c, {"cancelled"})
    assert not (tmp / "tts" / ".partial").exists() and not tts.voice_installed(tmp, VID)


def test_errores_de_sintesis_son_claros(client, fake):
    c, tmp = client
    _install(c)
    assert c.post("/api/voice/speak", json={"text": "", "lang": "es"}).status_code == 422
    assert c.post("/api/voice/speak", json={"text": "x" * (tts.MAX_TEXT + 1), "lang": "es"}).status_code == 422
    assert c.post("/api/voice/speak", json={"text": "hola", "lang": "es", "rate": "rápido"}).status_code == 422
    assert c.post("/api/voice/speak", json={"text": "hola", "lang": "en"}).status_code == 404          # solo hay voz en español
    (tmp / "tts" / "piper" / "fail").write_text("1")
    r = c.post("/api/voice/speak", json={"text": "hola", "lang": "es"})
    assert r.status_code == 422 and "boom" in r.json()["detail"]


def test_borrar_voz_y_borrar_todo(client, fake):
    c, tmp = client
    _install(c)
    assert c.delete("/api/voice/tts/voice/inventada").status_code == 404
    assert c.delete(f"/api/voice/tts/voice/{VID}").json() == {"removed": True}
    assert not tts.voice_installed(tmp, VID) and tts.engine_bin(tmp) is not None
    assert c.delete("/api/voice/tts").json() == {"removed": True} and not (tmp / "tts").exists()


def test_el_archivo_del_motor_no_puede_escapar_de_su_carpeta(tmp_path):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as t:
        ti = tarfile.TarInfo("../fuera.txt"); ti.size = 1
        t.addfile(ti, io.BytesIO(b"x"))
    arc = tmp_path / "x.tar.gz"; arc.write_bytes(buf.getvalue())
    with pytest.raises(RuntimeError, match="no permitida"):
        tts._safe_extract(arc, tmp_path / "dest")
    assert not (tmp_path / "fuera.txt").exists()


def test_la_csp_permite_audio_desde_blob_para_reproducir_la_voz():
    from app.middleware_security import content_security_policy
    assert "media-src 'self' blob:" in content_security_policy("<html></html>")
