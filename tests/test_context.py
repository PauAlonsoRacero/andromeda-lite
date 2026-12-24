"""§4.3 puntos 1, 2, 4, 5 — medición, num_ctx estable, orden de capas, presupuesto por capas."""
import asyncio
import time

import pytest

from app.agent.loop import AgentLoop, ModelReply
from app.agent.tools import ToolContext, default_registry
from app.context.layers import (
    RESERVE_FRACTION,
    STABLE_LAYERS,
    ContextAssembler,
    LayerError,
    trim_history,
    trim_text,
)
from app.context.meter import (
    DEFAULT_CHARS_PER_TOKEN,
    ContextMeter,
    Usage,
    detect_lang,
    truncation_suspected,
    usage_from_ollama,
)
from app.context.numctx import SessionNumCtx, choose_num_ctx
from app.core.workspace import Workspace

EST = lambda t: len(t or "") // 4        # noqa: E731


# ── 1. medición ─────────────────────────────────────────────────────────────
def test_usage_from_ollama_extrae_conteos_y_tiempos():
    r = {"prompt_eval_count": 120, "eval_count": 40, "total_duration": 3_000_000_000, "load_duration": 2_500_000_000,
         "prompt_eval_duration": 100_000_000, "eval_duration": 400_000_000}
    u = usage_from_ollama("m", 4096, 480, "es", r)
    assert (u.prompt_eval_count, u.eval_count, u.total_ms, u.load_ms) == (120, 40, 3000.0, 2500.0) and u.reloaded
    assert usage_from_ollama("m", 4096, 10, "es", {"done": True}) is None


def test_alerta_de_truncado():
    assert truncation_suspected(4090, 4096) and truncation_suspected(4096, 4096)
    assert not truncation_suspected(3000, 4096) and not truncation_suspected(None, 4096) and not truncation_suspected(10, None)
    assert truncation_suspected(900, 1000, margin=100) and not truncation_suspected(899, 1000, margin=100)


def test_estimador_se_calibra_con_las_muestras_y_persiste(tmp_path):
    db = tmp_path / "ctx.db"
    m = ContextMeter(db)
    assert m.chars_per_token("es") == DEFAULT_CHARS_PER_TOKEN and m.estimate("x" * 400, "es") == 100
    for _ in range(5):
        m.record(Usage("m", 8192, prompt_eval_count=200, eval_count=10, prompt_chars=600, lang="es"))    # 3 car/token
    assert m.chars_per_token("es") == pytest.approx(3.0, abs=0.01)
    assert m.estimate("x" * 600, "es") == 200 and m.chars_per_token("en") == DEFAULT_CHARS_PER_TOKEN
    m2 = ContextMeter(db)                                             # sobrevive al reinicio
    assert m2.chars_per_token("es") == pytest.approx(3.0, abs=0.01) and m2.calibration()["es"]["samples"] == 5
    assert len(m2.recent(10)) == 5 and m2.recent(10, "otro") == []


def test_muestras_truncadas_o_cortas_no_calibran(tmp_path):
    m = ContextMeter(tmp_path / "c.db")
    m.record(Usage("m", 1000, prompt_eval_count=1000, eval_count=1, prompt_chars=9000, lang="es"))      # truncado
    m.record(Usage("m", 1000, prompt_eval_count=20, eval_count=1, prompt_chars=50, lang="es"))          # muy corta
    assert m.chars_per_token("es") == DEFAULT_CHARS_PER_TOKEN and len(m.recent(5)) == 2
    assert m.recent(5)[1]["truncated"] == 1


def test_detect_lang():
    assert detect_lang("Quiero que me expliques por qué la caché del modelo no se reutiliza en cada turno") == "es"
    assert detect_lang("Please explain why the cache is not reused between turns of the conversation") == "en"


# ── 2. num_ctx estable ──────────────────────────────────────────────────────
def test_num_ctx_se_fija_por_modelo_en_la_sesion():
    s = SessionNumCtx()
    a = s.get("m", 16)
    assert s.get("m", 64).num_ctx == a.num_ctx            # aunque cambie la memoria libre, no se toca
    assert s.get("otro", 64).num_ctx > a.num_ctx - 1
    s.reset("m")
    assert s.get("m", 64).num_ctx >= a.num_ctx


def test_num_ctx_poca_memoria_avisa_y_propone_reducciones():
    c = choose_num_ctx("m", 4)
    assert c.num_ctx == 4096 and any("Poca memoria" in w for w in c.warnings) and c.reductions
    assert any("64k" in w for w in choose_num_ctx("m", 32).warnings)


def test_num_ctx_respeta_el_maximo_del_modelo_y_el_entorno(monkeypatch):
    assert choose_num_ctx("m", 32, model_max_ctx=2048).num_ctx == 2048
    monkeypatch.setenv("ANDROMEDA_NUM_CTX", "12000")
    assert choose_num_ctx("m", 4).num_ctx == 12000


# ── 4. orden de capas y prefijo cacheable ───────────────────────────────────
def _asm(num_ctx=8000):
    a = ContextAssembler(num_ctx, EST)
    a.set("system", "Eres Andromeda.")
    a.set_tools([{"type": "function", "function": {"name": "read_file", "description": "lee", "parameters": {}}}])
    a.set("instructions", "Responde en español.")
    a.set("memory_index", "- perfil: Pau")
    a.set("skills", "skill: resumir")
    a.set("symbol_map", "main.py: foo()")
    return a


def test_orden_fijo_de_las_capas():
    a = _asm()
    a.set_history([{"role": "user", "content": "hola"}, {"role": "assistant", "content": "qué tal"}])
    a.set_turn("¿y ahora?", retrieved="DOC: dato recuperado")
    msgs, tools, _ = a.fit()
    orden = [m["content"] for m in msgs]
    assert orden[:5] == ["Eres Andromeda.", "Responde en español.", "- perfil: Pau", "skill: resumir", "main.py: foo()"]
    assert [m["role"] for m in msgs[5:]] == ["user", "assistant", "user"] and msgs[-1]["content"].startswith("DOC: dato recuperado")
    assert msgs[-1]["content"].endswith("¿y ahora?") and tools


@pytest.mark.parametrize("capa", STABLE_LAYERS[2:] + ("system",))
def test_prohibido_datos_volatiles_en_capas_1_a_5(capa):
    if capa == "tools":
        return
    with pytest.raises(LayerError, match="estable"):
        _asm().set(capa, "Hoy es lunes 19 de octubre, 10:42", volatile=True)


def test_prefijo_estable_entre_turnos_y_cambia_si_se_toca_el_principio():
    a, b = _asm(), _asm()
    a.set_history([{"role": "user", "content": "uno"}])
    b.set_history([{"role": "user", "content": "uno"}, {"role": "assistant", "content": "x"}, {"role": "user", "content": "dos"}])
    b.set_turn("distinto", retrieved="recuerdo nuevo")
    assert a.stable_prefix_hash() == b.stable_prefix_hash()           # historial/turno/recuperado no tocan ①–⑤
    b.set("memory_index", "- perfil: Pau\n- reciente: algo")
    assert a.stable_prefix_hash() != b.stable_prefix_hash()


# ── 5. presupuesto por capas ────────────────────────────────────────────────
def test_cada_capa_se_recorta_a_su_tope_y_el_historial_no_paga():
    a = ContextAssembler(2000, EST)
    a.set("system", "S" * 100)
    a.set("instructions", "I" * 8000)                    # 2000 tokens: muy por encima de 15 % (=300)
    a.set("memory_index", "M" * 4000)
    a.set("symbol_map", "P" * 4000)                      # tope 10 % = 200
    hist = [{"role": "user", "content": "a" * 40}, {"role": "assistant", "content": "b" * 40}] * 3
    a.set_history(hist)
    a.set_turn("pregunta", retrieved="R" * 4000)         # tope 20 % = 400
    msgs, _, rep = a.fit()
    por = {r.name: r for r in rep.layers}
    assert por["instructions"].tokens_after + por["memory_index"].tokens_after <= 300 + 12
    assert por["symbol_map"].tokens_after <= 200 + 12 and por["retrieved"].tokens_after <= 400 + 12
    assert por["instructions"].trimmed and por["symbol_map"].trimmed and por["retrieved"].trimmed
    assert not por["history"].trimmed and len([m for m in msgs if m["role"] in ("user", "assistant")]) == 7
    assert "recortado por presupuesto" in msgs[1]["content"]


def test_reserva_de_respuesta_y_limites():
    a = _asm(1000)
    a.set_history([{"role": "user", "content": "x" * 400}] * 10)
    a.set_turn("fin")
    msgs, _, rep = a.fit()
    assert rep.reserve == int(1000 * RESERVE_FRACTION) and rep.used + rep.reserve <= 1000
    assert msgs[-1]["content"] == "fin"                                  # el turno actual nunca se recorta
    for malo in (0.05, 0.5):
        with pytest.raises(LayerError):
            ContextAssembler(1000, EST, reserve=malo)


def test_esquemas_de_herramientas_no_se_cortan_a_medias_se_avisa():
    a = ContextAssembler(400, EST)
    a.set_tools([{"type": "function", "function": {"name": f"t{i}", "description": "d" * 80, "parameters": {}}} for i in range(10)])
    _, tools, rep = a.fit()
    assert len(tools) == 10 and any("expón menos herramientas" in w for w in rep.warnings)
    assert [r for r in rep.layers if r.name == "tools"][0].over_budget


def test_trimmers():
    assert trim_text("abc", 100, EST) == "abc"
    t = trim_text("palabra " * 500, 50, EST)
    assert EST(t) <= 50 and t.endswith("presupuesto de contexto]")
    assert trim_text("x" * 1000, 0, EST) == ""
    h = [{"role": "user", "content": "u1" * 50}, {"role": "assistant", "content": "a1" * 50},
         {"role": "tool", "content": "t" * 100}, {"role": "user", "content": "ultimo"}]
    r = trim_history(h, 20, EST)
    assert r[-1]["content"] == "ultimo" and r[0]["role"] != "tool" and len(r) < len(h)
    h2 = [{"role": "user", "content": "u"}, {"role": "assistant", "content": "a"}, {"role": "tool", "content": "t"},
          {"role": "assistant", "content": "ok"}, {"role": "user", "content": "x" * 400}]
    assert trim_history(h2, 10, EST) == [h2[-1]]                         # el último mensaje de usuario se conserva siempre


# ── bucle: medición real y alerta ───────────────────────────────────────────
def _ws(tmp_path):
    w = Workspace(root=(tmp_path / "ws").resolve() if (tmp_path / "ws").exists() else tmp_path.resolve())
    w.checkpoint = w.versions.begin("c", "t")
    return w


def test_el_bucle_registra_uso_calibra_y_alerta_de_truncado(tmp_path):
    meter = ContextMeter(tmp_path / "m.db")
    ws = _ws(tmp_path)
    resp = iter([ModelReply("", [{"name": "list_dir", "arguments": {}}], usage={"prompt_eval_count": 90, "eval_count": 5}),
                 ModelReply("fin", usage={"prompt_eval_count": 4090, "eval_count": 3})])

    async def chat(messages, opts):
        return next(resp)
    texto = "Quiero que me expliques por qué el contexto es importante para el modelo. " * 12
    r = asyncio.run(AgentLoop(default_registry(), chat, ToolContext(ws), num_ctx=4096, meter=meter, model="m").run(
        [{"role": "user", "content": texto}]))
    tipos = [e["type"] for e in r.events]
    assert tipos.count("usage") == 2 and "warning" in tipos and "context" in tipos
    ultimo = [e for e in r.events if e["type"] == "usage"][-1]
    assert ultimo["truncated"] is True and len(meter.recent(5)) == 2


def test_el_bucle_recorta_el_historial_antiguo_con_poca_ventana(tmp_path):
    ws = _ws(tmp_path)
    vistos = []

    async def chat(messages, opts):
        vistos.append(messages)
        return ModelReply("ok")
    hist = [{"role": "user", "content": f"mensaje antiguo {i} " + "relleno " * 60} for i in range(30)]
    asyncio.run(AgentLoop(default_registry(), chat, ToolContext(ws), num_ctx=1024, meter=ContextMeter(tmp_path / "m.db"), model="m").run(
        [*hist, {"role": "user", "content": "PREGUNTA FINAL"}]))
    enviados = vistos[-1]          # vistos[0] es la petición de resumen (§4.3-6: resumir antes de descartar)
    assert enviados[-1]["content"] == "PREGUNTA FINAL" and len(enviados) < len(hist)
    assert sum(len(m["content"]) for m in enviados) / 3.5 < 1024


def test_sin_num_ctx_el_bucle_no_toca_el_contexto(tmp_path):
    ws = _ws(tmp_path)
    vistos = []

    async def chat(messages, opts):
        vistos.append(messages)
        return ModelReply("ok")
    msgs = [{"role": "user", "content": "x" * 5000}] * 5
    asyncio.run(AgentLoop(default_registry(), chat, ToolContext(ws)).run(msgs))
    assert len(vistos[0]) == 5


# ── API ─────────────────────────────────────────────────────────────────────
def test_api_context_y_num_ctx_en_el_trabajo(tmp_path, monkeypatch):
    import app.routes.agent as ar
    from app.agent import capabilities as caps_mod
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "ws"))
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    monkeypatch.setenv("ANDROMEDA_NUM_CTX", "6000")
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    recibidas = []

    def fabrica(base, model, **k):
        recibidas.append(k)

        async def chat(messages, opts):
            return ModelReply("hecho", usage={"prompt_eval_count": 300, "eval_count": 7})
        return chat
    monkeypatch.setattr(ar, "make_chat", fabrica)

    async def caps(*a, **k):
        return caps_mod.ModelCaps(tools=True)
    monkeypatch.setattr(ar, "model_capabilities", caps)
    ar._METERS.clear()
    from fastapi.testclient import TestClient

    from app import create_app
    from app.core.inference_tuning import options_from_hardware
    app = create_app()
    with TestClient(app) as c:
        jid = c.post("/api/agent/jobs", json={"messages": [{"role": "user", "content": "hola"}], "model": "m"}).json()["job_id"]
        fin = time.time() + 5
        while time.time() < fin:
            r = c.get(f"/api/agent/jobs/{jid}").json()
            if r["status"] == "done":
                break
            time.sleep(0.05)
        # Q7: además de num_ctx, el agente manda las mismas opciones de hardware que el chat (num_batch/num_thread en un Mac):
        # se comparan con las de ESTE equipo en vez de exigir que no haya ninguna (en Linux sin datos de hardware no hay).
        opts = recibidas[0]["options"]
        assert opts["num_ctx"] == 6000
        assert opts == options_from_hardware({"num_ctx": 6000}, getattr(app.state, "hardware", None))
        tipos = [e["type"] for e in r["events"]]
        assert "num_ctx" in tipos and "usage" in tipos and "context" in tipos
        info = c.get("/api/agent/context", params={"model": "m"}).json()
        assert info["num_ctx"]["num_ctx"] == 6000 and len(info["recent"]) == 1 and info["recent"][0]["prompt_eval_count"] == 300
