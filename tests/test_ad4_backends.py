"""AD4 BE-01 / BE-02 — interfaz Backend, perfiles, sondas y cadena de respaldo. Servidor HTTP falso en loopback (sin Ollama real)."""
from __future__ import annotations

import asyncio
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from ad4_fake_backend import Fake  # noqa: E402

from app.core import backend_caps, backend_chain, backend_iface, backend_probes, backend_profiles  # noqa: E402
from app.core.backend_iface import BackendError, OllamaAdapter, OpenAICompatAdapter  # noqa: E402

CFG = backend_probes.ProbeConfig(ctx_tokens=300, timeout_s=15, prefix_words=120)


@pytest.fixture(autouse=True)
def datos(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    backend_chain.reset()
    yield


@pytest.fixture
def fake_factory():
    made = []

    def mk(**kw):
        f = Fake(**kw).start()
        made.append(f)
        return f
    yield mk
    for f in made:
        f.stop()


def run(c):
    return asyncio.run(c)


def adapter(f: Fake):
    return OllamaAdapter(f.url) if f.mode == "ollama" else OpenAICompatAdapter(f.url, backend_id="llama")


# ── BE-02: contrato de lectura ──────────────────────────────────────────────────────────────────────────────────────────────
def test_sin_sonda_todo_es_no_disponible_y_nunca_lanza():
    c = backend_caps.get_capability("ollama", "m1", "logprobs")
    assert c == {"available": False, "checked_at": "", "backend_version": "", "reason": "sin sonda"}
    assert backend_caps.logprobs_supported("ollama", "m1") is False
    assert backend_caps.logprobs_supported(None, None) is False          # type: ignore[arg-type]
    assert backend_caps.get_capability("x", "y", None)["available"] is False   # type: ignore[arg-type]


def test_tabla_corrupta_no_lanza():
    backend_caps.table_path().parent.mkdir(parents=True, exist_ok=True)
    backend_caps.table_path().write_text("{no json", encoding="utf-8")
    assert backend_caps.logprobs_supported("ollama", "m1") is False


# ── BE-02: batería completa ─────────────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("mode", ["ollama", "openai"])
def test_bateria_completa_en_servidor_conforme(fake_factory, mode):
    f = fake_factory(mode=mode)
    b = adapter(f)
    e = run(backend_probes.run_battery(b, "m1", CFG))
    caps = e["caps"]
    assert set(caps) == set(backend_probes.PROBE_ORDER)
    malos = {k: v["reason"] for k, v in caps.items() if not v["available"]}
    assert not malos, malos
    c = backend_caps.get_capability(b.id, "m1", "logprobs")
    assert c["available"] is True and c["backend_version"] == "0.13.0" and c["checked_at"] and c["reason"] is None
    assert backend_caps.logprobs_supported(b.id, "m1") is True
    assert caps["logprobs"]["detail"]["calibrated"] is False               # G-05: nunca calibrada por defecto
    assert caps["context"]["detail"]["extrapolated"] is False


def test_logprobs_nulo_en_silencio_degrada(fake_factory):
    f = fake_factory(logprobs="none", version="0.12.0")
    b = adapter(f)
    run(backend_probes.run_battery(b, "m1", CFG))
    assert backend_caps.logprobs_supported("ollama", "m1") is False
    r = backend_caps.get_capability("ollama", "m1", "logprobs")["reason"]
    assert "nulo" in r
    assert backend_caps.get_capability("ollama", "m1", "turn")["available"] is True      # solo cae esa función


def test_logprobs_sin_las_etiquetas_pedidas(fake_factory):
    f = fake_factory(logprobs="nolabels")
    b = adapter(f)
    run(backend_probes.run_battery(b, "m1", CFG, only=["turn", "logprobs"]))
    assert backend_caps.logprobs_supported("ollama", "m1") is False
    assert "etiquetas" in backend_caps.get_capability("ollama", "m1", "logprobs")["reason"]


def test_declarada_pero_la_sonda_falla_es_no_disponible(fake_factory):
    f = fake_factory(tools=False, declare=("tools",))                      # /api/show dice «tools», pero no emite llamadas
    b = adapter(f)
    e = run(backend_probes.run_battery(b, "m1", CFG, only=["turn", "tools"]))
    assert e["caps"]["tools"]["declared"] is True and e["caps"]["tools"]["available"] is False
    assert "declarada" in e["caps"]["tools"]["reason"]
    assert backend_caps.get_capability("ollama", "m1", "tools")["available"] is False


def test_no_declarada_y_sonda_ok_si_cuenta_lo_que_dice_la_sonda(fake_factory):
    f = fake_factory(declare=())
    e = run(backend_probes.run_battery(adapter(f), "m1", CFG, only=["turn", "tools"]))
    assert e["caps"]["tools"]["available"] is True and e["caps"]["tools"]["declared"] is False


def test_sin_cache_de_prefijo_y_sin_contexto(fake_factory):
    f = fake_factory(cache=False, ctx_ok=False)
    run(backend_probes.run_battery(adapter(f), "m1", CFG))
    assert backend_caps.get_capability("ollama", "m1", "prefix_reuse")["available"] is False
    assert "contexto" in backend_caps.get_capability("ollama", "m1", "context")["reason"]


def test_turno_falla_omite_el_resto_sin_lanzar(fake_factory):
    f = fake_factory(chat_status=500)
    e = run(backend_probes.run_battery(adapter(f), "m1", CFG))
    assert not any(v["available"] for v in e["caps"].values())
    assert "omitida" in e["caps"]["tools"]["reason"] and "http" in e["caps"]["turn"]["reason"]


def test_servidor_caido_no_lanza():
    b = OllamaAdapter("http://127.0.0.1:9")
    e = run(backend_probes.run_battery(b, "m1", CFG))
    assert e["backend_version"] == "unknown" and not any(v["available"] for v in e["caps"].values())


# ── BE-02: repetir al actualizar ────────────────────────────────────────────────────────────────────────────────────────────
def test_actualizar_el_backend_repite_las_sondas(fake_factory):
    f = fake_factory(version="0.13.0")
    b = adapter(f)
    e1 = run(backend_probes.ensure_probed(b, "m1", CFG))
    assert e1["reprobed"] is True
    n = len(f.requests)
    e2 = run(backend_probes.ensure_probed(b, "m1", CFG))
    assert e2["reprobed"] is False
    assert [r for r in f.requests[n:] if "chat" in r[0]] == []              # vigente: ninguna petición de chat nueva
    f.version = "0.14.0"
    e3 = run(backend_probes.ensure_probed(b, "m1", CFG))
    assert e3["reprobed"] is True and "versión" in e3["reason"] and e3["backend_version"] == "0.14.0"


def test_sondas_viejas_caducan():
    backend_caps.save_result("ollama", "m1", "1", {}, checked_at=(datetime.now(timezone.utc) - timedelta(days=31)).isoformat())
    assert backend_caps.needs_reprobe("ollama", "m1", "1") is not None
    backend_caps.save_result("ollama", "m1", "1", {})
    assert backend_caps.needs_reprobe("ollama", "m1", "1") is None


# ── BE-01: perfiles y activación ────────────────────────────────────────────────────────────────────────────────────────────
def test_validacion_de_perfiles():
    ok = {"id": "llama", "kind": "openai_compat", "base_url": "http://127.0.0.1:8080/"}
    assert backend_profiles.validate(ok)[1] is None
    assert backend_profiles.validate({**ok, "base_url": "http://u:p@127.0.0.1:8080"})[1]
    assert "allow_remote" in backend_profiles.validate({**ok, "base_url": "http://192.168.1.5:8080"})[1]
    assert backend_profiles.validate({**ok, "base_url": "http://192.168.1.5:8080", "allow_remote": True})[1] is None
    assert backend_profiles.validate({**ok, "api_key_env": "sk-abc123secret"})[1]          # la clave literal se rechaza
    assert backend_profiles.validate({**ok, "id": "ollama"})[1] and backend_profiles.validate({**ok, "kind": "x"})[1]
    assert backend_profiles.validate({**ok, "base_url": "file:///etc/passwd"})[1]


def test_nuevo_backend_no_se_activa_sin_sondas_y_si_con_ellas(fake_factory):
    f = fake_factory(mode="openai")
    p, err = backend_profiles.save_profile({"id": "llama", "kind": "openai_compat", "base_url": f.url, "enabled": True})
    assert err is None and backend_profiles.get("llama").enabled is False                    # «enabled» de entrada se ignora
    ok, why = backend_profiles.activate("llama", "m1")
    assert ok is False and "sondas" in why
    assert backend_profiles.is_active(backend_profiles.get("llama"), "m1")[0] is False
    run(backend_probes.run_battery(backend_iface.build(p), "m1", CFG, only=["turn"]))
    assert backend_profiles.activate("llama", "m1") == (True, None)
    assert backend_profiles.is_active(backend_profiles.get("llama"), "m1") == (True, None)
    assert backend_profiles.deactivate("llama") and not backend_profiles.get("llama").enabled
    assert backend_profiles.remove("llama") and backend_profiles.get("llama") is None and backend_caps.entries("llama") == {}
    assert backend_profiles.remove("ollama") is False


def test_perfil_declarativo_por_modelo():
    p, _ = backend_profiles.save_profile({"id": "lm", "kind": "openai_compat", "base_url": "http://127.0.0.1:1234", "model_map": {"qwen3:8b": "qwen3-8b"},
                                          "models": {"qwen3-*": {"reasoning_tags": ["<think>", "</think>"], "limits": {"max_ctx": 8192}}}})
    assert backend_profiles.backend_model(p, "qwen3:8b") == "qwen3-8b"
    r = backend_profiles.resolve_model_profile(p, "qwen3:8b")
    assert r["reasoning_tags"] == ["<think>", "</think>"] and r["limits"]["max_ctx"] == 8192
    assert backend_profiles.resolve_model_profile(p, "otro") == {}


def test_ollama_es_el_unico_activo_por_defecto():
    allp = backend_profiles.load_all()
    assert list(allp) == ["ollama"] and allp["ollama"].enabled and backend_profiles.get_chain_order() == []


# ── BE-01: cadena de respaldo ───────────────────────────────────────────────────────────────────────────────────────────────
class R:
    def __init__(self, c="x"):
        self.content, self.tool_calls, self.usage = c, [], {}


def test_primario_cae_responde_el_siguiente_y_se_muestra():
    visto = []

    async def mal(m, o):
        visto.append(("a", m, o))
        raise BackendError("connect", "ConnectError")

    async def bien(m, o):
        visto.append(("b", m, o))
        return R("desde b")
    t = [0.0]
    ch = backend_chain.BackendChain([("ollama", mal), ("llama", bien)], cooldown_s=30, clock=lambda: t[0])
    msgs, opts = [{"role": "user", "content": "hola"}], {"tools": [{"name": "t"}], "permission_mode": "plan"}
    r = run(ch.chat(msgs, opts))
    assert r.content == "desde b" and r.usage["backend_id"] == "llama"
    st = ch.status()
    assert st["last_switch"]["from"] == "ollama" and st["last_switch"]["to"] == "llama"
    assert st["entries"][0]["state"] == "cooldown" and st["entries"][0]["cooldown_left_s"] == 30
    # el segundo backend recibió exactamente lo mismo (permisos y herramientas intactos)
    assert visto[0][1] == visto[1][1] == msgs and visto[0][2] == visto[1][2] == opts
    # en enfriamiento no se vuelve a llamar al primario; tras el enfriamiento, sí
    run(ch.chat(msgs, opts))
    assert [v[0] for v in visto].count("a") == 1
    t[0] = 31.0
    run(ch.chat(msgs, opts))
    assert [v[0] for v in visto].count("a") == 2


def test_error_de_peticion_se_propaga_sin_cambiar_de_backend():
    llamadas = []

    async def a(m, o):
        llamadas.append("a")
        raise BackendError("http", "HTTP 400", 400)

    async def b(m, o):
        llamadas.append("b")
        return R()
    with pytest.raises(BackendError):
        run(backend_chain.BackendChain([("ollama", a), ("llama", b)]).chat([], {}))
    assert llamadas == ["a"]


def test_si_ya_salio_texto_no_se_repite_en_otro():
    async def a(m, o):
        o["on_delta"]("hola")
        raise BackendError("timeout", "x")

    async def b(m, o):
        return R()
    got = []
    with pytest.raises(BackendError):
        run(backend_chain.BackendChain([("ollama", a), ("llama", b)]).chat([], {"on_delta": got.append}))
    assert got == ["hola"]


def test_todos_fallan():
    async def a(m, o):
        raise BackendError("connect", "x")
    with pytest.raises(backend_chain.AllBackendsFailed) as e:
        run(backend_chain.BackendChain([("ollama", a), ("llama", a)]).chat([], {}))
    assert set(e.value.errors) == {"ollama", "llama"}


def test_build_chain_solo_incluye_backends_activos_y_sondeados(fake_factory, monkeypatch):
    f = fake_factory(mode="openai")
    p, _ = backend_profiles.save_profile({"id": "llama", "kind": "openai_compat", "base_url": f.url})

    async def prim(m, o):
        return R()
    assert len(backend_chain.build_chain(prim, "m1").entries) == 1
    run(backend_probes.run_battery(backend_iface.build(p), "m1", CFG, only=["turn"]))
    backend_profiles.activate("llama", "m1")
    backend_profiles.set_chain_order(["ollama", "llama"])
    ch = backend_chain.build_chain(prim, "m1")
    assert [e[0] for e in ch.entries] == ["ollama", "llama"]
    assert backend_chain.maybe_wrap(prim, "m1") is prim                        # apagado por defecto
    monkeypatch.setenv("ANDROMEDA_BACKEND_CHAIN", "1")
    assert backend_chain.maybe_wrap(prim, "m1") is not prim
    r = run(ch.entries[1][1]([{"role": "user", "content": "hola"}], {}))       # make_chat del adaptador compatible con OpenAI
    assert r.content == "OK"


def test_modelo_sin_capacidad_desactiva_solo_esa_funcion(fake_factory):
    f = fake_factory(logprobs="none")
    run(backend_probes.run_battery(adapter(f), "m1", CFG, only=["turn", "logprobs", "tools"]))
    g = backend_chain.feature_gate("ollama", "m1", ["logprobs", "tools"])
    assert g["ok"] is False and [d["capability"] for d in g["disabled"]] == ["logprobs"] and g["disabled"][0]["reason"]


# ── Rutas ───────────────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_rutas_flujo_completo(fake_factory):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.routes import ad4_backends
    f = fake_factory(mode="openai")
    app = FastAPI()
    app.include_router(ad4_backends.router)
    c = TestClient(app)
    assert c.post("/api/backends/profiles", json={"id": "llama", "kind": "openai_compat", "base_url": "http://u:p@127.0.0.1:1"}).status_code == 400
    assert c.post("/api/backends/profiles", json={"id": "llama", "kind": "openai_compat", "base_url": f.url}).json()["ok"]
    assert c.post("/api/backends/llama/activate", json={"model": "m1"}).status_code == 409        # sin sondas
    pr = c.post("/api/backends/llama/probe", json={"model": "m1", "only": ["turn", "logprobs"], "ctx_tokens": 256}).json()
    assert pr["caps"]["logprobs"]["available"] is True
    assert c.post("/api/backends/llama/activate", json={"model": "m1"}).json()["ok"]
    cap = c.get("/api/backends/llama/capabilities", params={"model": "m1"}).json()
    assert cap["capabilities"]["logprobs"]["available"] and not cap["capabilities"]["tools"]["available"]
    assert c.get("/api/backends/gate", params={"backend_id": "llama", "model": "m1", "requires": "tools"}).json()["ok"] is False
    lst = c.get("/api/backends").json()
    assert {b["id"] for b in lst["backends"]} == {"ollama", "llama"}
    assert c.put("/api/backends/chain", json={"order": ["ollama", "zzz"]}).status_code == 400
    assert c.post("/api/backends/nope/probe", json={"model": "m"}).status_code == 404
    assert c.delete("/api/backends/profiles/llama").json()["ok"]
