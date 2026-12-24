"""NEW-13 — Capacidad de visión medida por modelo/runtime/equipo (no por nombre de catálogo).

Todo simulado: el «runtime» es un Ollama falso (se sustituyen los puntos de acceso de routes/multimodal.py) y los modelos
contestan con un guion. No se descarga ni ejecuta ningún modelo real ni se usa la red.
"""
import asyncio
import base64
import io
import json
import re
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]


class FalsoOllama:
    """Runtime simulado: modelos instalados, capacidades declaradas y una respuesta por modelo."""

    def __init__(self):
        self.installed = {"llava:7b": ["completion", "vision"], "qwen3:8b": ["completion", "tools"],
                          "ciego-vision:1b": ["completion"], "mudo:1b": []}
        self.answers = {"llava:7b": "Red.", "mudo:1b": "no lo se"}
        self.version = "0.9.0"
        self.chats: list[dict] = []
        self.block = None                       # asyncio.Event: si existe, el chat espera (para probar cancelación)

    async def get(self, base, path, timeout=5.0):
        if path == "/api/tags":
            return {"models": [{"name": n} for n in self.installed]}
        if path == "/api/version":
            return {"version": self.version}
        raise AssertionError(path)

    async def post(self, base, path, payload, timeout=60.0):
        if path == "/api/show":
            return {"capabilities": self.installed[payload["model"]]}
        if path == "/api/chat":
            self.chats.append(payload)
            if self.block is not None:
                await self.block.wait()
            ans = self.answers.get(payload["model"], "")
            if payload["model"] == "llava:7b" and "jpeg" in self._fmt(payload):
                ans = "Blue"
            return {"message": {"content": ans}, "eval_count": 3, "prompt_eval_count": 40}
        raise AssertionError(path)

    @staticmethod
    def _fmt(payload):
        img = base64.b64decode(payload["messages"][0]["images"][0])
        return "jpeg" if img[:3] == b"\xff\xd8\xff" else "png"


@pytest.fixture
def cl(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    from fastapi.testclient import TestClient
    from app import create_app
    from app.routes import multimodal as rm
    fo = FalsoOllama()
    monkeypatch.setattr(rm, "_ollama_get", fo.get)
    monkeypatch.setattr(rm, "_ollama_post", fo.post)
    monkeypatch.setattr(rm, "_hw", lambda request: "equipo-A")
    app = create_app()
    from types import SimpleNamespace
    app.state.settings = SimpleNamespace(ollama_base_url="http://127.0.0.1:11434")
    c = TestClient(app)
    c.fo = fo
    return c


def _png_b64():
    from app.core.vision_profile import _png
    return base64.b64encode(_png((10, 200, 10))).decode()


def test_sin_medicion_nada_figura_como_soportado(cl):
    r = cl.get("/api/vision/models")
    assert r.status_code == 200
    d = r.json()
    por = {m["name"]: m for m in d["models"]}
    # llava declara visión y su nombre lo sugiere, pero sin medir aquí es «no verificado», nunca «soportado».
    assert por["llava:7b"]["status"] == "unverified" and por["llava:7b"]["declared"] is True
    assert "qwen3:8b" not in por                                   # ni declara ni lo sugiere el nombre
    assert all(s["status"] == "unverified" for s in d["suggestions"])  # el catálogo solo sugiere
    assert "supported" not in json.dumps(d)
    assert set(d["statuses"]) == {"verified", "failed", "unverified", "not_declared"}


def test_medicion_real_verifica_formatos_consumo_y_vale_solo_para_este_equipo(cl, monkeypatch):
    r = cl.post("/api/vision/measure", json={"model": "llava:7b"})
    assert r.status_code == 200, r.text
    m = r.json()["measurement"]
    assert r.json()["status"] == "verified" and m["measured_ok"]
    assert "image/png" in m["formats_ok"] and m["formats_failed"] == []
    assert m["runtime"] == "ollama/0.9.0" and m["hardware"] == "equipo-A"
    assert m["tokens"]["in"] > 0 and m["latency_ms"] >= 0 and m["output"] == "text"
    por = {x["name"]: x for x in cl.get("/api/vision/models").json()["models"]}
    assert por["llava:7b"]["status"] == "verified"
    # Otro equipo u otra versión del runtime: la medición no se hereda.
    from app.routes import multimodal as rm
    monkeypatch.setattr(rm, "_hw", lambda request: "equipo-B")
    assert {x["name"]: x for x in cl.get("/api/vision/models").json()["models"]}["llava:7b"]["status"] == "unverified"
    monkeypatch.setattr(rm, "_hw", lambda request: "equipo-A")
    cl.fo.version = "1.0.0"
    assert {x["name"]: x for x in cl.get("/api/vision/models").json()["models"]}["llava:7b"]["status"] == "unverified"
    assert len(cl.get("/api/vision/profile").json()["measurements"]) == 1


def test_modelo_no_compatible_medido_o_declarado_se_rechaza_sin_fallback(cl):
    # «mudo» no declara nada; medido aquí contesta mal → failed y analyze lo rechaza sin cambiar de modelo.
    r = cl.post("/api/vision/measure", json={"model": "mudo:1b"})
    assert r.status_code == 200 and r.json()["status"] == "failed"
    n = len(cl.fo.chats)
    r = cl.post("/api/vision/analyze", json={"image": _png_b64(), "model": "mudo:1b"})
    assert r.status_code == 409 and r.json()["error_key"] == "err.vision_model_incompatible"
    assert len(cl.fo.chats) == n                                   # no se ha mandado la imagen a otro modelo
    # Declarado sin visión por el runtime, sin medir → not_declared → 409.
    r = cl.post("/api/vision/analyze", json={"image": _png_b64(), "model": "ciego-vision:1b"})
    assert r.status_code == 409 and r.json()["capability"] == "not_declared"
    # No instalado → 404 con clave traducible (antes era un literal).
    r = cl.post("/api/vision/analyze", json={"image": _png_b64(), "model": "llava:34b"})
    assert r.status_code == 404 and r.json()["error_key"] == "err.vision_model_missing"
    # El chat tampoco elige un modelo de visión medido como fallido.
    from app.core import vision
    assert vision.measured_failed("mudo:1b") and not vision.measured_failed("llava:7b")


def test_medida_negativa_manda_sobre_el_nombre_en_el_chat(cl):
    cl.fo.answers["llava:7b"] = "Green"                            # contesta mal: el nombre dice «visión», la medida no
    assert cl.post("/api/vision/measure", json={"model": "llava:7b"}).json()["status"] == "failed"
    from app.core import vision
    assert vision.pick_vision_model(["llava:7b"]) is None
    assert vision.is_vision_model("llava:7b")                      # la heurística sigue igual; la medida la corrige


@pytest.mark.parametrize("img", ["", "%%%no-base64%%%", base64.b64encode(b"GIF8 esto no es una imagen").decode(),
                                 base64.b64encode(b"<svg xmlns='http://www.w3.org/2000/svg'/>").decode()])
def test_formatos_invalidos(cl, img):
    r = cl.post("/api/vision/analyze", json={"image": img, "model": "llava:7b"})
    assert r.status_code == 400
    assert r.json()["error_key"] in ("err.image_required", "err.vision_bad_image")
    assert cl.fo.chats == []


def test_privacidad_metadatos_saneados_y_nada_privado_en_el_almacen(cl, tmp_path):
    PIL = pytest.importorskip("PIL.Image")
    im = PIL.new("RGB", (20, 20), (1, 2, 3))
    exif = PIL.Exif()
    exif[0x013B] = "Autora Secreta"                                # Artist
    buf = io.BytesIO()
    im.save(buf, format="JPEG", exif=exif.tobytes())
    raw = buf.getvalue()
    assert b"Autora Secreta" in raw
    r = cl.post("/api/vision/analyze", json={"image": "data:image/jpeg;base64," + base64.b64encode(raw).decode(),
                                             "question": "pregunta privada", "model": "llava:7b"})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["capability"] == "unverified" and d["input"]["sanitized"] and d["input"]["format"] == "image/png"
    assert d["usage"]["eval_count"] == 3
    enviado = base64.b64decode(cl.fo.chats[-1]["messages"][0]["images"][0])
    assert b"Autora Secreta" not in enviado and enviado.startswith(b"\x89PNG")
    cl.post("/api/vision/measure", json={"model": "llava:7b"})
    store = (tmp_path / "datos" / "vision_profiles.json").read_text(encoding="utf-8")
    assert "pregunta privada" not in store and "base64" not in store and "Red." not in store


def test_cancelar_medicion_no_guarda_nada(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    from app.core import vision_profile as vp

    async def lenta(messages):
        await asyncio.sleep(30)
        return "red", {}

    async def run():
        t = asyncio.ensure_future(vp.measure(lenta, "llava:7b", runtime="ollama/x", hw="h", declared=True))
        await asyncio.sleep(0.05)
        t.cancel()
        with pytest.raises(asyncio.CancelledError):
            await t
    asyncio.run(run())
    assert vp.all_measurements() == []
    assert vp.status("llava:7b", declared=True, runtime="ollama/x", hw="h")["status"] == "unverified"


def test_cancelar_por_http_sin_medicion_en_curso(cl):
    assert cl.delete("/api/vision/measure", params={"model": "llava:7b"}).json()["status"] == "idle"
    assert cl.post("/api/vision/measure", json={}).json()["error_key"] == "err.vision_model_required"
    assert cl.post("/api/vision/measure", json={"model": "nada:1b"}).status_code == 404


def test_huella_de_equipo_estable_y_distinta():
    from app.core.vision_profile import hw_key
    a = {"os": "Linux", "cpu_model": "X", "ram_total_gb": 16.2, "gpus": [{"name": "G"}], "acceleration": "cuda"}
    assert hw_key(a) == hw_key(dict(a)) and hw_key(a) != hw_key({**a, "acceleration": "cpu"})
    assert hw_key(None) == "unknown"


def test_claves_de_error_en_los_seis_idiomas():
    src = (RAIZ / "backend/app/routes/multimodal.py").read_text(encoding="utf-8")
    claves = set(re.findall(r'"(err\.vision_[a-z_]+)"', src))
    assert len(claves) >= 6
    for lang in ("es", "en", "ca", "fr", "de", "zh"):
        txt = (RAIZ / f"frontend/src/i18n/{lang}.js").read_text(encoding="utf-8")
        for k in claves:
            assert f"'{k}'" in txt, (lang, k)
