"""Cambios del documento «DEBUG rendimiento y calidad por modelo» (06/11/2026): D4, Q1, Q3, Q5. (R1, E5, F2, F3 los cubre
tests/test_harness06_lote1_2.py, del chat de implementación.)"""
import asyncio
import importlib
import sys

import pytest


# ── D4: la «VRAM» de un Mac es el mismo presupuesto de GPU que usa el resto de la app ────────────────────────────────────
def test_vram_mac_igual_al_presupuesto_gpu(monkeypatch):
    monkeypatch.delenv("ANDROMEDA_HOST_VRAM_GB", raising=False)
    from app.hardware.detector import _apple_gpu_gb
    from app.hardware.unified_memory import gpu_budget_gb
    assert _apple_gpu_gb(48.0) == pytest.approx(gpu_budget_gb(48.0))
    assert _apple_gpu_gb(48.0) < 44.0                       # antes: total − 4 = 44,0


# ── Q1 / Q3: contexto máximo y «pensar» desde lo que declara el modelo ──────────────────────────────────────────────────
def test_parse_show_lee_contexto_maximo():
    from app.agent.capabilities import parse_show
    c = parse_show({"capabilities": ["completion", "tools", "thinking"], "model_info": {"qwen3.context_length": 40960}})
    assert c.max_ctx == 40960 and c.thinking and c.tools
    assert parse_show({"capabilities": ["completion"]}).max_ctx is None


def test_choose_num_ctx_respeta_el_maximo_del_modelo():
    from app.context.numctx import choose_num_ctx
    assert choose_num_ctx("m", 64.0, 8192).num_ctx == 8192


def test_pensar_por_capacidad_declarada():
    from app.agent.capabilities import clear_cache, model_capabilities
    from app.core import reasoning

    async def show_si(url, name):
        return {"capabilities": ["completion", "thinking"]}

    async def show_no(url, name):
        return {"capabilities": ["completion"]}
    clear_cache()
    assert not reasoning.supports_thinking("modelo-nuevo-razonador:7b")          # fuera de la tabla de nombres
    asyncio.run(model_capabilities("http://x", "modelo-nuevo-razonador:7b", show_si))
    assert reasoning.supports_thinking("modelo-nuevo-razonador:7b")
    asyncio.run(model_capabilities("http://x", "qwen3:8b-sin-thinking", show_no))
    assert not reasoning.supports_thinking("qwen3:8b-sin-thinking")               # la tabla diría que sí
    reasoning._DECLARADO.clear()
    clear_cache()


# ── Q5: un JSON roto del modo estructurado ya no es la respuesta final: se pide repetir una vez ─────────────────────────────
def test_json_roto_se_repite_una_vez(tmp_path):
    from app.agent.loop import AgentLoop, json_roto
    from app.agent.tools import ToolContext, default_registry
    from app.core.workspace import Workspace
    roto = '{"message": "hola", "tool_calls": [{"name": "write_file", "arguments": {"path": "a.html", "content": "<p class="x">'
    assert json_roto(roto) and not json_roto('{"message": "ok", "tool_calls": []}') and not json_roto("Hola")
    root = tmp_path / "ws"
    root.mkdir()
    ws = Workspace(root=root.resolve())
    ws.checkpoint = ws.versions.begin("c", "t", "agente")
    vistos, it = [], iter([roto, '{"message": "", "tool_calls": [{"name": "write_file", "arguments": {"path": "a.txt", "content": "ok"}}]}',
                          '{"message": "Hecho.", "tool_calls": []}'])

    async def chat(messages, opts):
        vistos.append(list(messages))
        from app.agent.loop import ModelReply
        return ModelReply(next(it))
    r = asyncio.run(AgentLoop(default_registry(), chat, ToolContext(ws), tool_mode="structured").run([{"role": "user", "content": "x"}]))
    assert r.text == "Hecho." and ws.read("a.txt") == "ok" and len(vistos) == 3
    assert "no era un JSON válido" in vistos[1][-1]["content"]
