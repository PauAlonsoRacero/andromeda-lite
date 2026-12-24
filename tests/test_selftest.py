"""La «Prueba» automática: arranca, recorre la app, no deja basura y genera el informe."""
import time
from pathlib import Path

from fastapi.testclient import TestClient

from app import create_app


def test_prueba_completa_sin_ollama_genera_informe(monkeypatch, tmp_path):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    with TestClient(create_app()) as c:
        r = c.post("/api/diagnostics/selftest", json={"passes": 1, "scope": "rapida"})
        assert r.status_code == 200 and r.json()["status"] in ("starting", "running")
        assert c.post("/api/diagnostics/selftest", json={}).status_code == 409          # ya hay una en marcha
        t0, v = time.time(), {}
        # Sin Ollama, cada conexión rechazada tarda unos 2 s en Windows (en Linux y macOS es inmediata): unos 150 s en total.
        while time.time() - t0 < 280:
            v = c.get("/api/diagnostics/selftest").json()
            if v["status"] in ("done", "error", "cancelled"):
                break
            time.sleep(0.5)
        assert v["status"] == "done", v
        assert v["done"] > 50, (v["done"], [(r["group"], r["name"], r["status"], r["error"]) for r in v["results"]][:30])
        assert v["report"]["md"].endswith(".md")
        md = c.get("/api/diagnostics/selftest/report").text
        assert "# Informe de la Prueba" in md and "## Hallazgos" in md and "## Entorno" in md
        js = c.get("/api/diagnostics/selftest/report", params={"fmt": "json"}).json()
        assert js["pasos"] and js["entorno"]["sistema"]
        grupos = {p["group"] for p in js["pasos"]}
        assert {"Sistema", "Barrido GET", "Memoria", "Archivos", "Consola"} <= grupos
        # memoria/archivos/RAG se prueban con datos etiquetados que se borran
        mem = next(p for p in js["pasos"] if p["name"].startswith("Almacén temporal"))
        assert mem["status"] in ("ok", "warn", "fail") and "hechos" in mem["metrics"]
        assert c.get("/api/diagnostics/selftest/reports").json()["reports"]
        assert "__selftest__" not in c.get("/api/memory/list").text


def test_prueba_cobertura_y_guardado_en_descargas(monkeypatch, tmp_path):
    """Informe con cobertura de la API; y «descargar» copia a Descargas sin navegar (en escritorio un <a download> atrapa al usuario)."""
    from pathlib import Path
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "data"))
    home = tmp_path / "home"
    (home / "Downloads").mkdir(parents=True)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    with TestClient(create_app()) as c:
        c.post("/api/diagnostics/selftest", json={"passes": 1, "scope": "rapida"})
        t0, v = time.time(), {}
        while time.time() - t0 < 280:
            v = c.get("/api/diagnostics/selftest").json()
            if v["status"] in ("done", "error", "cancelled"):
                break
            time.sleep(0.5)
        assert v["status"] == "done", v
        js = c.get("/api/diagnostics/selftest/report", params={"fmt": "json"}).json()
        cob = js["cobertura"]
        assert cob["total"] > 250 and cob["probadas"] > 250 and cob["pct"] >= 95, ({k: cob[k] for k in ("total", "probadas", "omitidas", "sin_cubrir", "pct")}, [o["op"] for o in cob["detalle_sin_cubrir"]])
        # cada operación omitida lleva su motivo; lo no cubierto se limita a lo que exige un LLM
        assert all(o["motivo"] for o in cob["detalle_omitidas"])
        assert len(cob["detalle_sin_cubrir"]) <= 6, [o["op"] for o in cob["detalle_sin_cubrir"]]
        assert not [o for o in cob["detalle_probadas"] if o.get("errores_5xx")], [o["op"] for o in cob["detalle_probadas"] if o.get("errores_5xx")]
        grupos = {p["group"] for p in js["pasos"]}
        assert {"GET con parámetros", "Robustez entradas", "Ajustes", "Chats", "Skills", "Archivos", "Documentos", "Tareas y registro", "Código", "Agente"} <= grupos
        assert "## Cobertura de la API" in c.get("/api/diagnostics/selftest/report").text
        # guardar en Descargas
        r = c.post("/api/diagnostics/selftest/save", json={"fmt": "all"})
        assert r.status_code == 200 and r.json()["saved"] and len(r.json()["paths"]) == 2, r.text
        assert all(Path(p).is_file() and Path(p).parent == home / "Downloads" for p in r.json()["paths"])
        assert c.post("/api/diagnostics/selftest/save", json={"fmt": "md"}).json()["paths"][0] != r.json()["paths"][0]   # nombre único


# ── Módulos de la Prueba añadidos en la ronda 3-6 (T0 / T0b), en modo simulado y sin Ollama ──────────────
import asyncio
from types import SimpleNamespace

import pytest

from app.observability import selftest_escala, selftest_interfaz, selftest_memoria, selftest_seguridad
from app.observability.selftest import Skip


class _RunFalso:
    def __init__(self):
        self.total_est, self.extra, self.scope, self.pasos = 0, {}, "rapida", []

    async def step(self, group, name, fn, *, timeout=120.0):
        try:
            r = await asyncio.wait_for(fn(), timeout)
            self.pasos.append((group, name, (r or {}).get("status", "ok")))
        except Skip:
            self.pasos.append((group, name, "skip"))
        except Exception as exc:                                         # un paso no debe lanzar fuera de Skip
            self.pasos.append((group, name, f"EXC {type(exc).__name__}: {exc}"))


class _ClienteFalso:
    async def get(self, url, **kw):
        return SimpleNamespace(status_code=404, json=lambda: {}, text="")

    async def post(self, url, **kw):
        return SimpleNamespace(status_code=404, json=lambda: {}, text="")


def _ctx_falso():
    run = _RunFalso()
    x = SimpleNamespace(run=run, c=_ClienteFalso(), base="http://127.0.0.1:1", llms=[], embeds=[], ollama_ok=False,
                        active=None, search_ok=True)
    return run, x


@pytest.mark.parametrize("modulo,funcion,grupo,pasos", [
    (selftest_memoria, "memoria_unificada", "Memoria unificada", 1),
    (selftest_seguridad, "seguridad", "Seguridad y privacidad", 6),
    (selftest_escala, "escala", "Escalado por modelo", 6),
    (selftest_interfaz, "interfaz", "Fluidez y estimaciones", 3),
])
def test_modulos_nuevos_de_la_prueba_se_ejecutan_sin_excepciones(modulo, funcion, grupo, pasos, monkeypatch):
    monkeypatch.delenv("ANDROMEDA_ALLOW_SHELL", raising=False)
    assert modulo.GROUP == grupo
    run, x = _ctx_falso()
    asyncio.run(getattr(modulo, funcion)(x))
    malos = [p for p in run.pasos if p[2].startswith("EXC")]
    assert not malos, malos
    assert run.pasos and all(p[0] == grupo for p in run.pasos)
    assert run.total_est >= len(run.pasos)


def test_modulos_nuevos_estan_enlazados_en_el_orden_pedido():
    src = (Path(__file__).resolve().parents[1] / "backend/app/diagnostics/selftest_flow.py").read_text(encoding="utf-8")
    orden = [src.index(f"await {n}(x)") for n in ("modelos", "memoria_unificada", "seguridad", "escala", "interfaz", "embeddings")]
    assert orden == sorted(orden)


def test_el_final_se_anuncia_con_el_informe_ya_guardado():
    from app.diagnostics.selftest import Run
    run = Run(None, 1, "rapida")
    run.status = "done"
    assert run.view()["status"] == "running"
    run.closed = True
    assert run.view()["status"] == "done"
