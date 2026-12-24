"""Fase 4 del maestro: caché de prefijo (P44), ContextEditor (P45) y presupuesto de tokens (P47)."""
import asyncio

import pytest

from app.context.editor import ContextEditor, load_config, tokens
from app.core import budget, prefix_telemetry as pt


# ── P44 ──────────────────────────────────────────────────────────────────────────────────────────
def test_hash_estable_ignora_espacios_y_cambia_con_contenido():
    assert pt.segment_hash("hola   mundo ") == pt.segment_hash("hola mundo")
    assert pt.segment_hash("hola mundo") != pt.segment_hash("hola mundo!")


def test_primer_corte_y_evitable():
    k = "conv-p44-a"
    base = {"herramientas": "tool A", "sistema": "Eres Andromeda", "historial": "h1", "mensaje": "hola"}
    assert pt.observe(k, base)["primer_corte"] is None
    r = pt.observe(k, {**base, "historial": "h1 h2", "mensaje": "otra"})
    assert r["primer_corte"] == "historial" and not r["evitable"]
    r = pt.observe(k, {**base, "sistema": "Eres Andromeda. Hora 2026-11-10 10:00"})
    assert r["primer_corte"] == "sistema" and r["evitable"] and "+Eres" in r["diff"]
    r = pt.observe(k, {**base, "herramientas": "tool A\ntool B"}, legit_changes={"herramientas"})
    assert r["primer_corte"] == "herramientas" and not r["evitable"]


def test_mensaje_nunca_es_corte():
    k = "conv-p44-b"
    pt.observe(k, {"sistema": "s", "mensaje": "a"})
    assert pt.observe(k, {"sistema": "s", "mensaje": "b"})["primer_corte"] is None


def test_volatiles_y_reuse_ratio():
    assert pt.volatile_in("hoy 2026-11-10T10:00:00 id 123e4567-e89b-12d3-a456-426614174000")
    assert pt.reuse_ratio(1000, 100) == 0.9
    assert pt.reuse_ratio(1000, 2000) == 0.0
    assert pt.reuse_ratio(1000, None) is None
    assert any("andromeda_prefix_reuse_ratio_bucket" in x for x in pt.prometheus_lines())


def test_orden_de_segmentos_estable_primero():
    assert pt.ORDEN.index("herramientas") < pt.ORDEN.index("sistema") < pt.ORDEN.index("historial") < pt.ORDEN.index("mensaje")
    assert pt.ORDEN.index("rag") > pt.ORDEN.index("historial")      # lo variable, al final


# ── P47 ──────────────────────────────────────────────────────────────────────────────────────────
def test_presupuesto_redistribuye_lo_no_usado():
    b = budget.ContextBudget(10000, pct=dict(budget.DEFAULT_PCT))
    caps = b.caps({"sistema": 0, "skill": 0, "memoria": 0, "web": 0, "herramientas": 0})
    assert caps["historial"] > int(10000 * 0.24) and caps["rag"] > int(10000 * 0.10)


def test_recorte_por_secciones_sin_cortar_frases():
    texto = "\n\n".join(f"Párrafo {i}. " + "palabra " * 60 for i in range(20))
    out = budget.trim_sections(texto, 200)
    assert budget.estimate(out) <= 230 and out.endswith("[… recortado por presupuesto de contexto]")
    cuerpo = out.rsplit("\n[…", 1)[0]
    assert all(p.strip().startswith("Párrafo") for p in cuerpo.split("\n\n"))


def test_nunca_supera_num_ctx_y_cascada():
    b = budget.ContextBudget(4000, pct=dict(budget.DEFAULT_PCT))
    bloques = {"sistema": "s " * 50, "rag": "\n\n".join("dato " * 80 for _ in range(30)), "historial": "h " * 100}
    out, cas = b.apply(bloques)
    assert sum(budget.estimate(t) for t in out.values()) + int(4000 * 0.18) <= 4000 * 1.05
    rag = next(x for x in cas["bloques"] if x["bloque"] == "rag")
    assert rag["recortado"] and rag["externo"]
    assert 0 < cas["saturacion"] <= 1.05


def test_calibracion_media_movil():
    m = "modelo-cal-test"
    r0 = budget.ratio(m, "prosa")
    budget.calibrate(m, "a" * 400, 200)        # 2.0 chars/token
    r1 = budget.ratio(m, "prosa")
    assert r1 < r0 and r1 >= 2.0
    assert budget.kind_of('{"a": 1, "b": 2, "c": 3}') == "json" and budget.kind_of("def f():\n  pass") == "codigo"


def test_saturacion_alta_avisa():
    b = budget.ContextBudget(1000, pct=dict(budget.DEFAULT_PCT))
    _, cas = b.apply({"historial": "x " * 2000, "rag": "y " * 2000})
    assert cas["aviso"]


# ── P45 ──────────────────────────────────────────────────────────────────────────────────────────
def _conv(n_tools=6, tam=2000, nombre="web_search"):
    m = [{"role": "system", "content": "SISTEMA"}, {"role": "user", "content": "pregunta"}]
    for i in range(n_tools):
        m.append({"role": "assistant", "content": "", "tool_calls": [{"function": {"name": nombre, "arguments": {}}}]})
        m.append({"role": "tool", "name": nombre, "args": {"q": f"c{i}"}, "content": "r" * tam})
    m.append({"role": "user", "content": "MENSAJE ACTUAL"})
    return m


def _run(c):
    return asyncio.run(c)


def test_bajo_umbral_no_toca():
    m = _conv(1, 100)
    r = _run(ContextEditor(100000).apply(m))
    assert r.messages is m and not r.cambios


def test_borra_antiguos_con_marcador_y_keep_last():
    m = _conv(6, 3000)
    r = _run(ContextEditor(4000).apply(m))
    tools = [x for x in r.messages if x.get("role") == "tool"]
    assert all("eliminado para ahorrar contexto" in t["content"] for t in tools[:-2])
    assert all(t["content"] == "r" * 3000 for t in tools[-2:])
    assert "web_search(q=c0)" in tools[0]["content"]
    assert r.messages[0]["content"] == "SISTEMA" and r.messages[-1]["content"] == "MENSAJE ACTUAL"


def test_clear_at_least_respetado():
    cfg = load_config()
    cfg["clear_tool_results"]["clear_at_least_tokens"] = 10 ** 6
    m = _conv(6, 3000)
    ed = ContextEditor(4000, cfg)
    out, cambios = ed._clear(m)
    assert out is m and cambios == []


def test_exclusiones_memoria():
    m = _conv(5, 3000, nombre="memory_save")
    r = _run(ContextEditor(4000).apply(m))
    assert not any("eliminado" in str(x.get("content")) for x in r.messages)


def test_resumen_incremental_con_num_ctx_y_sin_tocar_sistema():
    vistos = []

    async def resumir(previo, msgs, opciones):
        vistos.append((previo, opciones))
        return f"tarea: x (previo={len(previo)})"

    cfg = load_config()
    cfg["clear_tool_results"]["clear_at_least_tokens"] = 10 ** 6       # obliga a resumir
    ed = ContextEditor(3000, cfg, summarizer=resumir, summary_so_far="RESUMEN ANTERIOR")
    m = [{"role": "system", "content": "SISTEMA"}] + [{"role": "user" if i % 2 else "assistant", "content": "z" * 1500}
                                                      for i in range(10)] + [{"role": "user", "content": "MENSAJE ACTUAL"}]
    r = _run(ed.apply(m))
    assert vistos and vistos[0][0] == "RESUMEN ANTERIOR" and vistos[0][1]["num_ctx"] == 3000
    assert r.messages[0]["content"] == "SISTEMA" and "<summary>" in r.messages[1]["content"]
    assert r.messages[-1]["content"] == "MENSAJE ACTUAL"
    assert ed.summary_so_far.startswith("tarea")


def test_truncado_nunca_supera_num_ctx_ni_quita_sistema_ni_actual():
    m = [{"role": "system", "content": "SISTEMA"}] + [{"role": "user", "content": "q" * 2000} for _ in range(20)] + \
        [{"role": "user", "content": "MENSAJE ACTUAL"}]
    r = _run(ContextEditor(1500).apply(m))
    assert tokens(r.messages) <= 1500
    assert r.messages[0]["content"] == "SISTEMA" and r.messages[-1]["content"] == "MENSAJE ACTUAL"


def test_aviso_de_memoria_una_sola_ronda():
    ed = ContextEditor(4000, has_memory_tools=True)
    m = _conv(6, 3000)
    r1 = _run(ed.apply(m, turn_has_relevant=True))
    assert r1.pedir_ronda_memoria and "guárdalo ahora en memoria" in r1.messages[-1]["content"]
    r2 = _run(ed.apply(m, turn_has_relevant=True))
    assert not r2.pedir_ronda_memoria and r2.cambios


def test_dry_run_no_modifica():
    m = _conv(6, 3000)
    copia = [dict(x) for x in m]
    d = ContextEditor(4000).dry_run(m)
    assert m == copia and d["tokens_despues"] < d["tokens_antes"]


@pytest.mark.parametrize("n", [1, 3, 8])
def test_propiedad_p54_nunca_toca_sistema_ni_actual(n):
    m = _conv(n, 2500)
    r = _run(ContextEditor(2500).apply(m))
    assert r.messages[0] == m[0] and r.messages[-1] == m[-1] and tokens(r.messages) <= 2500


# ── P5 ───────────────────────────────────────────────────────────────────────────────────────────
def test_p5_orden_cache_friendly_pone_lo_variable_al_final():
    from app.core.prompt_builder import PromptParts
    kw = dict(notice="AVISO", skill="SKILL", memory="MEMORIA", documents="DOCS", web="WEB", history="HISTORIAL", message="MSG")
    c = PromptParts(**kw, meta={"prompt_order": "classic"}).render()
    f = PromptParts(**kw, meta={"prompt_order": "cache_friendly"}).render()
    assert f.index("HISTORIAL") < f.index("MEMORIA") < f.index("MSG")
    assert c.index("MEMORIA") < c.index("HISTORIAL")
    assert f.index("SKILL") < f.index("HISTORIAL")


def test_p5_benchmark_tiene_20_guiones_de_8_turnos():
    import importlib.util
    from pathlib import Path
    ruta = Path(__file__).resolve().parents[1] / "benchmarks" / "prompt_order.py"
    spec = importlib.util.spec_from_file_location("prompt_order", ruta)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    g = m.guiones()
    assert len(g) == 20 and all(len(x) == 8 for x in g)
    assert m.p95([1, 2, 3, 4, 100]) == 100
