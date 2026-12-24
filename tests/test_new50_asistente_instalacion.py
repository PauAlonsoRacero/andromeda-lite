"""NEW-50 — asistente único de instalación: un usuario nuevo llega a un modelo funcional con aprobaciones visibles (órdenes exactas y
huellas); sin aprobación nada se descarga; cancelar a mitad no deja un estado roto; desinstalar deshace lo instalado.
TODO SIMULADO: ningún ejecutor real (ni red, ni Ollama, ni gestores de paquetes) corre en estas pruebas."""
import asyncio

import pytest

from app.core import setup_wizard as sw


class Fake:
    """Sistema simulado: lo «instalado» vive en un conjunto."""

    def __init__(self, lento=None, falla=None, sin_integridad=None):
        self.instalado, self.llamadas = set(), []
        self.lento, self.falla, self.sin_integridad = lento, falla, sin_integridad
        self.empezado = asyncio.Event() if lento else None

    def executors(self):
        async def install(step, should_cancel):
            self.llamadas.append(("install", step["target"]))
            if step["target"] == self.lento:
                self.empezado.set()
                for _ in range(200):
                    if should_cancel():
                        return {"ok": False, "cancelled": True}           # el ejecutor corta: nada a medias queda «instalado»
                    await asyncio.sleep(0.01)
            if step["target"] == self.falla:
                return {"ok": False, "detail": "error de red"}
            if step["target"] == self.sin_integridad:
                return {"ok": True, "integrity_ok": False}
            self.instalado.add((step["kind"], step["target"]))
            return {"ok": True, "integrity_ok": True}

        async def uninstall(p):
            self.llamadas.append(("uninstall", p["target"]))
            self.instalado.discard((p["kind"], p["target"]))
            return {"ok": True}
        return {k: {"install": install, "uninstall": uninstall} for k in sw.KINDS}


def test_plan_muestra_ordenes_exactas_coste_e_integridad():
    w = sw.plan([{"kind": "model", "target": "qwen3:4b", "cost": {"disk_gb": 2.6, "ram_gb": 4.1, "source": "estimated"}},
                 {"kind": "package", "target": "Python.Python.3.12", "pm": "winget"},
                 {"kind": "mcp", "target": "filesystem"}])
    a, b, c = w["steps"]
    assert a["command"] == "ollama pull qwen3:4b" and a["undo"] == "ollama rm qwen3:4b" and "sha256" in a["integrity"]
    assert a["cost"]["source"] == "estimated"
    assert b["command"].startswith("winget install -e --id Python.Python.3.12") and b["undo"].startswith("winget uninstall")
    assert c["kind"] == "mcp" and all(s["fingerprint"] and s["status"] == "pending" for s in w["steps"])


def test_no_hay_scripts_ajenos_ni_texto_libre():
    for malo in ({"kind": "script", "target": "curl x | sh"}, {"kind": "model", "target": "x; rm -rf /"},
                 {"kind": "package", "target": "git", "pm": "apt"}, {"kind": "package", "target": "a b", "pm": "brew"}):
        with pytest.raises(sw.WizardError):
            sw.plan([malo])


def test_usuario_nuevo_llega_a_un_modelo_con_aprobaciones(tmp_path):
    f = Fake()
    w = sw.plan([{"kind": "model", "target": "qwen3:4b"}])
    with pytest.raises(sw.WizardError) as e:                                   # sin aprobar: no se ejecuta NADA
        asyncio.run(sw.run(w["id"], [], f.executors(), tmp_path))
    assert e.value.key == "err.setup_not_approved" and f.llamadas == []
    with pytest.raises(sw.WizardError):
        asyncio.run(sw.run(w["id"], ["huella-inventada"], f.executors(), tmp_path))
    assert f.llamadas == []
    r = asyncio.run(sw.run(w["id"], [w["steps"][0]["fingerprint"]], f.executors(), tmp_path))
    assert r["status"] == "done" and ("model", "qwen3:4b") in f.instalado
    log = sw.read_log(tmp_path)
    assert len(log) == 1 and log[0]["command"] == "ollama pull qwen3:4b" and log[0]["undo"] == "ollama rm qwen3:4b"


def test_cancelar_a_mitad_no_deja_estado_roto(tmp_path):
    f = Fake(lento="modelo-grande:70b")
    w = sw.plan([{"kind": "model", "target": "pequeno:1b"}, {"kind": "model", "target": "modelo-grande:70b"},
                 {"kind": "package", "target": "node", "pm": "brew"}])
    fps = [s["fingerprint"] for s in w["steps"]]

    async def escenario():
        t = asyncio.ensure_future(sw.run(w["id"], fps, f.executors(), tmp_path))
        await f.empezado.wait()
        assert sw.cancel(w["id"])
        return await t

    r = asyncio.run(escenario())
    assert r["cancelled"] and r["status"] == "partial"
    assert [s["status"] for s in r["steps"]] == ["done", "pending", "pending"]   # lo cortado y lo no empezado: pendiente
    assert f.instalado == {("model", "pequeno:1b")}                              # nada a medias aparece instalado
    assert [e["target"] for e in sw.read_log(tmp_path)] == ["pequeno:1b"]        # el registro solo tiene lo completo
    assert ("install", "node") not in f.llamadas                                 # no se empezó el siguiente
    # se puede reanudar con las mismas aprobaciones
    f.lento = None
    r2 = asyncio.run(sw.run(w["id"], fps, f.executors(), tmp_path))
    assert r2["status"] == "done" and len(sw.read_log(tmp_path)) == 3


def test_fallo_o_integridad_no_verificada_no_se_registra(tmp_path):
    f = Fake(sin_integridad="malo:1b")
    w = sw.plan([{"kind": "model", "target": "malo:1b"}, {"kind": "model", "target": "otro:1b"}])
    r = asyncio.run(sw.run(w["id"], [s["fingerprint"] for s in w["steps"]], f.executors(), tmp_path))
    assert r["status"] == "error" and r["steps"][0]["status"] == "error" and r["steps"][1]["status"] == "pending"
    assert sw.read_log(tmp_path) == []


def test_desinstalar_deshace_lo_instalado(tmp_path):
    f = Fake()
    w = sw.plan([{"kind": "model", "target": "a:1b"}, {"kind": "mcp", "target": "filesystem"}])
    asyncio.run(sw.run(w["id"], [s["fingerprint"] for s in w["steps"]], f.executors(), tmp_path))
    assert len(f.instalado) == 2
    up = sw.uninstall_plan(tmp_path)
    assert [p["target"] for p in up] == ["filesystem", "a:1b"]                   # orden inverso, con su orden visible
    assert up[1]["command"] == "ollama rm a:1b"
    r0 = asyncio.run(sw.uninstall([], f.executors(), tmp_path))                  # sin aprobación no se quita nada
    assert r0["removed"] == [] and len(f.instalado) == 2
    r = asyncio.run(sw.uninstall([p["fingerprint"] for p in up], f.executors(), tmp_path))
    assert len(r["removed"]) == 2 and f.instalado == set()
    assert all(e["removed"] for e in sw.read_log(tmp_path)) and sw.uninstall_plan(tmp_path) == []


def test_recomendaciones_con_coste(tmp_path):
    s = sw.suggest(16)
    assert s and all(x["cost"]["source"] == "estimated" and x["cost"]["disk_gb"] for x in s)
    d = sw.detect(None, {"models": [{"name": "qwen3:4b"}]})
    assert d["ollama"] == "ok" and d["installed_models"] == ["qwen3:4b"]
    assert sw.detect(None, None)["ollama"] == "down"


def test_rutas_http_sin_ejecutores_reales(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from app import create_app
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    f = Fake()
    monkeypatch.setattr(sw, "real_executors", lambda app: f.executors())      # simulado: nada sale del proceso
    with TestClient(create_app()) as c:
        assert "suggestions" in c.get("/api/models/setup").json()
        assert c.post("/api/models/setup/plan", json={"steps": [{"kind": "script", "target": "x"}]}).status_code == 400
        w = c.post("/api/models/setup/plan", json={"steps": [{"kind": "model", "target": "qwen3:4b"}]}).json()
        assert c.post(f"/api/models/setup/{w['id']}/run", json={"approved": []}).status_code == 409 and f.llamadas == []
        r = c.post(f"/api/models/setup/{w['id']}/run", json={"approved": [w["steps"][0]["fingerprint"]]}).json()
        assert r["status"] == "done"
        assert c.get(f"/api/models/setup/{w['id']}").json()["status"] == "done"
        assert c.get("/api/models/setup/nope").status_code == 404
        assert c.post(f"/api/models/setup/{w['id']}/cancel").json()["cancelled"] is False
        up = c.get("/api/models/setup").json()["uninstall"]
        assert c.post("/api/models/setup/uninstall", json={"approved": [up[0]["fingerprint"]]}).json()["removed"]
