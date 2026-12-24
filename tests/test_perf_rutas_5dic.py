"""Auditoría de rendimiento 5-dic: las rutas que preguntaban a Ollama modelo a modelo ahora lo hacen en paralelo (y conservan el orden)."""
import asyncio
import os
import time
from types import SimpleNamespace

import pytest

N, RETRASO = 8, 0.05


@pytest.fixture
def app_(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    from fastapi.testclient import TestClient

    from app import create_app
    app = create_app()
    app.state.settings = SimpleNamespace(ollama_base_url="http://127.0.0.1:11434")
    return TestClient(app)


class _Pico:
    """Cuántas esperas coinciden a la vez: dice si van en paralelo sin depender de lo cargada que esté la máquina."""
    def __init__(self):
        self.ahora = self.pico = 0

    async def espera(self):
        self.ahora += 1
        self.pico = max(self.pico, self.ahora)
        await asyncio.sleep(RETRASO)
        self.ahora -= 1


def test_vision_models_pregunta_en_paralelo(app_, monkeypatch):
    from app.routes import multimodal as rm
    nombres = [f"m{i}:7b" for i in range(N)]
    llamadas, p = [], _Pico()

    async def get(base, path, timeout=5.0):
        return {"models": [{"name": n} for n in nombres]} if path == "/api/tags" else {"version": "0.9.0"}

    async def post(base, path, payload, timeout=60.0):
        llamadas.append(payload["model"])
        await p.espera()
        return {"capabilities": ["completion", "vision"] if payload["model"] == "m3:7b" else ["completion"]}
    monkeypatch.setattr(rm, "_ollama_get", get)
    monkeypatch.setattr(rm, "_ollama_post", post)
    monkeypatch.setattr(rm, "_hw", lambda request: "eq")
    r = app_.get("/api/vision/models")
    assert r.status_code == 200 and sorted(llamadas) == sorted(nombres)
    assert [m["name"] for m in r.json()["models"]] == ["m3:7b"]
    assert p.pico > 1, "sigue en serie"


def test_images_models_en_paralelo_y_con_el_orden_de_tags(app_, monkeypatch):
    import httpx

    nombres, p = [f"i{i}" for i in range(N)], _Pico()

    class Resp:
        def __init__(self, d):
            self._d = d

        def json(self):
            return self._d

    class Cliente:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, url, timeout=None):
            return Resp({"models": [{"name": n} for n in nombres]})

        async def post(self, url, json=None, timeout=None):
            await p.espera()
            return Resp({"capabilities": ["image"] if json["model"] in ("i2", "i5") else ["completion"]})
    monkeypatch.setattr(httpx, "AsyncClient", Cliente)
    r = app_.get("/api/images/models")
    assert r.status_code == 200 and r.json()["image_models"] == ["i2", "i5"]
    assert p.pico > 1, "sigue en serie"


def test_processes_marca_los_propios_y_no_duplica():
    from app.routes import sysmon
    r = asyncio.run(sysmon.processes())
    import json
    ps = json.loads(r.body)["processes"]
    pids = [p["pid"] for p in ps]
    assert len(pids) == len(set(pids)) and any(p["pid"] == os.getpid() and p["mine"] for p in ps)
