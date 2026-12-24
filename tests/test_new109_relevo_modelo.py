"""NEW-109 — relevo capaz → eficiente opcional y SECUENCIAL: lo decide el código (nunca el modelo), solo se propone si compensa con
datos medidos, se aplica si la persona acepta o activó el modo automático, una vez por tarea, y si el receptor cae se reanuda con
el capaz. Plan, mensajes y permisos son los mismos objetos (nada pasa como texto)."""
import asyncio
import json
from types import SimpleNamespace

from app.agent import model_handoff as mh

PERF = {
    "capaz:27b": {"clase": "adaptado", "parametros": "27B", "cuantizacion": "Q4_K_M",
                  "coste": {"tools": {"generacion_tok_s": 20.0}, "code": {"generacion_tok_s": 22.0}},
                  "herramientas": {"native": {"tools": {"p": 1.0}}}},
    "rapido:10b": {"clase": "adaptado", "parametros": "10B", "cuantizacion": "Q4_K_M",
                   "coste": {"tools": {"generacion_tok_s": 100.0}},
                   "herramientas": {"native": {"tools": {"p": 0.96}}, "structured": {"tools": {"p": 0.5}}}},
    "lento:3b": {"clase": "compatible", "parametros": "3B", "cuantizacion": "Q4_0", "coste": {"tools": {"generacion_tok_s": 15.0}},
                 "herramientas": {"native": {"tools": {"p": 1.0}}}},
}


def _est(tmp_path, **kw):
    base = dict(capaz="capaz:27b", eficiente="rapido:10b", remaining_rounds=9, pending_steps=3, tokens_per_round=350,
                context_tokens=2000, tool_mode="native", profiles=PERF, results_dir=tmp_path)
    return mh.estimate(**{**base, **kw})


def test_compensa_con_cifras_y_fuentes_a_la_vista(tmp_path):
    e = _est(tmp_path)
    assert e["compensa"] and e["motivo"] == "compensa" and e["rondas_estimadas"] == 6
    assert e["ahorro_s"] > e["coste_s"]["total"] * mh.MARGIN
    assert e["fuentes"]["recarga"].startswith("estimado") and e["fuentes"]["tok_s_eficiente"].startswith("medido")
    assert "recarga" in e["explicacion"] and "Solo un modelo cargado" in e["explicacion"]


def test_no_propone_sin_ventaja_calidad_medida_o_rondas(tmp_path):
    assert _est(tmp_path, eficiente="lento:3b")["motivo"] == "no_mas_rapido"
    assert _est(tmp_path, tool_mode="structured")["motivo"] == "calidad_insuficiente"       # medido en ESE formato: 0,5
    assert _est(tmp_path, eficiente="desconocido:1b")["motivo"] == "sin_medicion_velocidad"
    assert _est(tmp_path, pending_steps=1)["motivo"] == "pocas_rondas"
    assert _est(tmp_path, eficiente="rapido:10b-cloud")["motivo"] == "modelo_en_la_nube"
    e = _est(tmp_path, context_tokens=2_000_000)                                              # releer un contexto enorme no compensa
    assert e["motivo"] == "no_compensa" and not e["compensa"]


def test_recarga_y_prefill_medidos_usan_el_peor_ensayo(tmp_path):
    rep = {"source": "real", "results": [{"model": "rapido:10b", "median": {"load_ms": 1, "prompt_tokens_per_s": 9000},
                                          "trials": [{"load_ms": 6000, "prompt_tokens_per_s": 700}, {"load_ms": 1, "prompt_tokens_per_s": 9000}]}]}
    (tmp_path / "inference-live-rapido-1.json").write_text(json.dumps(rep))
    assert mh.load_seconds(PERF, "rapido:10b", tmp_path) == (6.0, "medido (peor ensayo, eval.inference_bench)")
    assert mh.prompt_tps(PERF, "rapido:10b", tmp_path)[0] == 700


class _Plan:
    def __init__(self, items):
        self.items = items

    def get(self, conv):
        return self.items


def _loop(plan, model="capaz:27b", mode="act"):
    ev, log = [], []
    async def chat_capaz(m, o):
        return "capaz"
    return SimpleNamespace(plan_store=_Plan(plan), conv_id="c", spans=[], model=model, mode=mode, max_rounds=10, tool_mode="native",
                           _chat_raw=chat_capaz, _emit=lambda **e: ev.append(e), _log=lambda t, **p: log.append((t, p)), ev=ev, logs=log)


PLAN = [{"text": "a", "status": "done"}, {"text": "b", "status": "pending"}, {"text": "c", "status": "pending"},
        {"text": "d", "status": "pending"}]


def _ctl(tmp_path, auto=False, activados=None):
    async def activate(base, m):
        (activados if activados is not None else []).append(m)
        return {"descargados": ["capaz:27b"]}

    async def chat_rapido(m, o):
        return "rapido"
    return mh.HandoffController(capaz="capaz:27b", eficiente="rapido:10b", auto=auto, make_chat=lambda m: chat_rapido,
                                activate=activate, profiles=PERF, results_dir=tmp_path, job_id="j1")


def test_propone_una_vez_y_solo_cambia_si_la_persona_acepta(tmp_path):
    act = []
    ctl, lp = _ctl(tmp_path, activados=act), _loop(PLAN)
    asyncio.run(ctl.at_safe_point(lp, [], 1))                     # ronda 1: aún en fase de plan
    assert ctl.state == "idle" and not lp.ev
    asyncio.run(ctl.at_safe_point(lp, [], 2))
    assert ctl.state == "proposed" and lp.ev[-1]["type"] == "model_handoff_proposal"
    assert lp.ev[-1]["respond_at"] == "/api/agent/jobs/j1/handoff" and lp.model == "capaz:27b" and not act
    asyncio.run(ctl.at_safe_point(lp, [], 3))                     # sin respuesta: sigue el capaz y no se repite la propuesta
    assert sum(e["type"] == "model_handoff_proposal" for e in lp.ev) == 1 and lp.model == "capaz:27b"
    assert ctl.respond(True)
    plan_antes = lp.plan_store
    asyncio.run(ctl.at_safe_point(lp, [{"role": "user", "content": "x"}], 4))
    assert ctl.state == "done" and lp.model == "rapido:10b" and act == ["rapido:10b"]
    assert lp.plan_store is plan_antes and lp.ev[-1]["type"] == "model_handoff" and lp.ev[-1]["unloaded"] == ["capaz:27b"]
    t, p = lp.logs[-1]
    assert t == "state_change" and p["state"] == "handoff" and p["pending"] == 3 and len(p["plan_sha"]) == 16
    assert "content" not in json.dumps(p)                          # checkpoint solo con metadatos
    assert not ctl.respond(True)                                   # sin bucles: ya no hay propuesta abierta


def test_rechazo_y_evaluacion_unica(tmp_path):
    ctl, lp = _ctl(tmp_path), _loop(PLAN)
    asyncio.run(ctl.at_safe_point(lp, [], 2))
    ctl.respond(False)
    for r in range(3, 8):
        asyncio.run(ctl.at_safe_point(lp, [], r))
    assert ctl.state == "declined" and lp.model == "capaz:27b" and ctl.evaluations == 1
    ctl2, lp2 = _ctl(tmp_path), _loop([{"text": "b", "status": "pending"}])   # 1 paso: no compensa → se descarta una vez
    for r in range(2, 8):
        asyncio.run(ctl2.at_safe_point(lp2, [], r))
    assert ctl2.state == "skipped" and ctl2.evaluations == 1 and not lp2.ev


def test_automatico_cambia_sin_preguntar_y_nunca_en_modo_plan(tmp_path):
    ctl, lp = _ctl(tmp_path, auto=True), _loop(PLAN)
    asyncio.run(ctl.at_safe_point(lp, [], 2))
    assert ctl.state == "done" and lp.model == "rapido:10b" and lp.ev[-1]["auto"] is True
    ctl2, lp2 = _ctl(tmp_path, auto=True), _loop(PLAN, mode="plan")
    asyncio.run(ctl2.at_safe_point(lp2, [], 2))
    assert ctl2.state == "idle" and lp2.model == "capaz:27b"


def test_caida_del_receptor_reanuda_con_el_capaz_una_sola_vez():
    llamadas, revert = [], []

    async def rapido(m, o):
        llamadas.append("rapido")
        raise ConnectionError("ollama cayó")

    async def capaz(m, o):
        llamadas.append("capaz")
        return "ok"
    fc = mh.FallbackChat(rapido, capaz, revert.append)
    assert asyncio.run(fc([], {})) == "ok" and asyncio.run(fc([], {})) == "ok"
    assert llamadas == ["rapido", "capaz", "capaz"] and len(revert) == 1 and fc.reverted


def test_bucle_real_planifica_con_el_capaz_y_ejecuta_con_el_eficiente(tmp_path):
    from app.agent.loop import AgentLoop, ModelReply
    from app.agent.plan import PlanStore, register_plan_tools
    from app.agent.tools import ToolContext, default_registry
    from app.core.workspace import Workspace
    root = tmp_path / "ws"
    root.mkdir()
    store = PlanStore(None)
    ctx = ToolContext(Workspace(root=root.resolve(), versions=False))
    ctx.extra.update(plan_store=store, conv_id="c")
    vistos = {"capaz": [], "rapido": []}

    async def capaz(msgs, opts):
        vistos["capaz"].append(len(msgs))
        return ModelReply(tool_calls=[{"name": "update_plan", "arguments": {"items": [
            {"text": "uno", "status": "in_progress"}, {"text": "dos", "status": "pending"}, {"text": "tres", "status": "pending"}]}}])

    async def rapido(msgs, opts):
        vistos["rapido"].append([m.get("role") for m in msgs])
        return ModelReply(content="Hecho.")
    act = []

    async def activate(base, m):
        act.append(m)
        return {"descargados": ["capaz:27b"]}
    ctl = mh.HandoffController(capaz="capaz:27b", eficiente="rapido:10b", auto=True, make_chat=lambda m: rapido, activate=activate,
                               profiles=PERF, results_dir=tmp_path)
    reg = default_registry()
    register_plan_tools(reg)
    loop = AgentLoop(reg, capaz, ctx, plan_store=store, conv_id="c", model="capaz:27b", claims_check=False,
                     max_rounds=10, handoff=ctl)
    res = asyncio.run(loop.run([{"role": "user", "content": "haz tres cosas"}]))
    assert len(vistos["capaz"]) == 1 and vistos["rapido"] and act == ["rapido:10b"]
    assert "tool" in vistos["rapido"][0]                         # el receptor ve el historial íntegro (resultado del plan incluido)
    assert loop.model == "rapido:10b" and any(e["type"] == "model_handoff" for e in res.events or loop.events)
    assert [i["text"] for i in store.get("c")] == ["uno", "dos", "tres"]


def test_sin_modelo_eficiente_configurado_no_hay_relevo(tmp_path):
    s = SimpleNamespace(memory_db_path=str(tmp_path / "memory.db"))
    kw = dict(model="capaz:27b", installed=["capaz:27b", "rapido:10b"], tool_mode="native", make_chat=lambda m: None, base="", job_id="j")
    assert mh.from_settings(s, **kw) is None                       # de serie: apagado
    (tmp_path / "ui_state.json").write_text(json.dumps({"andromeda_handoff_model": "rapido:10b"}))
    c = mh.from_settings(s, **kw)
    assert c is not None and c.auto is False and c.eficiente == "rapido:10b"
    (tmp_path / "ui_state.json").write_text(json.dumps({"andromeda_handoff_model": "otro:7b", "x": 1}))
    assert mh.from_settings(s, **kw) is None                       # no instalado
    (tmp_path / "ui_state.json").write_text(json.dumps({"andromeda_handoff_model": "rapido:10b-cloud", "x": 22}))
    assert mh.from_settings(s, **{**kw, "installed": None}) is None   # nube: nunca


def test_ruta_http_decision(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from app import create_app
    from app.agent.jobs import Job
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    with TestClient(create_app()) as c:
        assert c.post("/api/agent/jobs/nada/handoff", json={"accept": True}).status_code == 404
        from app.routes.agent import _jobs
        jm = _jobs(SimpleNamespace(app=c.app))
        jm._jobs["jx"] = Job(id="jx")
        assert c.post("/api/agent/jobs/jx/handoff", json={"accept": "si"}).status_code == 400
        assert c.post("/api/agent/jobs/jx/handoff", json={"accept": True}).status_code == 409    # sin propuesta abierta
        ctl = _ctl(tmp_path)
        ctl.state = "proposed"
        mh.register("jx", ctl)
        r = c.post("/api/agent/jobs/jx/handoff", json={"accept": False})
        assert r.status_code == 200 and r.json()["accept"] is False and ctl.decision is False
        mh.unregister("jx")
