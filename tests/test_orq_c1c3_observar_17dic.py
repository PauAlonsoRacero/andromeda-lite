"""ORQ C1 + C3 (17-dic, solo observar): el orquestador por fases deja un snapshot SIN contenido de cada decisión que permite
reproducirla (replay puro) y el registro persistente guarda los tiempos de carga y prefill que mide el proveedor.
Nada de esto cambia qué modelo se elige ni qué herramientas se ofrecen."""
import asyncio
import json

from app.agent import phase_replay as rp
from app.agent import phase_router as pr

from test_orquestador_fases_17dic import INSTALADOS, PERF, _fake_loop, _router

CENTINELA = "ZQX-CENTINELA-PRIVADO"


def _snaps(loop):
    return [p for t, p in loop.logs if t == "state_change" and p.get("state") == "phase_decision"]


def _recorrido():
    """pequeño → (implementar) grande → (verificar) intento de bajar al mediano, con texto centinela en plan y prompt."""
    plan = []
    loop = _fake_loop(plan, model="pequeno:4b")
    loop._prompt_usuario = f"Haz el parser {CENTINELA}"
    r, act = _router(start="pequeno:4b")
    asyncio.run(r.at_safe_point(loop, [], 1))
    plan += [{"text": f"Implementar el parser {CENTINELA}", "status": "in_progress"},
             {"text": f"Ejecutar las pruebas {CENTINELA}", "status": "pending"}]
    asyncio.run(r.at_safe_point(loop, [], 2))
    plan[0]["status"], plan[1]["status"] = "done", "in_progress"
    asyncio.run(r.at_safe_point(loop, [], 3))
    asyncio.run(r.at_safe_point(loop, [], 4))
    return loop, r, act


def test_cada_punto_seguro_deja_un_snapshot_reproducible():
    loop, r, act = _recorrido()
    snaps = _snaps(loop)
    assert [s["n"] for s in snaps] == [1, 2, 3, 4] and act == ["grande:27b"]
    for s in snaps:
        res = rp.replay(s)
        assert res["status"] == "OK", res
        assert res["decision"] == s["decision"]
    assert snaps[1]["decision"]["action"] == "switch" and snaps[1]["outcome"]["action"] == "switch"
    assert snaps[2]["decision"]["action"] == "stay" and snaps[2]["decision"]["why"] == "histeresis"
    assert snaps[3]["decision"]["target"] == "mediano:12b" and snaps[3]["outcome"]["action"] == "skip"   # la guardia queda registrada
    assert snaps[3]["outcome"]["why"] == "pocas_rondas" and "fuentes" in snaps[3]["outcome"]["estimate"]


def test_replay_determinista_con_configuracion_congelada():
    loop, _r, _a = _recorrido()
    s = _snaps(loop)[1]
    primeras = rp.replay(s)
    assert all(rp.replay(json.loads(json.dumps(s))) == primeras for _ in range(100))


def test_el_snapshot_no_lleva_contenido_ni_huellas_del_plan():
    loop, _r, _a = _recorrido()
    crudo = json.dumps(_snaps(loop), ensure_ascii=False)
    assert CENTINELA not in crudo and "parser" not in crudo.lower()
    for s in _snaps(loop):
        assert not set(s) & {"text", "content", "prompt", "result", "plan", "plan_fp", "messages"}


def test_traza_historica_sin_features_es_insuficiente():
    viejo = {"state": "phase_stay", "phase": "sencilla", "reason": "sin_plan", "why": "histeresis"}
    res = rp.replay(viejo)
    assert res["status"] == "INSUFFICIENT_TRACE" and "features" in res["missing"]
    loop, _r, _a = _recorrido()
    s = json.loads(json.dumps(_snaps(loop)[1]))
    del s["features"]["tiers"]
    res = rp.replay(s)
    assert res["status"] == "INSUFFICIENT_TRACE" and "features.tiers" in res["missing"]


def test_replay_detecta_una_decision_que_no_cuadra():
    loop, _r, _a = _recorrido()
    s = json.loads(json.dumps(_snaps(loop)[1]))
    s["decision"]["target"] = "otro:1b"
    assert rp.replay(s)["status"] == "MISMATCH"


def test_version_distinta_se_avisa_sin_inventar():
    loop, _r, _a = _recorrido()
    s = json.loads(json.dumps(_snaps(loop)[0]))
    s["classifier"] = "otra"
    res = rp.replay(s)
    assert res["version_match"] is False and res["status"] in ("OK", "MISMATCH")


def test_orden_alterado_y_duplicados_se_detectan():
    loop, _r, _a = _recorrido()
    snaps = _snaps(loop)
    assert rp.check_sequence(snaps) == {"ok": True, "duplicates": [], "out_of_order": False, "gaps": []}
    mal = [snaps[0], snaps[2], snaps[1], snaps[1]]
    chk = rp.check_sequence(mal)
    assert chk["ok"] is False and chk["duplicates"] == [2] and chk["out_of_order"] is True
    assert rp.check_sequence([snaps[0], snaps[2]])["gaps"] == [2]


def test_las_decisiones_no_cambian_con_el_snapshot():
    """La refactorización a features es un solo camino: classify(señales) == classify_features(features(señales))."""
    S = pr.Signals
    casos = [S(plan=[{"text": "Implementar el parser", "status": "in_progress"}], rnd=2),
             S(plan=[{"text": "a", "status": "done"}], rnd=3),
             S(plan=[{"text": "Resumir", "status": "in_progress"}, {"text": "b", "status": "pending"}], prompt_complex=True),
             S(plan=[], last_tools=[("x", False), ("y", False)]),
             S(plan=[], forced="compleja"),
             S(plan=[{"text": "Ejecutar y arreglar", "status": "in_progress"}], blocked_step="Ejecutar y arreglar")]
    for s in casos:
        assert pr.classify(s) == pr.classify_features(pr.signal_features(s))


# ── C3: tiempos del proveedor en llm_call ────────────────────────────────────────────────────────────────────────────
class _EL:
    def __init__(self):
        self.ev = []

    def submit(self, session, type_, payload, **k):
        self.ev.append((type_, payload))


def _llm_calls(usage):
    from app.agent.loop import AgentLoop, ModelReply
    from app.agent.tools import ToolContext, default_registry
    from app.core.workspace import Workspace
    import tempfile
    from pathlib import Path
    root = Path(tempfile.mkdtemp()).resolve()
    el = _EL()

    async def chat(msgs, opts):
        return ModelReply(content="hola", usage=usage)
    loop = AgentLoop(default_registry(), chat, ToolContext(Workspace(root=root, versions=False)), model="m:1b", eventlog=el,
                     claims_check=False, max_rounds=2)
    asyncio.run(loop.run([{"role": "user", "content": "hola"}]))
    return [p for t, p in el.ev if t == "llm_call"]


def test_llm_call_guarda_carga_y_prefill_medidos():
    calls = _llm_calls({"prompt_eval_count": 120, "eval_count": 8, "load_duration": 2_500_000_000,
                        "prompt_eval_duration": 400_000_000, "eval_duration": 80_000_000, "prompt_eval_cached_count": 64})
    assert calls and calls[0]["load_ms"] == 2500.0 and calls[0]["prompt_ms"] == 400.0 and calls[0]["prompt_cached"] == 64


def test_en_caliente_la_carga_es_cero_medido_y_sin_dato_no_se_inventa():
    caliente = _llm_calls({"prompt_eval_count": 10, "eval_count": 2, "load_duration": 0, "prompt_eval_duration": 1_000_000})
    assert caliente[0]["load_ms"] == 0.0 and caliente[0]["prompt_ms"] == 1.0 and "prompt_cached" not in caliente[0]
    sin = _llm_calls({"prompt_eval_count": 10, "eval_count": 2})
    assert not {"load_ms", "prompt_ms", "prompt_cached"} & set(sin[0])
    nada = _llm_calls(None)
    assert not {"load_ms", "prompt_ms", "prompt_cached"} & set(nada[0])
    raro = _llm_calls({"load_duration": "x", "prompt_eval_duration": -5})
    assert not {"load_ms", "prompt_ms"} & set(raro[0])
