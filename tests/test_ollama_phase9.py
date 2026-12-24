"""Fase 9.8 · cliente único, NDJSON honesto, cancelación real, perfil de carga fijo y panel de salud.
Todo contra servidores falsos locales: NO verificado con un Ollama real (ver docs)."""
import asyncio
import json
import logging
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest

from app.inference import ollama_http as oh
from app.inference.health import assess_model, assess_ps
from app.inference.load_profile import PROFILES, LoadProfiles


# ── 9.8.1 cliente único y NDJSON ────────────────────────────────────────────────────────────────
def test_timeouts_separados_y_sin_proxy_del_entorno():
    t = oh.timeouts()
    assert t.connect == oh.CONNECT_S and t.write == oh.WRITE_S and t.pool == oh.POOL_S and t.read == oh.READ_S
    assert t.connect < t.read                       # conexión corta, lectura larga (carga del modelo)
    assert oh.timeouts(7).read == 7

    async def main():
        c = oh.install()
        assert c._trust_env is False                # HTTPS_PROXY del entorno no debe interceptar localhost
        await oh.close()
    asyncio.run(main())


def test_cliente_compartido_se_reutiliza_y_session_no_lo_cierra():
    async def main():
        c = oh.install()
        assert oh.install() is c                    # idempotente
        async with oh.session() as s:
            assert s is c
        assert not c.is_closed
        await oh.close()
        assert oh.shared() is None
        async with oh.session() as tmp:            # sin cliente instalado: efímero
            assert tmp is not c
        assert tmp.is_closed
    asyncio.run(main())


def test_cliente_de_otro_bucle_no_se_usa():
    holder = {}

    async def crear():
        holder["c"] = oh.install()
    asyncio.run(crear())                            # el bucle se cierra aquí

    async def otro():
        return oh.shared()
    assert asyncio.run(otro()) is None              # no se reutiliza un cliente atado a un bucle muerto
    asyncio.run(oh.close())


def test_ndjson_cuenta_y_avisa_sin_volcar_contenido(caplog):
    st = oh.NDJSONStats()
    with caplog.at_level(logging.WARNING, logger="andromeda.ollama_http"):
        assert oh.parse_line('{"message":{"content":"a"}}', st) == {"message": {"content": "a"}}
        assert oh.parse_line("{roto SECRETO-DEL-USUARIO", st) is None
        assert oh.parse_line("   ", st) is None
    assert st.invalid == 1 and st.lines == 2
    assert caplog.records and "SECRETO" not in caplog.text          # solo longitudes, nunca contenido


def test_ndjson_demasiadas_lineas_rotas_falla():
    st = oh.NDJSONStats(max_invalid=2)
    oh.parse_line("x", st); oh.parse_line("y", st)
    with pytest.raises(oh.NDJSONError):
        oh.parse_line("z", st)


def test_ndjson_error_a_mitad_de_stream_es_error_real():
    st = oh.NDJSONStats()
    with pytest.raises(oh.OllamaStreamError, match="out of memory"):
        oh.parse_line('{"error":"out of memory"}', st)
    # un mensaje normal que además lleve un campo error vacío no se confunde
    assert oh.parse_line('{"message":{"content":"x"},"error":""}', st)["message"]["content"] == "x"


# ── 9.8.2 cancelación real ──────────────────────────────────────────────────────────────────────
class _Lento(BaseHTTPRequestHandler):
    cerrada = threading.Event()
    escritos = 0

    def log_message(self, *a):
        pass

    def do_GET(self):
        self.send_response(200); self.send_header("Content-Type", "application/json"); self.end_headers()
        self.wfile.write(b'{"version":"0.30.10"}')

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(n)
        self.send_response(200); self.send_header("Content-Type", "application/x-ndjson"); self.end_headers()
        try:
            for i in range(400):                                    # ~40 s de generación si nadie corta
                self.wfile.write((json.dumps({"message": {"content": f"t{i} "}, "done": False}) + "\n").encode())
                self.wfile.flush()
                type(self).escritos += 1
                time.sleep(0.1)
        except (BrokenPipeError, ConnectionResetError, OSError):
            type(self).cerrada.set()                                # el cliente colgó: lo que haría Ollama al abortar


@pytest.fixture
def lento():
    _Lento.cerrada = threading.Event(); _Lento.escritos = 0
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Lento)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


def _spec():
    from app.specialists.registry import SpecialistRegistry
    reg = SpecialistRegistry("config/specialists.yaml")
    reg.set_available_models(["qwen3:14b"])
    return [s for s in reg.get_all() if s.model_name][:1]


def test_cerrar_el_generador_corta_la_peticion_a_ollama_en_menos_de_5s(lento):
    """El bug: las tareas por especialista seguían leyendo (y Ollama generando) tras irse el cliente."""
    from app.core.streaming import staircase_stream

    async def main():
        gen = staircase_stream(_spec(), "hola", {"ollama_url": lento, "timeout": 60}, "r1")
        vistos = 0
        async for ch in gen:
            if ch.get("content"):
                vistos += 1
            if vistos >= 3:
                break
        t0 = time.monotonic()
        await gen.aclose()                                           # el consumidor (SSE) se desconecta
        # el bucle sigue VIVO: si las tareas no se cancelan, aquí seguirían leyendo (asyncio.run las mataría al salir y taparía el fallo)
        for _ in range(50):
            if _Lento.cerrada.is_set():
                break
            await asyncio.sleep(0.1)
        return time.monotonic() - t0, _Lento.cerrada.is_set()
    dur, cerrada = asyncio.run(main())
    assert cerrada, "Ollama (falso) siguió generando tras la desconexión"
    assert dur < 5


def test_cancelar_la_tarea_del_backend_cierra_la_conexion(lento):
    from app.inference.backend import OllamaBackend

    async def main():
        b = OllamaBackend(lento, "m", timeout=60)
        t = asyncio.create_task(b.chat([{"role": "user", "content": "x"}], {}))
        await asyncio.sleep(0.4)
        t.cancel()
        with pytest.raises(asyncio.CancelledError):
            await t
        for _ in range(50):
            if _Lento.cerrada.is_set():
                break
            await asyncio.sleep(0.1)
        return _Lento.cerrada.is_set()
    assert asyncio.run(main())


# ── 9.8.3 perfil de carga fijo ──────────────────────────────────────────────────────────────────
def test_perfil_fija_la_primera_peticion_y_no_baja_el_contexto():
    p = LoadProfiles()
    o1, ka1 = p.apply("m", {"num_ctx": 8192, "temperature": 0.2}, "30m")
    o2, ka2 = p.apply("m", {"num_ctx": 2048}, "5m")                   # llamada auxiliar pequeña
    assert o1["num_ctx"] == o2["num_ctx"] == 8192 and ka1 == ka2      # mismo perfil → sin recarga
    assert o2.get("temperature") is None                              # solo se fija el perfil; el resto de opciones es del llamador


def test_perfil_sube_una_vez_y_queda_registrado():
    p = LoadProfiles()
    p.apply("m", {"num_ctx": 4096})
    o, _ = p.apply("m", {"num_ctx": 16384})
    assert o["num_ctx"] == 16384
    o, _ = p.apply("m", {"num_ctx": 4096})
    assert o["num_ctx"] == 16384
    ev = [h["event"] for h in p.get("m").history]
    assert ev == ["fijado", "subida"]


def test_perfil_por_modelo_y_apagable(monkeypatch):
    p = LoadProfiles()
    p.apply("a", {"num_ctx": 8192}); o, _ = p.apply("b", {"num_ctx": 2048})
    assert o["num_ctx"] == 2048                                       # cada modelo, su perfil
    monkeypatch.setenv("ANDROMEDA_LOAD_PROFILE", "0")
    o, ka = p.apply("a", {"num_ctx": 1024}, "5m")
    assert o["num_ctx"] == 1024 and ka == "5m"                        # apagado: no toca nada


def test_peticion_sin_num_ctx_hereda_el_del_perfil():
    p = LoadProfiles()
    p.apply("m", {"num_ctx": 8192})
    o, _ = p.apply("m", {"temperature": 0})
    assert o["num_ctx"] == 8192


def test_todos_los_caminos_piden_el_mismo_perfil(monkeypatch):
    """Chat (build_chat_body), agente auxiliar y calentamiento deben salir con idéntico (num_ctx, keep_alive)."""
    from app.inference.backend import OllamaBackend
    PROFILES.reset()
    agente = OllamaBackend("http://x", "qwen3:14b", options={"num_ctx": 12288}).build_chat_body([], {})
    titulo = OllamaBackend("http://x", "qwen3:14b", options={"temperature": 0, "num_ctx": 2048}, keep_alive="5m").build_chat_body([], {})
    assert agente["options"]["num_ctx"] == titulo["options"]["num_ctx"] == 12288
    assert agente["keep_alive"] == titulo["keep_alive"]
    PROFILES.reset()


def test_el_calentamiento_carga_con_el_perfil(monkeypatch):
    from app.core import warmup
    PROFILES.reset()
    PROFILES.apply("qwen3:14b", {"num_ctx": 12288})
    visto = {}

    class _R:
        status_code = 200
        def raise_for_status(self): pass

    class _C:
        async def post(self, url, json=None, timeout=None):
            visto.update(json); return _R()

    class _S:
        async def __aenter__(self): return _C()
        async def __aexit__(self, *a): return False
    monkeypatch.setattr("app.inference.ollama_http.session", lambda: _S())
    # Sin hardware detectado: la precarga pide lo mismo que el chat (options_from_hardware) y en un Mac de 48 GB eso es 32k, que
    # SUBE el perfil (una recarga esperada, igual que haría el primer mensaje). Aquí se prueba que la precarga respeta el perfil fijado.
    monkeypatch.setattr("app.core.inference_tuning.current_hardware", lambda: None)
    assert asyncio.run(warmup._warm_model("s", "qwen3:14b", "http://x")) is True
    assert visto["options"]["num_ctx"] == 12288 and visto["options"]["num_predict"] == 1
    PROFILES.reset()


def test_el_cuerpo_del_agente_sigue_llevando_tools_y_format():
    """Regresión: el perfil no puede pisar `opts` (tools/format) de la petición."""
    from app.inference.backend import OllamaBackend
    PROFILES.reset()
    b = OllamaBackend("http://x", "m", options={"num_ctx": 4096}).build_chat_body([], {"tools": [{"x": 1}], "format": {"a": 1}})
    assert b["tools"] == [{"x": 1}] and b["format"] == {"a": 1}
    PROFILES.reset()


# ── 9.8.4 panel de salud ────────────────────────────────────────────────────────────────────────
def _m(size=10e9, vram=10e9, **kw):
    return {"name": "m:1", "size": int(size), "size_vram": int(vram), **kw}


def test_salud_modelo_al_100_en_gpu_esta_ok():
    r = assess_model(_m())
    assert r["status"] == "ok" and r["gpu_pct"] == 100.0 and r["warnings"] == []


def test_salud_modelo_forzado_a_cpu_avisa():
    r = assess_model(_m(vram=0), expect_gpu=True)
    assert r["status"] == "warn" and r["warnings"][0]["code"] == "cpu_only"
    assert assess_model(_m(vram=0), expect_gpu=False)["status"] == "ok"        # sin GPU es lo esperado: solo informativo


def test_salud_parcial_en_gpu_da_porcentaje():
    r = assess_model(_m(vram=7.5e9))
    assert r["status"] == "warn" and r["warnings"][0] == {"code": "partial_gpu", "severity": "warn", "params": {"gpu_pct": 75.0}}


def test_salud_contexto_cerca_y_lleno():
    assert assess_model(_m(), usage={"num_ctx": 8192, "prompt_eval_count": 7200})["warnings"][0]["code"] == "ctx_near"
    r = assess_model(_m(), usage={"num_ctx": 8192, "prompt_eval_count": 8192})
    assert r["status"] == "error" and r["warnings"][0]["code"] == "ctx_full"
    assert assess_model(_m(), usage={"num_ctx": 8192, "prompt_eval_count": 3000})["status"] == "ok"


def test_salud_detecta_recarga_probable_por_contexto_distinto():
    r = assess_model(_m(context_length=4096), profile_num_ctx=12288)
    assert any(w["code"] == "ctx_mismatch" for w in r["warnings"]) and r["status"] == "ok"      # informativo
    assert assess_model(_m(), profile_num_ctx=12288)["warnings"] == []                          # sin dato de Ollama no se inventa


def test_salud_ps_inalcanzable_o_vacio():
    assert assess_ps(None) == {"reachable": False, "models": [], "status": "unknown"}
    assert assess_ps({"models": []})["status"] == "idle"
    worst = assess_ps({"models": [_m(), _m(vram=0)]}, expect_gpu=True)
    assert worst["status"] == "warn" and len(worst["models"]) == 2


def test_endpoint_de_salud(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from app import create_app
    from app.routes import inference_health as ih

    async def ps(_):
        return {"models": [{"name": "qwen3:14b", "size": 10_000_000_000, "size_vram": 6_000_000_000}]}
    monkeypatch.setattr(ih, "fetch_ps", ps)
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    with TestClient(create_app()) as c:
        r = c.get("/api/inference/health")
        assert r.status_code == 200, r.text
        j = r.json()
        assert j["reachable"] and j["models"][0]["warnings"][0]["code"] == "partial_gpu" and "profiles" in j


def test_el_cliente_httpx_no_se_crea_por_peticion_en_las_rutas_calientes():
    """Las rutas de inferencia pasan por `ollama_http.session()`: ni backend.py ni warmup.py abren AsyncClient propio."""
    import re
    from pathlib import Path
    for f in ("app/inference/backend.py", "app/core/warmup.py"):
        src = Path("backend", f).read_text(encoding="utf-8")
        assert not re.search(r"httpx\.AsyncClient\(", src), f
    stream = Path("backend/app/harness/chat_stream.py").read_text(encoding="utf-8")
    assert "httpx.AsyncClient(trust_env=False) as client:\n                diag.log" not in stream


def test_el_httpx_error_sigue_siendo_httpx(lento):
    async def main():
        async with oh.session() as c:
            r = await c.get(f"{lento}/api/version", timeout=oh.timeouts(5))
            return r.json()
    assert asyncio.run(main()) == {"version": "0.30.10"}
    assert isinstance(httpx.ConnectError("x"), httpx.HTTPError)


# ── 8.6 / 8.7 · el doctor muestra la versión de Ollama frente al mínimo, el rendimiento y la salud ───────────────
def _cli(tmp_path, monkeypatch):
    import importlib.util
    from pathlib import Path
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    spec = importlib.util.spec_from_file_location("andromeda_cli_p9", Path(__file__).resolve().parent.parent / "cli" / "andromeda_cli.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def _doctor_get(version="0.30.10", health=None, features=None):
    def get(url, t=5):
        if url.endswith("/api/health"):
            return {"status": "ok", "ollama": {"reachable": True, "models_available": 2}}
        if url.endswith("/api/status"):
            from app.core import ollama_compat as oc
            a = oc.assess(version)
            if features is not None:
                a["features"] = features
            return {"ollama": a, "kv_cache_type": "f16 (por defecto)"}
        if url.endswith("/api/inference/health"):
            return health or {"models": []}
        return {}
    return get


def test_doctor_registra_version_de_ollama_y_su_minimo(tmp_path, monkeypatch):
    cli = _cli(tmp_path, monkeypatch)
    res = {r["id"]: r for r in cli.run_doctor("http://x", get=_doctor_get())}
    assert res["ollama_version"]["status"] == "ok" and "0.30.10" in res["ollama_version"]["msg"] and "mínimo" in res["ollama_version"]["msg"]
    assert "especulativa desactivada" in res["ollama_perf"]["msg"] and "f16" in res["ollama_perf"]["msg"]


def test_doctor_avisa_si_ollama_es_anterior_al_minimo(tmp_path, monkeypatch):
    cli = _cli(tmp_path, monkeypatch)
    res = {r["id"]: r for r in cli.run_doctor("http://x", get=_doctor_get(version="0.2.0"))}
    assert res["ollama_version"]["status"] == "warn" and res["ollama_version"]["hint"]


def test_doctor_avisa_de_modelo_repartido_entre_gpu_y_cpu(tmp_path, monkeypatch):
    cli = _cli(tmp_path, monkeypatch)
    health = {"models": [{"model": "qwen3:14b", "gpu_pct": 62.5, "status": "warn", "warnings": [{"code": "partial_gpu"}]}]}
    res = {r["id"]: r for r in cli.run_doctor("http://x", get=_doctor_get(health=health))}
    assert res["ollama_health"]["status"] == "warn" and "62.5" in res["ollama_health"]["msg"] and "partial_gpu" in res["ollama_health"]["msg"]


def test_doctor_sigue_funcionando_con_un_backend_antiguo_sin_esos_endpoints(tmp_path, monkeypatch):
    cli = _cli(tmp_path, monkeypatch)

    def get(url, t=5):
        if url.endswith("/api/health"):
            return {"status": "ok", "ollama": {"reachable": True, "models_available": 1}}
        return {"error": "404"}
    res = {r["id"]: r for r in cli.run_doctor("http://x", get=get)}
    assert res["ollama"]["status"] == "ok" and "ollama_version" not in res
