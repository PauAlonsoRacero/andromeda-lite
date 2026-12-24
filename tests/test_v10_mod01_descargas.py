"""MOD-01 (Plan Maestro v10): descargas de modelos cancelables, sin duplicados y con estado que sobrevive a navegar."""
import asyncio
import json
import time
from pathlib import Path

import pytest

from app.core import model_pulls as mp

RAIZ = Path(__file__).resolve().parents[1]


class _Resp:
    def __init__(self, lineas, pausa):
        self.lineas, self.pausa = lineas, pausa

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def aiter_lines(self):
        for ln in self.lineas:
            await asyncio.sleep(self.pausa)
            yield ln


class _Cliente:
    def __init__(self, lineas, pausa=0.01):
        self.lineas, self.pausa = lineas, pausa

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    def stream(self, method, url, json=None):
        return _Resp(self.lineas, self.pausa)


def _lineas(n=20, total=100 * 2**20, final=True):
    out = [json.dumps({"status": "pulling manifest"})]
    for i in range(1, n + 1):
        out.append(json.dumps({"status": "pulling abc", "digest": "sha256:abc", "total": total, "completed": total * i // n}))
    if final:
        out += [json.dumps({"status": "verifying sha256 digest"}), json.dumps({"status": "success"})]
    return out


@pytest.fixture(autouse=True)
def _limpio(monkeypatch):
    from app.core import netpolicy
    monkeypatch.setattr(mp, "_jobs", {})
    monkeypatch.setattr(netpolicy.policy, "_forced_offline", False)


def test_descarga_completa_con_velocidad_y_eta():
    async def _go():
        listo = []
        job, nuevo = mp.start("m:1", "http://ollama", on_success=lambda: listo.append(1),
                              client_factory=lambda: _Cliente(_lineas()))
        await asyncio.sleep(0.12)
        intermedio = job.public()
        await job._task
        return job, nuevo, intermedio, listo
    job, nuevo, inter, listo = asyncio.run(_go())
    assert nuevo and job.status == "done" and job.pct == 100 and listo == [1]
    assert inter["status"] == "downloading" and inter["speed_bps"] > 0 and inter["eta_s"] is not None


def test_sin_duplicados():
    async def _go():
        a, n1 = mp.start("m:1", "x", client_factory=lambda: _Cliente(_lineas(), 0.05))
        b, n2 = mp.start("m:1", "x", client_factory=lambda: _Cliente(_lineas(), 0.05))
        mp.cancel(a.id)
        await asyncio.gather(a._task, return_exceptions=True)
        return a, b, n1, n2
    a, b, n1, n2 = asyncio.run(_go())
    assert n1 and not n2 and a is b and len(mp._jobs) == 1


def test_cancelar_en_menos_de_2_segundos_y_queda_marcada():
    async def _go():
        job, _ = mp.start("grande:70b", "x", client_factory=lambda: _Cliente(_lineas(10_000), 0.05))
        await asyncio.sleep(0.2)
        t0 = time.monotonic()
        assert mp.cancel(job.id)
        await asyncio.gather(job._task, return_exceptions=True)
        return job, time.monotonic() - t0
    job, dur = asyncio.run(_go())
    assert dur < 2.0 and job.status == "cancelled" and "reanuda" in job.note and job.pct < 100


def test_errores_traducibles():
    async def _go():
        job, _ = mp.start("no:existe", "x", client_factory=lambda: _Cliente([json.dumps({"error": "pull model manifest: file does not exist"})]))
        await asyncio.gather(job._task, return_exceptions=True)
        return job
    job = asyncio.run(_go())
    assert job.status == "error" and job.error_key == "err.pull_not_found"


def test_sin_red_no_descarga(monkeypatch):
    from app.core import netpolicy
    monkeypatch.setattr(netpolicy.policy, "_forced_offline", True)
    llamadas = []

    def _f():
        llamadas.append(1)
        return _Cliente(_lineas())

    async def _go():
        job, _ = mp.start("m:1", "x", client_factory=_f)
        await asyncio.gather(job._task, return_exceptions=True)
        return job
    job = asyncio.run(_go())
    assert job.status == "error" and job.error_key == "err.offline_mode" and llamadas == []


def test_cortada_sin_success_no_cuenta_como_terminada():
    async def _go():
        job, _ = mp.start("m:1", "x", client_factory=lambda: _Cliente(_lineas(5, final=False)))
        await asyncio.gather(job._task, return_exceptions=True)
        return job
    assert asyncio.run(_go()).status == "error"


@pytest.mark.asyncio
async def test_api_listar_y_cancelar(app_client, monkeypatch):
    orig = mp.start

    def _start(model, base, **k):
        return orig(model, base, client_factory=lambda: _Cliente(_lineas(10_000), 0.05))
    monkeypatch.setattr(mp, "start", _start)
    r = (await app_client.post("/api/models/pull", json={"model_name": "qwen3:8b"})).json()
    again = (await app_client.post("/api/models/pull", json={"model_name": "qwen3:8b"})).json()
    assert again["id"] == r["id"] and again["new"] is False
    lst = (await app_client.get("/api/models/pulls")).json()
    assert lst["active"] == 1 and lst["pulls"][0]["model"] == "qwen3:8b"
    assert (await app_client.post(f"/api/models/pull/{r['id']}/cancel")).json()["cancelled"] is True
    await asyncio.sleep(0.1)
    prog = (await app_client.get("/api/models/pull-progress/qwen3:8b")).json()
    assert prog["status"] == "cancelled" and prog["pct"] == -1
    assert (await app_client.post("/api/models/pull", json={"model_name": "a; rm -rf ~"})).status_code == 400


def test_la_interfaz_usa_un_almacen_global():
    """El estado vive en stores/pulls.js (sobrevive a cambiar de pestaña) y ninguna pantalla hace su propio sondeo."""
    store = (RAIZ / "frontend/src/stores/pulls.js").read_text(encoding="utf-8")
    assert ("clearInterval" in store or "clearTimeout" in store) and "/api/models/pulls" in store and "MAX_RETRIES" in store
    for c in ("ModelExplorer.jsx", "Start.jsx", "PowerPack.jsx", "EmbeddingsLibrary.jsx"):   # BOOT-04: Onboarding → Start
        src = (RAIZ / "frontend/src/components" / c).read_text(encoding="utf-8")
        assert "pull-progress" not in src, c
        assert "stores/pulls.js" in src, c
