"""NEW-119 — inspector de contexto: las capas suman el total, el truncado silencioso avisa, la vista no enseña secretos ni otro
ámbito y quitar/colapsar una pieza protegida requiere permiso. `context_stats`: solo lectura, cifras del propio contexto."""
import asyncio
import json

import pytest

from app.context import inspector as ins
from app.context.layers import ContextAssembler


def _est(t: str) -> int:
    return max(1, len(t) // 4) if t else 0


def _stats(num_ctx=4096, hist=None):
    a = ContextAssembler(num_ctx, _est)
    a.set("system", "Eres Andromeda. " * 20)
    a.set("instructions", "Responde en español. " * 10)
    a.set_tools([{"type": "function", "function": {"name": "read_file", "description": "x" * 200, "parameters": {}}}])
    a.set_history(hist or [{"role": "user", "content": "hola " * 50}, {"role": "assistant", "content": "qué tal " * 40},
                           {"role": "user", "content": "resume"}])
    _, _, rep = a.fit()
    return rep.as_dict()


def test_las_capas_suman_el_total():
    v = ins.inspect(_stats())
    assert v["total"] == sum(c["tokens"] for c in v["layers"]) == v["used"]
    assert v["free"] == v["num_ctx"] - v["used"] - v["reserve"]
    assert [c["layer"] for c in v["layers"]][:3] == ["system", "tools", "instructions"]
    assert not any(w["key"] == "sum_mismatch" for w in v["warnings"])


def test_descuadre_se_avisa_no_se_maquilla():
    st = _stats()
    st["used"] += 7
    assert any(w["key"] == "sum_mismatch" for w in ins.inspect(st)["warnings"])


def test_truncado_silencioso_por_prompt_eval_count():
    st = _stats(num_ctx=2048)
    v = ins.inspect(st, {"prompt_eval_count": 2047, "num_ctx": 2048, "eval_count": 3})
    assert any(w["key"] == "truncated" for w in v["warnings"])
    v2 = ins.inspect(st, {"prompt_eval_count": 300, "num_ctx": 2048})
    assert not any(w["key"] == "truncated" for w in v2["warnings"])


def test_estimacion_mayor_que_num_ctx_y_recuento_menor_es_recorte():
    st = _stats(num_ctx=8192)
    st.update(num_ctx=512, used=900)
    st["layers"][-1]["tokens_after"] += 900 - sum(c["tokens_after"] for c in st["layers"])
    v = ins.inspect(st, {"prompt_eval_count": 400, "num_ctx": 512})
    assert any(w["key"] == "truncated" and "silencioso" in w["text"] for w in v["warnings"])


def test_aviso_al_acercarse_al_limite():
    big = [{"role": "user", "content": "x" * 12000}, {"role": "user", "content": "y"}]
    v = ins.inspect(_stats(num_ctx=4096, hist=big))
    assert any(w["key"] == "near_limit" for w in v["warnings"])


def test_vista_sin_contenido_y_peticion_cruda_redactada():
    v = ins.inspect(_stats())
    assert "Eres Andromeda" not in json.dumps(v, ensure_ascii=False)          # la vista son cifras
    msgs = [{"role": "system", "content": "clave sk-ABCDEFGHIJKLMNOPQRSTUVWX12345 y correo ana@example.com"},
            {"role": "user", "content": "hola"}]
    raw = ins.raw_request(msgs)
    txt = json.dumps(raw, ensure_ascii=False)
    assert "sk-ABCDEFGHIJKLMNOPQRSTUVWX12345" not in txt and "ana@example.com" not in txt and raw["redacted"] >= 1
    assert msgs[0]["content"].startswith("clave sk-")                         # la entrada no se muta


def test_otro_ambito_no_ve_el_contexto():
    ins.check_scope({"conv_id": "c1", "project_id": "p1"}, {"conv_id": "c1", "project_id": "p1"})
    with pytest.raises(ins.ScopeError):
        ins.check_scope({"conv_id": "c1"}, {"conv_id": "c2"})
    with pytest.raises(ins.ScopeError):
        ins.check_scope({"conv_id": "c1", "project_id": "p1"}, {"conv_id": "c1", "project_id": "p2"})
    with pytest.raises(ins.ScopeError):
        ins.check_scope({"conv_id": "c1", "incognito": True}, {"conv_id": "c1"})


def test_acciones_y_permiso_en_piezas_protegidas():
    msgs = [{"role": "system", "content": "base"}, {"role": "user", "content": "viejo " * 30},
            {"role": "assistant", "content": "r"}, {"role": "user", "content": "actual"}]
    m2, pins = ins.apply_action(msgs, "collapse", 1)                           # no protegida: sin permiso
    assert m2[1]["content"].startswith("[colapsado") and msgs[1]["content"].startswith("viejo")
    for i in (0, 3):                                                          # sistema y último mensaje del usuario
        for acc in ("remove", "collapse"):
            with pytest.raises(ins.NeedsApproval):
                ins.apply_action(msgs, acc, i)
    _, pins = ins.apply_action(msgs, "pin", 2)
    with pytest.raises(ins.NeedsApproval):
        ins.apply_action(msgs, "remove", 2, pins=pins)
    m3, pins3 = ins.apply_action(msgs, "remove", 2, pins=pins, approved=True)
    assert len(m3) == 3 and pins3 == set()
    m4, pins4 = ins.apply_action(msgs, "remove", 1, pins={2})
    assert pins4 == {1} and m4[1]["role"] == "assistant"                       # los fijados se reindexan
    _, p5 = ins.apply_action(msgs, "unpin", 2, pins={2})
    assert p5 == set()


def test_context_stats_es_solo_lectura_y_lee_su_propio_contexto(tmp_path):
    from app.agent.registry import build_registry
    from app.agent.tools import ToolContext
    from app.core.workspace import Workspace
    reg = build_registry()
    t = reg.get("context_stats")
    assert t is not None and t.read_only and not t.external
    ctx = ToolContext(Workspace(tmp_path), extra={})
    assert "Aún no hay" in t.handler(ctx, {})
    ctx.extra["context_stats"] = _stats(num_ctx=2048)
    ctx.extra["context_usage"] = {"prompt_eval_count": 2047, "num_ctx": 2048}
    d = json.loads(t.handler(ctx, {}))
    assert d["num_ctx"] == 2048 and sum(d["layers"].values()) == d["used"]
    assert any("truncarse" in w for w in d["warnings"])
    assert "Eres Andromeda" not in json.dumps(d, ensure_ascii=False)


def test_el_bucle_guarda_stats_y_emite_capas(tmp_path):
    from app.agent.loop import AgentLoop, ModelReply
    from app.agent.registry import build_registry
    from app.agent.tools import ToolContext
    from app.core.workspace import Workspace

    class Meter:
        def estimate(self, text, model=None, lang=None):
            return _est(text)

        def record(self, u):
            pass

    async def chat(messages, opts):
        return ModelReply("hecho", usage={"prompt_eval_count": 120, "eval_count": 5})
    ctx = ToolContext(Workspace(tmp_path), extra={})
    loop = AgentLoop(build_registry(), chat, ctx, num_ctx=4096, meter=Meter())
    asyncio.run(loop.run([{"role": "system", "content": "s"}, {"role": "user", "content": "hola"}]))
    assert ctx.extra["context_stats"]["num_ctx"] == 4096
    assert ctx.extra["context_usage"]["prompt_eval_count"] == 120
    evs = [e for e in loop.events if isinstance(e, dict) and e.get("type") == "context"]
    assert evs and sum(c["tokens"] for c in evs[-1]["layers"]) == evs[-1]["used"]
