"""§4.3-6/7/8/9 — limpiar resultados viejos, resumen incremental guardado (F11), reanclaje, plan/todo y recorte a 8.000."""
import asyncio

import pytest

from app.agent.loop import AgentLoop, ModelReply
from app.agent.plan import PlanStore, register_plan_tools, validate_items
from app.agent.tools import MAX_RESULT_CHARS, ToolContext, ToolError, ToolRegistry, default_registry
from app.context import compact as C
from app.context.meter import ContextMeter
from app.core.workspace import Workspace


def run(c):
    return asyncio.run(c)


def _tool_msgs(n, size=900):
    out = [{"role": "user", "content": "mira los archivos"}]
    for i in range(n):
        out.append({"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "read_file", "arguments": {"path": f"f{i}.py"}}}]})
        out.append({"role": "tool", "tool_name": "read_file", "content": "\n".join(f"linea {j}" for j in range(size // 8))})
    return out


# ── ① limpiar ───────────────────────────────────────────────────────────────
def test_limpia_resultados_viejos_y_conserva_los_recientes_sin_mutar():
    ms = _tool_msgs(5)
    orig = [dict(m) for m in ms]
    out, info = C.clear_old_tool_results(ms, keep_last=2)
    assert ms == orig                                              # entrada intacta
    tools = [m for m in out if m["role"] == "tool"]
    assert [C.CLEARED_MARK in m["content"] for m in tools] == [True, True, True, False, False]
    assert "`read_file f0.py`" in tools[0]["content"] and "vuelve a llamar" in tools[0]["content"]
    assert info["cleared"] == 3 and info["saved_chars"] > 0
    assert C.clear_old_tool_results(out, keep_last=2)[1]["cleared"] == 0     # idempotente


def test_no_toca_resultados_pequenos_ni_con_keep_mayor():
    ms = _tool_msgs(3, size=80)
    assert C.clear_old_tool_results(ms, keep_last=1)[1]["cleared"] == 0
    assert C.clear_old_tool_results(_tool_msgs(2), keep_last=5)[1]["cleared"] == 0


def test_limpia_tambien_en_modo_texto():
    bloque = lambda n: {"role": "user", "content": C.RESULTS_HEADER + f"\n[read_file]\n" + ("dato " * 200) + f"{n}"}   # noqa: E731
    ms = [{"role": "user", "content": "hola"}, {"role": "assistant", "content": "x"}, bloque(1),
          {"role": "assistant", "content": "y"}, bloque(2)]
    out, info = C.clear_old_tool_results(ms, keep_last=1)
    assert C.CLEARED_MARK in out[2]["content"] and C.CLEARED_MARK not in out[4]["content"] and info["cleared"] == 1


# ── ② resumen incremental ───────────────────────────────────────────────────
def _conv(n):
    return [{"role": "user" if i % 2 == 0 else "assistant", "content": f"mensaje {i} sobre el proyecto Orion"} for i in range(n)]


def test_resumen_incremental_solo_procesa_lo_nuevo_y_se_guarda(tmp_path):
    store = C.SummaryStore(tmp_path / "s.db")
    llamadas = []

    async def summ(prev, new):
        llamadas.append((prev, len(new)))
        return (prev + " | " if prev else "") + f"+{len(new)}"
    r1, i1 = run(C.summarize_incremental(store, "c1", _conv(6), summ))
    assert r1 == "+6" and i1["source"] == "llm" and llamadas == [("", 6)]
    r2, i2 = run(C.summarize_incremental(store, "c1", _conv(10), summ))
    assert llamadas[-1] == ("+6", 4) and r2 == "+6 | +4" and i2["reused"] == 6        # solo 4 mensajes nuevos
    r3, i3 = run(C.summarize_incremental(store, "c1", _conv(10), summ))
    assert i3["source"] == "stored" and len(llamadas) == 2 and r3 == r2                # sin cambios: ni llama al modelo
    store.close()
    store2 = C.SummaryStore(tmp_path / "s.db")                                         # sobrevive al reinicio
    assert run(C.summarize_incremental(store2, "c1", _conv(10), summ))[1]["source"] == "stored"


def test_se_invalida_si_cambia_algo_ya_resumido(tmp_path):
    store = C.SummaryStore(tmp_path / "s.db")
    llamadas = []

    async def summ(prev, new):
        llamadas.append((prev, len(new)))
        return "resumen"
    run(C.summarize_incremental(store, "c", _conv(6), summ))
    editada = _conv(8)
    editada[2] = {"role": "user", "content": "OTRO texto distinto"}
    _, info = run(C.summarize_incremental(store, "c", editada, summ))
    assert info["invalidated"] and llamadas[-1] == ("", 8)                              # desde cero


def test_sin_modelo_cae_a_extractivo_y_nunca_rompe(tmp_path):
    store = C.SummaryStore(tmp_path / "s.db")

    async def roto(prev, new):
        raise RuntimeError("Ollama caído")
    r, info = run(C.summarize_incremental(store, "c", _conv(8), roto))
    assert info["source"] == "extractive" and isinstance(r, str)


def test_compactar_conserva_sistema_skill_y_reglas_y_no_parte_pares(tmp_path):
    head = [{"role": "system", "content": "INSTRUCCIONES DEL PROYECTO"}]
    cuerpo = [{"role": "user", "content": "pregunta uno"}, {"role": "system", "content": "[Skill activa: resumen]\ncuerpo"},
              *_tool_msgs(4)[1:], {"role": "system", "content": "Regla del proyecto «py»:\nusa ruff"},
              *_tool_msgs(3)[1:], {"role": "user", "content": "ULTIMO"}]

    async def summ(prev, new):
        return "RESUMEN"
    out, info = run(C.compact_messages([*head, *cuerpo], store=C.SummaryStore(tmp_path / "s.db"), conv="c", keep_recent=5,
                                       summarizer=summ))
    assert info["compacted"] and out[0]["content"] == "INSTRUCCIONES DEL PROYECTO"
    assert C.SUMMARY_MARK in out[1]["content"] and "RESUMEN" in out[1]["content"]
    assert any(str(m["content"]).startswith("[Skill activa:") for m in out) and any(
        str(m["content"]).startswith("Regla del proyecto") for m in out)                # reanclaje de lo que solo vive en la charla
    assert out[-1]["content"] == "ULTIMO"
    resto = out[out.index(next(m for m in out if C.SUMMARY_MARK in m["content"])) + 1:]
    primero = next(m for m in resto if m["role"] != "system")
    assert primero["role"] != "tool"                                                    # sin resultado huérfano


def test_anchor_message():
    assert C.anchor_message("", "") is None
    m = C.anchor_message("haz X", "Plan vigente (0/1 hechos):\n[ ] a")
    assert "haz X" in m["content"] and "Plan vigente" in m["content"]


# ── plan / todo ─────────────────────────────────────────────────────────────
def test_validar_plan():
    assert validate_items(["a", {"text": "b", "status": "done"}]) == [{"text": "a", "status": "pending"}, {"text": "b", "status": "done"}]
    for malo, msg in (([], "lista no vacía"), ([{"text": ""}], "vacío"), ([{"text": "a", "status": "x"}], "no válido"),
                      ([{"text": "a", "status": "in_progress"}, {"text": "b", "status": "in_progress"}], "solo un paso"),
                      ([{"text": str(i)} for i in range(13)], "máximo")):
        with pytest.raises(ToolError, match=msg):
            validate_items(malo)


def test_plan_persiste_en_disco_y_en_incognito_no_toca_el_disco(tmp_path):
    s = PlanStore(tmp_path / "plans")
    s.set("conv/1", [{"text": "leer", "status": "done"}, {"text": "escribir", "status": "in_progress"}])
    assert PlanStore(tmp_path / "plans").render("conv/1").startswith("Plan vigente (1/2 hechos)")
    assert all(p.parent == tmp_path / "plans" for p in (tmp_path / "plans").iterdir())     # nombre saneado
    mem = PlanStore(None)
    mem.set("c", [{"text": "a", "status": "pending"}])
    assert mem.render("c") and not (tmp_path / "x").exists()


def test_herramienta_update_plan_y_se_reinyecta_cada_ronda(tmp_path):
    reg = default_registry()
    register_plan_tools(reg)
    ws = Workspace(root=tmp_path)
    store = PlanStore(tmp_path / "plans")
    ctx = ToolContext(ws, extra={"plan_store": store, "conv_id": "c"})
    vistos, n = [], {"i": 0}

    async def chat(messages, opts):
        vistos.append([str(m.get("content")) for m in messages])
        n["i"] += 1
        if n["i"] == 1:
            return ModelReply("", [{"name": "update_plan", "arguments": {"items": [{"text": "paso uno", "status": "in_progress"}]}}])
        return ModelReply("listo")
    res = run(AgentLoop(reg, chat, ctx, conv_id="c", plan_store=store).run([{"role": "user", "content": "tarea larga"}]))
    assert res.text == "listo"
    assert not any("Plan vigente" in t for t in vistos[0])                  # aún no había plan
    assert any("Plan vigente (0/1 hechos)" in t and "[~] paso uno" in t for t in vistos[1])
    with pytest.raises(ToolError, match="no está disponible"):
        reg.call("update_plan", {"items": ["a"]}, ToolContext(ws), "act")


def test_update_plan_esta_permitido_en_modo_plan():
    reg = default_registry()
    register_plan_tools(reg)
    assert "update_plan" in reg.names("plan")


# ── recorte a 8.000 ─────────────────────────────────────────────────────────
def test_resultado_largo_se_recorta_a_8000_con_aviso(tmp_path):
    (tmp_path / "grande.txt").write_text("\n".join(f"linea {i} " + "x" * 40 for i in range(2000)))
    reg = default_registry()
    out = reg.call("read_file", {"path": "grande.txt", "limit": 2000}, ToolContext(Workspace(root=tmp_path)), "act")
    assert MAX_RESULT_CHARS == 8000 and "[recortado:" in out and "offset/limit" in out and len(out) < 8400


# ── integración en el bucle ─────────────────────────────────────────────────
def test_el_bucle_limpia_resultados_viejos_antes_de_resumir(tmp_path):
    (tmp_path / "a.txt").write_text("\n".join("dato " * 10 for _ in range(60)))
    ws = Workspace(root=tmp_path)
    vistos, n = [], {"i": 0}

    async def chat(messages, opts):
        vistos.append([dict(m) for m in messages])
        n["i"] += 1
        if n["i"] <= 4:
            return ModelReply("", [{"name": "read_file", "arguments": {"path": "a.txt", "offset": n["i"]}}])   # distintas: no es un bucle
        return ModelReply("fin")
    loop = AgentLoop(default_registry(), chat, ToolContext(ws), num_ctx=2048, meter=ContextMeter(tmp_path / "m.db"), model="m")
    res = run(loop.run([{"role": "user", "content": "lee a.txt varias veces"}]))
    assert res.text == "fin"
    assert any(e["type"] == "context_clear" for e in res.events)
    ultimo = vistos[-1]
    tools = [m for m in ultimo if m["role"] == "tool"]
    crudos = [m for m in tools if C.CLEARED_MARK not in m["content"]]
    assert len(crudos) <= 2 and (not tools or C.CLEARED_MARK not in tools[-1]["content"])      # como mucho los 2 últimos, intactos
    assert len(tools) < 4 or any(C.CLEARED_MARK in m["content"] for m in tools) or any(e["type"] == "compacted" for e in res.events)


def test_una_orden_duradera_dada_en_el_turno_1_sobrevive_a_la_compactacion(tmp_path):
    """§4.3-7/12: «siempre termina con FIN» sólo vive en la conversación; el resumen la perdería."""
    cuerpo = [{"role": "user", "content": "A partir de ahora termina SIEMPRE tus respuestas con la palabra FIN."},
              {"role": "assistant", "content": "De acuerdo."}] + _conv(14) + [{"role": "user", "content": "¿qué hora es?"}]

    async def summ(prev, new):
        return "charla sobre Orion"                       # un resumen que NO menciona la orden
    out, info = run(C.compact_messages(cuerpo, store=None, conv="c", keep_recent=4, summarizer=summ))
    assert info["compacted"] and info["pinned"] == 1
    bloque = next(m for m in out if C.SUMMARY_MARK in str(m["content"]))["content"]
    assert "SIEMPRE tus respuestas con la palabra FIN" in bloque and "siguen vigentes" in bloque


def test_las_preguntas_y_charla_normal_no_se_fijan():
    old = [{"role": "user", "content": "¿siempre llueve en Badalona?"}, {"role": "user", "content": "me gusta el café"},
           {"role": "assistant", "content": "siempre te lo digo"}]
    assert C.pinned_directives(old) == []
    muchas = [{"role": "user", "content": f"nunca uses la palabra {i}"} for i in range(9)]
    p = C.pinned_directives(muchas)
    assert len(p) == C.MAX_PINNED and p[-1].endswith("8")


def test_esquemas_compactos_para_ventanas_pequenas():
    from app.agent.registry import build_registry
    reg = build_registry(memory=False)
    full, comp = reg.schemas("act"), reg.schemas("act", compact=True)
    n = lambda x: len(__import__("json").dumps(x, ensure_ascii=False))     # noqa: E731
    assert n(comp) < n(full) * 0.75
    for a, b in zip(full, comp, strict=True):
        assert a["function"]["name"] == b["function"]["name"]
        assert a["function"]["parameters"]["required"] == b["function"]["parameters"]["required"]
        assert set(a["function"]["parameters"]["properties"]) == set(b["function"]["parameters"]["properties"])
        assert all("description" not in v for v in b["function"]["parameters"]["properties"].values())


def test_el_bucle_compacta_los_esquemas_si_no_caben_y_lo_avisa(tmp_path):
    from app.agent.registry import build_registry
    vistos = []

    async def chat(messages, opts):
        vistos.append(opts.get("tools"))
        return ModelReply("ok")
    ws = Workspace(root=tmp_path)
    loop = AgentLoop(build_registry(memory=False), chat, ToolContext(ws), num_ctx=4096, meter=ContextMeter(tmp_path / "m.db"), model="m")
    res = run(loop.run([{"role": "user", "content": "hola"}]))
    assert any(e["type"] == "diagnostic" and "compactados" in e["text"] for e in res.events)
    assert "Ej." not in str(vistos[0])                         # se envió la versión compacta
    loop2 = AgentLoop(build_registry(memory=False), chat, ToolContext(ws), num_ctx=131072, meter=ContextMeter(tmp_path / "m2.db"), model="m")
    run(loop2.run([{"role": "user", "content": "hola"}]))
    assert "Ej." in str(vistos[-1])                            # con ventana grande, la descripción completa
