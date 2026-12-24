"""1.4 wip-15 · bloqueantes: embeddings nunca en el chat, modelo no instalado, memoria/swap, cancelar prueba de fiabilidad."""
import pytest


def _reg():
    from app.specialists.registry import SpecialistRegistry
    return SpecialistRegistry("config/specialists.yaml")


def test_is_non_chat_model_detecta_embeddings_y_rerankers():
    R = _reg().__class__
    for m in ("nomic-embed-text:latest", "bge-m3", "all-minilm", "mxbai-embed-large", "bge-reranker-v2"):
        assert R.is_non_chat_model(m), m
    for m in ("qwen3:8b", "llama3.2:3b", "gemma3:4b", ""):
        assert not R.is_non_chat_model(m), m


def test_pick_available_nunca_devuelve_un_modelo_de_embeddings():
    r = _reg()
    r._available_models = {"nomic-embed-text:latest", "qwen3:4b"}
    assert r._pick_available("modelo-que-no-existe:7b") == "qwen3:4b"
    assert r._pick_available("nomic-embed-text:latest") == "qwen3:4b"      # aunque sea el «preferido», no se usa para chatear
    r._available_models = {"nomic-embed-text:latest"}                       # solo embeddings: se devuelve algo, sin romper
    assert r._pick_available("x:1b")


def test_explain_error_habla_de_embeddings_con_claridad():
    from app.inference.backend import explain_error
    msg = explain_error(400, "does not support chat", "nomic-embed-text:latest")
    assert "embeddings" in msg and "modelo de chat" in msg
    assert "embeddings" in explain_error(400, "", "bge-m3")                  # también por el nombre
    assert "no sirve para embeddings" not in msg                            # el mensaje antiguo, que confundía, ya no existe


def test_memory_budget_baja_con_swap_alto():
    from app.core.linear_orchestrator import memory_budget_gb
    base = memory_budget_gb(0, 16, 10)
    assert base == round(16 * 0.6 * 0.85, 1)
    assert memory_budget_gb(0, 16, 90) < base                               # swap > 50 % → presupuesto ×0.6
    assert memory_budget_gb(24, 16, 0) == round(24 * 0.85, 1)               # con GPU/memoria unificada manda ésta


def test_fit_level_baja_de_nivel_si_el_modelo_no_cabe():
    from app.core.linear_orchestrator import fit_level_to_memory
    by = {"low": "a:3b", "mid": "b:7b", "high": "c:22b", "ultra": "d:70b"}
    need = {"a:3b": 2, "b:7b": 5, "c:22b": 14, "d:70b": 42}.get
    assert fit_level_to_memory("ultra", by, 100, need) == "ultra"
    assert fit_level_to_memory("ultra", by, 4.9, need) == "low"
    assert fit_level_to_memory("high", by, 6, need) == "mid"
    assert fit_level_to_memory("ultra", by, 0.5, need) == "low"             # nada cabe: el más bajo, mejor lento que no responder
    assert fit_level_to_memory("ultra", {"mid": "b:7b"}, 1, need) == "mid"
    assert fit_level_to_memory("mid", by, 0, need) == "mid"                 # sin presupuesto conocido no se toca
    assert fit_level_to_memory("mid", by, 3, lambda m: 1 / 0) == "mid"      # si no se puede estimar, no se toca


def test_levels_marca_instalado_y_la_ruta_de_chat_comprueba_modelo():
    import re
    from pathlib import Path
    models = Path("backend/app/routes/models.py").read_text(encoding="utf-8")
    assert '"installed"' in models and "is_non_chat_model" in models
    chat = Path("backend/app/routes/chat.py").read_text(encoding="utf-8")
    assert "_pick_available(base.model_name)" in chat
    assert "fit_level_to_memory" in chat and "memory_budget_gb" in chat


def test_reliability_delete_cancela_la_tarea_en_curso(shared_client):
    import asyncio
    from app.routes import agent as ag

    class T:
        cancelled = False
        def cancel(self): self.cancelled = True

    t = T()
    ag._ASSESSING["mi-modelo"] = t
    r = shared_client.delete("/api/agent/reliability", params={"model": "mi-modelo"})
    assert r.status_code == 200 and r.json()["status"] == "cancelled" and t.cancelled
    assert "mi-modelo" not in ag._ASSESSING
    assert shared_client.delete("/api/agent/reliability", params={"model": "mi-modelo"}).json()["status"] == "idle"
    assert 0 < ag._ASSESS_TIMEOUT_S <= 300                                  # nunca «sin terminar de cargar» para siempre
