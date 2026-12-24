"""Adenda 4 · BE-03 — servidor llama.cpp gestionado: política, línea de comandos, mediciones y ciclo de vida con proceso FALSO.
No hay llama-server real: nada de esto prueba el binario (BLOQUEADO hasta tenerlo)."""
from __future__ import annotations

import os
import stat
import struct

import pytest

from app.core import llamacpp_policy as pol
from app.core import model_manifest as mm
from app.core.llamacpp_manager import LlamaCppManager


class FakeProc:
    _n = 5000

    def __init__(self):
        FakeProc._n += 1
        self.pid, self.dead = FakeProc._n, False

    def poll(self):
        return 0 if self.dead else None


@pytest.fixture
def env(tmp_path):
    f = tmp_path / "m.gguf"
    f.write_bytes(b"GGUF" + struct.pack("<I", 3) + b"x" * 4096)
    man = mm.Manifest(tmp_path)
    man.register_local(f, name="m", license="mit")
    binf = tmp_path / "llama-server"
    binf.write_text("#!/bin/sh\nexec sleep 60\n")
    binf.chmod(binf.stat().st_mode | stat.S_IXUSR)
    spawned, killed, clock = [], [], [1000.0]

    def spawn(argv, envv, log):
        p = FakeProc()
        spawned.append((argv, envv, p))
        return p

    def term(proc):
        proc.dead = True
        killed.append(proc.pid)

    mgr = LlamaCppManager(tmp_path, man, spawn=spawn, ready=lambda u, k, t: True, free_mem=lambda: 64 << 30, port_fn=lambda: 48123,
                          clock=lambda: clock[0], env={"PATH": "/bin", "AWS_SECRET_ACCESS_KEY": "CANARIO", "HTTPS_PROXY": "http://x"},
                          register=lambda p: None, terminate=term)
    return {"mgr": mgr, "man": man, "bin": str(binf), "spawned": spawned, "killed": killed, "clock": clock, "tmp": tmp_path, "file": f}


def _on(e, **kw):
    return e["mgr"].set_config({"enabled": True, "binary": e["bin"], **kw})


# --- política ---------------------------------------------------------------------------------------------------------------
def test_politica_rechaza_experimentales_con_motivo():
    ok, rej = pol.validate_extra_args(["--tools", "shell", "--agent", "--webui-mcp-proxy", "--mcp-server", "x", "--host", "0.0.0.0",
                                       "--api-key", "k", "--metrics", "-hf", "org/m", "--models-dir", "/m", "--no-offline", "--threads", "4"])
    assert ok == ["--threads", "4"]
    nombres = {r["arg"] for r in rej}
    assert {"--tools", "--agent", "--webui-mcp-proxy", "--host", "--api-key", "-hf", "--models-dir", "--no-offline"} <= nombres
    assert "shell" in nombres and "0.0.0.0" in nombres                    # el valor de una opción rechazada no queda suelto
    assert all(r["reason"] for r in rej)
    assert pol.validate_extra_args(["--opcion-rara"])[1][0]["reason"] == "opción fuera de la lista admitida"
    assert pol.validate_extra_args(["--threads"])[0] == []                 # falta el valor


def test_final_argv_auditoria():
    assert pol.check_final_argv(["llama-server", "--host", "127.0.0.1", "--offline"]) == []
    assert any("loopback" in p for p in pol.check_final_argv(["x", "--host", "0.0.0.0", "--offline"]))
    assert any("--offline" in p for p in pol.check_final_argv(["x", "--host", "127.0.0.1"]))
    assert any("experimental" in p for p in pol.check_final_argv(["x", "--host", "127.0.0.1", "--offline", "--tools"]))


def test_medicion_aprueba_solo_si_mejora_y_descarta_la_peor():
    b = {"tps": [20, 21, 20], "quality": 0.80}
    assert pol.evaluate_measurement(b, {"tps": [26, 27, 26], "quality": 0.80})["approved"] is True
    peor = pol.evaluate_measurement(b, {"tps": [15, 16, 15], "quality": 0.80})
    assert peor["approved"] is False and "más lenta" in peor["reason"]
    assert pol.evaluate_measurement(b, {"tps": [30, 30, 30], "quality": 0.70})["approved"] is False        # más rápida pero peor calidad
    assert pol.evaluate_measurement(b, {"tps": [20.2, 20.1, 20.3]})["approved"] is False                    # sin mejora suficiente
    assert pol.evaluate_measurement(b, {"tps": [30]})["approved"] is False                                  # pocas repeticiones
    assert pol.fit_check(8 << 30, None, 1 << 30)[0] is False
    assert pol.fit_check(8 << 30, 9 << 30, 1 << 30)[0] is False
    assert pol.fit_check(8 << 30, 16 << 30, 1 << 30)[0] is True


# --- línea de comandos ------------------------------------------------------------------------------------------------------
def test_comando_seguro_por_defecto(env):
    _on(env, extra_args=["--threads", "4"])
    c = env["mgr"].build_command("m", port=48123)
    a = c["argv"]
    assert a[a.index("--host") + 1] == "127.0.0.1" and "--offline" in a and "--api-key" not in a and "--metrics" not in a
    assert not {"--tools", "--agent", "--webui-mcp-proxy"} & set(a) and c["problems"] == [] and "--cache-type-k" not in a
    assert "--sleep-idle-seconds" in a and "--fit-target" in a and a[a.index("--parallel") + 1] == "1"
    assert a[a.index("--model") + 1] == env["man"].get("m")["path"] and a[-2:] == ["--threads", "4"]


def test_opciones_de_velocidad_solo_con_medicion_aprobada(env):
    m = env["mgr"]
    _on(env, kv_cache_type="q8_0")
    c = m.build_command("m", port=1)
    assert "--cache-type-k" not in c["argv"] and any("descartada" in w for w in c["warnings"])
    m.record_measurement("m", "kv:q8_0", {"tps": [20, 20, 21]}, {"tps": [15, 15, 16]})                  # peor → descartada
    assert "--cache-type-k" not in m.build_command("m", port=1)["argv"]
    m.record_measurement("m", "kv:q8_0", {"tps": [20, 20, 21]}, {"tps": [25, 26, 25]})
    a = m.build_command("m", port=1)["argv"]
    assert a[a.index("--cache-type-k") + 1] == "q8_0" and a[a.index("--cache-type-v") + 1] == "q8_0"
    otro = env["tmp"] / "o.gguf"
    otro.write_bytes(b"GGUF\x03\0\0\0" + b"y" * 99)
    env["man"].register_local(otro, name="otro", license="mit")
    assert "--cache-type-k" not in m.build_command("otro", port=1)["argv"]                           # la aprobación es POR MODELO


def test_especulativa_requiere_borrador_con_manifiesto_y_medicion(env):
    m = env["mgr"]
    d = env["tmp"] / "d.gguf"
    d.write_bytes(b"GGUF\x03\0\0\0" + b"z" * 99)
    env["man"].register_local(d, name="draft", license="mit")
    _on(env, speculative_draft="draft")
    assert "--model-draft" not in m.build_command("m", port=1)["argv"]
    m.record_measurement("m", "spec:draft", {"tps": [20, 20, 20]}, {"tps": [30, 31, 30]})
    a = m.build_command("m", port=1)["argv"]
    assert a[a.index("--model-draft") + 1] == env["man"].get("draft")["path"]
    _on(env, speculative_draft="inexistente")
    assert any("sin manifiesto" in w for w in m.build_command("m", port=1)["warnings"])


def test_config_rechaza_args_bloqueados_y_binario_relativo(env):
    with pytest.raises(ValueError, match="rechazadas por política"):
        env["mgr"].set_config({"extra_args": ["--tools"]})
    with pytest.raises(ValueError, match="absoluta"):
        env["mgr"].set_config({"binary": "llama-server"})
    c = env["mgr"].set_config({"parallel": 99, "idle_seconds": 1, "kv_cache_type": "q2"})
    assert c["parallel"] == 4 and c["idle_seconds"] == 30 and c["kv_cache_type"] == "f16" and c["enabled"] is False


# --- ciclo de vida ----------------------------------------------------------------------------------------------------------
def test_desactivado_por_defecto_y_sin_binario(env):
    m = env["mgr"]
    assert m.config()["enabled"] is False and m.status()["running"] is False
    with pytest.raises(ValueError, match="desactivado"):
        m.start("m")
    m.set_config({"enabled": True})
    with pytest.raises(ValueError, match="binario"):
        m.start("m")
    assert env["spawned"] == []


def test_arranque_clave_por_entorno_y_entorno_limpio(env):
    _on(env)
    st = env["mgr"].start("m")
    argv, envv, _p = env["spawned"][0]
    assert st["running"] and st["host"] == "127.0.0.1" and st["port"] == 48123
    key = envv["LLAMA_API_KEY"]
    assert len(key) >= 32 and key not in " ".join(argv) and key not in str(st)
    assert "AWS_SECRET_ACCESS_KEY" not in envv and "HTTPS_PROXY" not in envv and envv["PATH"] == "/bin"
    cn = env["mgr"].connection()
    assert cn["api_key"] == key and cn["base_url"] == "http://127.0.0.1:48123"


def test_modelo_alterado_o_sin_memoria_no_arranca(env):
    _on(env)
    raw = bytearray(env["file"].read_bytes())
    raw[-1] ^= 1
    env["file"].write_bytes(bytes(raw))
    with pytest.raises(ValueError, match="hash_mismatch"):
        env["mgr"].start("m")
    with pytest.raises(ValueError, match="sin manifiesto|no verificado"):
        env["mgr"].start("nada")
    raw[-1] ^= 1
    env["file"].write_bytes(bytes(raw))
    env["mgr"]._free_mem = lambda: 1 << 20
    with pytest.raises(ValueError, match="memoria"):
        env["mgr"].start("m")
    env["mgr"]._free_mem = lambda: None
    with pytest.raises(ValueError, match="memoria"):
        env["mgr"].start("m")
    assert env["spawned"] == []


def test_una_sola_instancia_misma_reutiliza_otra_sustituye(env):
    _on(env)
    o = env["tmp"] / "o.gguf"
    o.write_bytes(b"GGUF\x03\0\0\0" + b"y" * 99)
    env["man"].register_local(o, name="otro", license="mit")
    m = env["mgr"]
    m.start("m")
    m.start("m")
    assert len(env["spawned"]) == 1
    m.start("otro")
    assert len(env["spawned"]) == 2 and len(env["killed"]) == 1 and m.status()["model"] == "otro"
    assert sum(1 for _a, _e, p in env["spawned"] if p.poll() is None) == 1


def test_descarga_por_inactividad_y_proceso_muerto(env):
    _on(env, idle_seconds=60)
    m = env["mgr"]
    m.start("m")
    env["clock"][0] += 50
    assert m.sweep() is None
    m.touch()
    env["clock"][0] += 50
    assert m.sweep() is None
    env["clock"][0] += 20
    assert m.sweep() == "idle" and m.status()["running"] is False and len(env["killed"]) == 1
    m.start("m")
    env["spawned"][-1][2].dead = True
    assert m.sweep() == "dead" and m.connection() is None


def test_no_listo_se_cierra_y_apagar_ajuste_detiene(env):
    _on(env)
    m = env["mgr"]
    m._ready = lambda u, k, t: False
    with pytest.raises(ValueError, match="no respondió"):
        m.start("m")
    assert m.status()["running"] is False and len(env["killed"]) == 1
    m._ready = lambda u, k, t: True
    m.start("m")
    m.set_config({"enabled": False})
    assert m.status()["running"] is False


def test_proceso_real_script_falso_con_processes(env, tmp_path):
    """Ciclo con un proceso REAL (script `sleep`) y el registro de `core.processes` (sin fakes de registro)."""
    from app.core import processes
    from app.core.llamacpp_manager import _popen
    m = LlamaCppManager(tmp_path, env["man"], spawn=_popen, ready=lambda u, k, t: True, free_mem=lambda: 64 << 30, port_fn=lambda: 48124)
    m.set_config({"enabled": True, "binary": env["bin"]})
    m.start("m")
    ch = [c for c in processes.children() if c.owner == "llamacpp"]
    assert len(ch) == 1 and processes._alive(ch[0].pid)
    pid = ch[0].pid
    assert m.stop() is True
    assert not [c for c in processes.children() if c.owner == "llamacpp"]
    with pytest.raises(OSError):
        os.kill(pid, 0)


def test_rutas_http_llamacpp(env, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.core import paths
    from app.routes import ad4_models as r
    monkeypatch.setenv(paths.ENV_VAR, str(env["tmp"]))
    app = FastAPI()
    app.include_router(r.llamacpp_router, prefix="/api/llamacpp")
    app.state.ad4_manifest = env["man"]
    app.state.ad4_llamacpp = env["mgr"]
    c = TestClient(app)
    assert c.get("/api/llamacpp").json()["enabled"] is False
    assert c.post("/api/llamacpp/start", json={"model": "m"}).status_code == 409
    assert c.post("/api/llamacpp/config", json={"extra_args": ["--agent"]}).status_code == 422
    assert c.post("/api/llamacpp/config", json={"enabled": True, "binary": env["bin"]}).status_code == 200
    j = c.post("/api/llamacpp/start", json={"model": "m"}).json()
    assert j["running"] is True and "api_key" not in str(j)
    assert "api_key" not in str(c.get("/api/llamacpp").json())
    assert c.post("/api/llamacpp/command", json={"model": "m"}).json()["problems"] == []
    assert c.post("/api/llamacpp/stop").json() == {"stopped": True}
