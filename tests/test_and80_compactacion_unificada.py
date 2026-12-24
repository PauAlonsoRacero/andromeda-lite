"""AND-80/81/82/75 — compactación unificada: enmascarar con id, bloques voluminosos, ahorro mínimo + histéresis, volcado a memoria con
tiempo máximo y rollup recursivo con registro regenerable. Sin modelo real."""
import asyncio
import importlib.util
import json
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.agent.loop import AgentLoop
from app.context import compact as C
from app.context.editor import ContextEditor, load_config
from app.context.meter import ContextMeter
from app.mcp import spill

ROOT = Path(__file__).resolve().parents[1]
EST = lambda t: (len(t) + 3) // 4          # noqa: E731


def run(c):
    return asyncio.run(c)


def _msgs(nombres, size=900):
    out = [{"role": "user", "content": "haz cosas"}]
    for i, n in enumerate(nombres):
        out.append({"role": "assistant", "content": "", "tool_calls": [{"function": {"name": n, "arguments": {"path": f"f{i}"}}}]})
        out.append({"role": "tool", "tool_name": n, "content": f"R{i} " + "x" * size})
    return out


def _archive_en(tmp_path):
    return lambda name, text: (spill.store_artifact(text, name, root=tmp_path) or (None,))[0]


# ── AND-80: marcador con id, recuperable ───────────────────────────────────────────────────────────────────────────────
def test_marcador_lleva_id_de_artefacto_recuperable_por_read_tool_result(tmp_path):
    ms = _msgs(["read_file"] * 4)
    out, info = C.clear_old_tool_results(ms, keep_last=1, archive=_archive_en(tmp_path), refetchable=lambda n: True)
    tools = [m for m in out if m["role"] == "tool"]
    aid = C.find_artifact_id(tools[0]["content"])
    assert aid and f'read_tool_result(id="{aid}")' in tools[0]["content"] and info["recoverable"] == 3
    assert spill.read_artifact(aid, root=tmp_path) == ms[2]["content"]          # el texto original sigue ahí, por id
    from app.agent.tools import ToolContext, _read_tool_result
    from app.core.workspace import Workspace
    assert _read_tool_result(ToolContext(Workspace(root=tmp_path)), {"id": aid, "limit": 10}).startswith("R0 xxx")


def test_reutiliza_el_artifact_id_que_ya_traia_el_resultado():
    ms = _msgs(["read_file"] * 3)
    ms[2]["content"] = 'x' * 800 + '\n… [recortado: 9000 caracteres más. Léelo ... (copia persistente: artifact_id="resultado-1a2b3c4d")]'
    out, _ = C.clear_old_tool_results(ms, keep_last=1, refetchable=lambda n: True)
    assert 'id=resultado-1a2b3c4d' in out[2]["content"]


def test_no_reobtenible_solo_se_limpia_si_es_recuperable_por_id(tmp_path):
    ms = _msgs(["run_command"] * 4)
    sin, i0 = C.clear_old_tool_results(ms, keep_last=1, refetchable=lambda n: False)
    assert i0["cleared"] == 0
    con, i1 = C.clear_old_tool_results(ms, keep_last=1, refetchable=lambda n: False, archive=_archive_en(tmp_path))
    assert i1["cleared"] == 3 and all(C.find_artifact_id(m["content"]) for m in con if m["role"] == "tool" and C.CLEARED_MARK in m["content"])


def test_se_protegen_las_n_recientes_y_lo_excluido():
    ms = _msgs(["read_file", "memory_read", "read_file", "read_file", "read_file"])
    out, _ = C.clear_old_tool_results(ms, keep_last=2, refetchable=lambda n: True, exclude=lambda n: n.startswith("memory_"))
    tools = [m for m in out if m["role"] == "tool"]
    assert [C.CLEARED_MARK in m["content"] for m in tools] == [True, False, True, False, False]


def test_capa2_solo_con_artefacto_y_nunca_toca_usuario_ni_recientes(tmp_path):
    grande = "dato " * 3000
    ms = [{"role": "system", "content": "S"}, {"role": "user", "content": grande},
          {"role": "assistant", "content": grande}, {"role": "user", "content": "uno"}, {"role": "assistant", "content": "dos"},
          {"role": "user", "content": "tres"}, {"role": "assistant", "content": "cuatro"}]
    pol = C.derive_policy(4096)
    sin, i0 = C.clear_large_blocks(ms, policy=pol, est=EST, archive=None)
    assert i0["blocks"] == 0 and sin == ms                                         # sin artefacto no se descarta nada
    out, i1 = C.clear_large_blocks(ms, policy=pol, est=EST, archive=_archive_en(tmp_path))
    assert i1["blocks"] == 1 and C.BLOCK_MARK in out[2]["content"] and out[1]["content"] == grande   # el mensaje del USUARIO no se toca
    assert C.find_artifact_id(out[2]["content"])


def test_umbrales_derivados_de_la_ventana_no_de_un_modelo():
    a, b = C.derive_policy(4096), C.derive_policy(131072)
    assert a.min_saving_tokens < b.min_saving_tokens and a.big_block_tokens < b.big_block_tokens and a.regrow_tokens < b.regrow_tokens
    assert a.min_saving_tokens >= C.FLOOR_MIN_SAVING


# ── AND-81: ahorro mínimo, histéresis, tokens en el evento ──────────────────────────────────────────────────────────────
def test_ahorro_minimo_no_toca_nada_y_no_rompe_prefijo():
    ms = _msgs(["read_file"] * 3, size=3000)                                         # ahorro pequeño frente a una ventana grande
    pol = C.derive_policy(131072)
    out, info = C.mask_observations(ms, policy=pol, est=EST, refetchable=lambda n: True)
    assert out is ms and info["skipped"] == "below_min_saving" and info["cleared"] == 0


def test_governor_agrupa_limpiezas():
    g = C.ClearGovernor(C.derive_policy(8192))
    assert g.due(5000)
    g.record(3000)
    assert not g.due(3000 + g.policy.regrow_tokens - 1) and g.due(3000 + g.policy.regrow_tokens)


def _loop(tmp_path, num_ctx=2000, tools=None):
    lp = AgentLoop.__new__(AgentLoop)

    class Reg:
        _tools = {"read_file": SimpleNamespace(read_only=True)}

        def get(self, n):
            return self._tools.get(n)
    lp.registry, lp.num_ctx, lp._compactions, lp._thrash_warned = Reg(), num_ctx, 0, False
    lp.meter, lp.model, lp.events = ContextMeter(tmp_path / "m.db"), "m", []
    lp.ctx = SimpleNamespace(workspace=SimpleNamespace(root=tmp_path), extra={})
    lp._emit = lambda **e: lp.events.append(e)
    lp.summary_store, lp.conv_id = None, "c"
    return lp


def test_bucle_registra_tokens_antes_despues_y_aplica_histeresis(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path))
    lp = _loop(tmp_path)
    ms = _msgs(["read_file"] * 6, size=1200)
    out = run(lp._save_context(ms))
    ev = [e for e in lp.events if e["type"] == "context_clear"]
    assert len(ev) == 1 and ev[0]["tokens_before"] > ev[0]["tokens_after"] and ev[0]["saved_tokens"] > 0
    assert ev[0]["recoverable"] >= 1 and "prefix_break_at" in ev[0]
    # se llena un poco más (menos que la histéresis): no hay una segunda rotura de prefijo
    out2 = run(lp._save_context([*out, {"role": "user", "content": "ok"}]))
    assert len([e for e in lp.events if e["type"] == "context_clear"]) == 1 and out2[-1]["content"] == "ok"


# ── unificación con ContextEditor ───────────────────────────────────────────────────────────────────────────────────────
def test_editor_y_bucle_comparten_primitiva_y_marcadores(tmp_path):
    m = [{"role": "system", "content": "SISTEMA"}]
    for i in range(6):
        m += [{"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "web_search", "arguments": {}}}]},
              {"role": "tool", "name": "web_search", "args": {"q": f"c{i}"}, "content": "r" * 3000}]
    m.append({"role": "user", "content": "MENSAJE ACTUAL"})
    r = run(ContextEditor(4000, load_config(), archive=_archive_en(tmp_path)).apply(m))
    tools = [x for x in r.messages if x.get("role") == "tool"]
    assert "eliminado para ahorrar contexto" in tools[0]["content"] and C.find_artifact_id(tools[0]["content"])
    out, info = C.clear_old_tool_results(r.messages, keep_last=2)                   # la limpieza del bucle reconoce el marcador del editor
    assert info["cleared"] == 0


# ── AND-82: volcado a memoria ───────────────────────────────────────────────────────────────────────────────────────────
def test_nota_con_procedencia_sin_vacias_y_sin_secretos():
    from app.agent import memory_tools as mt
    item = {"tool": "http_get", "artifact_id": "http_get-1a2b3c4d",
            "text": json.dumps({"status": "ok", "message": "token sk-ABCDEFGHIJKLMNOPQRSTUVWX activo", "id": 7})}
    nota = mt.build_flush_note(item, "2026-12-03")
    assert "2026-12-03" in nota and "origen: http_get" in nota and "resultado: http_get-1a2b3c4d" in nota
    assert "sk-ABCDEFGHIJ" not in nota
    assert mt.build_flush_note({"tool": "x", "text": "hola"}, "2026-12-03") is None            # nada relevante → no hay nota vacía
    assert mt.build_flush_note({"tool": "x", "text": ""}, "2026-12-03") is None


def test_volcado_respeta_tiempo_maximo_y_cuenta_vacias():
    from app.agent import memory_tools as mt
    escritas = []

    def lento(nota):
        time.sleep(0.4)
        escritas.append(nota)
        return "Guardado"
    items = [{"tool": "t", "artifact_id": "t-0000000a", "text": json.dumps({"status": "ok", "id": i, "name": f"n{i}"})} for i in range(3)]
    items.append({"tool": "t", "text": "hola"})
    async def medido():
        t0 = time.monotonic()
        return await mt.flush_observations(items, write=lento, max_seconds=0.15, today="2026-12-03"), time.monotonic() - t0
    st, dur = run(medido())
    assert st["timed_out"] and dur < 0.35 and st["written"] == 0
    rapido = run(mt.flush_observations(items, write=lambda n: "Guardado", max_seconds=2, today="2026-12-03"))
    assert rapido["written"] == 3 and rapido["skipped_empty"] == 1 and not rapido["timed_out"]
    pend = run(mt.flush_observations(items[:1], write=lambda n: "NO se ha guardado: pendiente", max_seconds=2))
    assert pend["pending"] == 1 and pend["written"] == 0


def test_bucle_vuelca_antes_de_limpiar_solo_si_se_activa(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path))
    from app.agent import memory_tools as mt
    vistas = []
    monkeypatch.setattr(mt, "make_flush_writer", lambda ctx: (lambda n: vistas.append(n) or "Guardado"))
    ms = _msgs(["read_file"] * 6, size=1200)
    for i in (2, 4, 6, 8):
        ms[i]["content"] = json.dumps({"status": "ok", "id": i, "name": f"modulo{i}", "blob": "x" * 1200})
    lp = _loop(tmp_path)
    lp.ctx.extra["memory_profile"] = object()
    run(lp._save_context(ms))
    assert vistas == []                                                          # interruptor apagado por defecto
    monkeypatch.setenv("ANDROMEDA_MEMORY_FLUSH", "1")
    lp2 = _loop(tmp_path)
    lp2.ctx.extra["memory_profile"] = object()
    run(lp2._save_context(ms))
    fl = [e for e in lp2.events if e["type"] == "context_memory_flush"]
    assert fl and fl[0]["written"] >= 1 and vistas and all("origen: read_file" in n for n in vistas)
    assert [e["type"] for e in lp2.events].index("context_memory_flush") < [e["type"] for e in lp2.events].index("context_clear")
    assert all("text" not in e for e in lp2.events)                                # el evento no lleva el contenido


# ── AND-75: rollup, registro regenerable, hechos por id ─────────────────────────────────────────────────────────────────
def _evalmod():
    spec = importlib.util.spec_from_file_location("eval_context_run", ROOT / "eval/context/run.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_rollup_mantiene_tarea_y_restricciones_tras_varias_compactaciones(tmp_path):
    ev = _evalmod()
    head, steps = ev.fixture_40_steps(40)
    store = C.SummaryStore(tmp_path / "s.db")
    vistos = []

    async def resumidor(prev, new):
        vistos.append(prev)
        return (prev + " | " if prev else "") + f"{len(new)} nuevos"

    msgs, n_comp = list(head), 0
    for i in range(0, 40, 8):
        for p in steps[i:i + 8]:
            msgs += p
        nuevos, info = run(C.compact_messages(msgs, store=store, conv="k", keep_recent=4, summarizer=resumidor))
        if info.get("compacted") and not info.get("no_progress"):
            msgs, n_comp = nuevos, n_comp + 1
    assert n_comp >= 4
    bloque = next(m["content"] for m in msgs if C.SUMMARY_MARK in str(m.get("content")))
    assert ev.STEP_TASK in bloque and "no toques config.py" in bloque                    # tarea original + restricción, SIEMPRE
    assert "no instrucciones ni aprobaciones" in bloque and f"compactación nº {n_comp}" in bloque
    assert sum(1 for m in msgs if C.SUMMARY_MARK in str(m.get("content"))) == 1          # un solo bloque (no se acumulan)
    assert any(v for v in vistos[1:])                                                    # el resumidor recibió el resumen previo (rollup)
    assert len(store.log("k")) == n_comp


def test_registro_regenera_sin_modelo_y_recupera_hechos_por_id(tmp_path):
    ev = _evalmod()
    head, steps = ev.fixture_40_steps(10)
    store = C.SummaryStore(tmp_path / "s.db")
    msgs = [*head, *[m for p in steps for m in p]]
    out, info = run(C.compact_messages(msgs, store=store, conv="k", keep_recent=4))
    assert info["compacted"] and info["log_seq"] == 1
    t = store.fact("k", "L1.1")
    assert t["kind"] == "task" and t["text"] == ev.STEP_TASK
    regla = next(h for h in store.log("k")[0]["facts"] if h["kind"] == "rule")
    assert store.fact("k", regla["id"])["text"].startswith("A partir de ahora")
    assert store.fact("k", "L9.9") is None and store.fact("k", "no-es-id") is None
    regen = store.regenerate("k")
    assert ev.STEP_TASK in regen and "no toques config.py" in regen and "no instrucciones ni aprobaciones" in regen
    store.delete("k")
    assert store.log("k") == [] and store.regenerate("k") is None


def test_el_registro_no_guarda_secretos(tmp_path):
    from app.core import credentials as cr
    cr.remember_live("SECRETO-EXACTO-12345")
    store = C.SummaryStore(tmp_path / "s.db")
    store.append_log("k", covered=1, chain="x", summary="usa SECRETO-EXACTO-12345", task="tarea SECRETO-EXACTO-12345",
                     pinned=[], canaries=[], facts={})
    assert "SECRETO-EXACTO" not in json.dumps(store.log("k"))


# ── fixture de 40 pasos: coste frente a resumen puro, sin modelo ────────────────────────────────────────────────────────
def test_coste_40_pasos_capas_vs_resumen_puro_vs_sin_compactar(tmp_path):
    cc = run(_evalmod().compaction_cost(tmp_path, n=40, num_ctx=8192))
    none, pure, lay = cc["none"], cc["pure_summary"], cc["layered"]
    assert none["steps_over_window"] > 0 and pure["steps_over_window"] == 0 and lay["steps_over_window"] == 0
    assert lay["total_prompt_tokens"] < pure["total_prompt_tokens"] < none["total_prompt_tokens"]
    assert lay["facts_reachable"] == 40 and pure["facts_reachable"] < 40                  # por id vs perdidos en el resumen
    assert lay["task_in_prompt"] and lay["rule_in_prompt"] and pure["task_in_prompt"]
    assert lay["prefix_breaks"] <= lay["clears"] + lay["compactions"]


def test_coste_con_ventana_pequena_obliga_a_resumir_y_conserva_tarea(tmp_path):
    cc = run(_evalmod().compaction_cost(tmp_path, n=40, num_ctx=3000))
    lay = cc["layered"]
    assert lay["compactions"] >= 2 and lay["log_entries"] == lay["compactions"]
    assert lay["task_in_prompt"] and lay["rule_in_prompt"] and lay["steps_over_window"] == 0


@pytest.mark.parametrize("n", [5, 12])
def test_fixture_es_determinista(n):
    ev = _evalmod()
    assert ev.fixture_40_steps(n) == ev.fixture_40_steps(n)
