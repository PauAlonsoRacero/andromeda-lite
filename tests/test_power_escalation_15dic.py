"""15-dic: el orquestador SUGIERE subir la potencia del MISMO modelo (más contexto y/o razonamiento) cuando la tarea lo pide.

Señales: contexto (compactó, rozó la ventana o se truncó), atasco (bucle, errores, se acabaron las rondas), afirmaciones sin
verificar y complejidad del encargo por encima del nivel actual. Solo se sugiere si el nivel siguiente aporta algo de verdad.
"""
from __future__ import annotations

import pytest

from app.core import escalation as esc

GB = 48.0
QWEN = "qwen3.5:9b"          # razona (booleano): low/mid → False, high/ultra → True
LLAMA = "llama3.2:3b"        # no razona


@pytest.fixture(autouse=True)
def _limpio(monkeypatch):
    for v in ("ANDROMEDA_SUGGEST_POWER", "ANDROMEDA_NUM_CTX", "ANDROMEDA_CTX_POR_POTENCIA"):
        monkeypatch.delenv(v, raising=False)


def test_activa_por_defecto_y_se_apaga(monkeypatch):
    assert esc.power_enabled()
    monkeypatch.setenv("ANDROMEDA_SUGGEST_POWER", "0")
    assert not esc.power_enabled()
    assert esc.suggest_power(model=QWEN, level="mid", memory_gb=GB, fit_ctx=262144, compactions=1) is None


def test_siguiente_nivel_y_tope_de_hardware():
    assert esc.next_level("low") == "mid"
    assert esc.next_level("ultra") is None
    assert esc.next_level(None) == "high"                  # sin nivel = «mid» nominal
    assert esc.next_level("mid", hardware_max_level="mid") is None
    assert esc.next_level("mid", hardware_max_level="high") == "high"


def test_motivos_por_prioridad():
    r = esc.power_reason
    assert r(level="mid", compactions=1) == "context"
    assert r(level="mid", compaction_limit=True) == "context"
    assert r(level="mid", truncated=True) == "context"
    assert r(level="mid", prompt_tokens=30000, num_ctx=32768) == "context"
    assert r(level="mid", prompt_tokens=1000, num_ctx=32768) is None
    assert r(level="mid", stop_reason="loop") == "stuck"
    assert r(level="mid", stop_reason="rounds") == "complex"
    assert r(level="mid", claims_unverified=2) == "unverified"
    assert r(level="mid", compactions=1, stop_reason="loop") == "context"
    assert r(level="mid", stop_reason="done") is None


def test_complejidad_por_encima_del_nivel():
    dificil = ("Diseña la arquitectura completa de un sistema distribuido, refactoriza el módulo de pagos, "
               "escribe los tests, analiza el rendimiento y demuestra la complejidad del algoritmo paso a paso. "
               "```python\ndef f():\n    pass\n```") * 2
    assert esc.power_reason(level="low", prompt=dificil) == "complex"
    assert esc.power_reason(level="ultra", prompt=dificil) is None
    assert esc.power_reason(level="mid", prompt="hola") is None


def test_contexto_sube_cuando_cabe():
    usado = esc.power_gain(QWEN, "mid", "high", memory_gb=GB, model_max_ctx=262144, fit_ctx=262144)["num_ctx_from"]
    s = esc.suggest_power(model=QWEN, level="mid", memory_gb=GB, model_max_ctx=262144, fit_ctx=262144,
                          prompt_tokens=int(usado * 0.95), num_ctx=usado)
    assert s and s["reason"] == "context" and s["model"] == QWEN
    assert (s["from_level"], s["to_level"]) == ("mid", "high")
    assert s["num_ctx_to"] > s["num_ctx_from"] == usado
    assert s["think_from"] is False and s["think_to"] is True


def test_contexto_sin_margen_no_sugiere():
    """Si la memoria no deja subir el contexto, sugerir potencia por contexto no ayuda (aunque cambie el razonamiento)."""
    s = esc.suggest_power(model=QWEN, level="mid", memory_gb=GB, model_max_ctx=262144, fit_ctx=32768,
                          compactions=2, num_ctx=32768)
    assert s is None


def test_sin_medida_de_memoria_no_sube_contexto_pero_si_razonamiento():
    s = esc.suggest_power(model=QWEN, level="mid", memory_gb=GB, model_max_ctx=262144, fit_ctx=None, stop_reason="loop")
    assert s and s["reason"] == "stuck"
    assert s["num_ctx_to"] == s["num_ctx_from"] and s["think_to"] is True


def test_sin_ganancia_no_sugiere():
    """Modelo que no razona y sin hueco de memoria: el nivel siguiente no aporta nada → no se molesta a la persona."""
    assert esc.suggest_power(model=LLAMA, level="mid", memory_gb=GB, model_max_ctx=131072, fit_ctx=None,
                             stop_reason="loop") is None


def test_en_el_tope_no_sugiere():
    assert esc.suggest_power(model=QWEN, level="ultra", memory_gb=GB, fit_ctx=262144, compactions=3) is None
    assert esc.suggest_power(model=QWEN, level="high", memory_gb=GB, fit_ctx=262144, compactions=3,
                             hardware_max_level="high") is None


def test_sin_senales_no_sugiere():
    assert esc.suggest_power(model=QWEN, level="mid", memory_gb=GB, fit_ctx=262144) is None


def test_contexto_forzado_a_mano_no_sugiere_contexto(monkeypatch):
    monkeypatch.setenv("ANDROMEDA_NUM_CTX", "16384")
    assert esc.suggest_power(model=LLAMA, level="mid", memory_gb=GB, fit_ctx=262144, compactions=1) is None


def test_nivel_desconocido_cuenta_como_mid():
    s = esc.suggest_power(model=QWEN, level=None, memory_gb=GB, model_max_ctx=262144, fit_ctx=262144, compactions=1,
                          num_ctx=32768)
    assert s and s["from_level"] == "mid" and s["to_level"] == "high"


def test_modelo_vacio():
    assert esc.suggest_power(model="", level="mid", memory_gb=GB, fit_ctx=262144, compactions=1) is None


def test_ollama_backend_acepta_nivel_de_razonamiento():
    from app.inference.backend import OllamaBackend
    b = OllamaBackend("http://127.0.0.1:11434", QWEN, think_level="high")
    assert b.build_chat_body([{"role": "user", "content": "x"}], {}).get("think") is True
    b2 = OllamaBackend("http://127.0.0.1:11434", QWEN)
    assert b2.build_chat_body([{"role": "user", "content": "x"}], {}).get("think") is False
    assert b.build_chat_body([{"role": "user", "content": "x"}], {"think_level": "low"}).get("think") is False


def test_esquema_chat_acepta_power_level():
    from pydantic import ValidationError

    from app.models.schemas import ChatRequest
    assert ChatRequest(prompt="hola", power_level="high").power_level == "high"
    assert ChatRequest(prompt="hola").power_level is None
    with pytest.raises(ValidationError):
        ChatRequest(prompt="hola", power_level="turbo")


def test_chat_final_lleva_sugerencia_solo_con_una_ia():
    from app.core.streaming import _power_suggestion
    ci = {"model": QWEN, "level": "mid", "memory_gb": GB, "model_max_ctx": 262144, "fit_ctx": 262144, "num_ctx": 32768}
    out = _power_suggestion({"g": "texto"}, {"g": ci}, {"g": {"prompt_eval_count": 30000}}, "hola", {"hardware_tier": 4})
    assert out["power_suggestion"]["to_level"] == "high" and out["power_suggestion"]["reason"] == "context"
    assert _power_suggestion({"g": "t"}, {"g": ci}, {"g": {"prompt_eval_count": 100}}, "hola", {"hardware_tier": 4}) == {}
    assert _power_suggestion({"a": "t", "b": "t"}, {"a": ci}, {}, "hola", {}) == {}
    assert _power_suggestion({"g": "t"}, {}, {}, "hola", {}) == {}
    assert _power_suggestion({"g": "t"}, {"g": ci}, {"g": {"prompt_eval_count": 30000}}, "hola", {"hardware_tier": 2}) == {}


def test_senales_del_agente_sin_contenido():
    from types import SimpleNamespace

    from app.routes.agent import _power_signals
    loop = SimpleNamespace(events=[{"type": "compacted"}, {"type": "claim_unverified"}, {"type": "compaction_limit"}],
                           ctx=SimpleNamespace(extra={"context_usage": {"prompt_eval_count": 9, "truncated": True}}))
    req = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(hardware=SimpleNamespace(max_tier=3, total_vram_gb=48.0))))
    s = _power_signals(req, loop, SimpleNamespace(stop_reason="loop"), QWEN, None, 32768, 262144, 65536, "x")
    assert (s["compactions"], s["compaction_limit"], s["truncated"], s["claims_unverified"]) == (1, True, True, 1)
    assert s["hardware_max_level"] == "high" and s["stop_reason"] == "loop" and s["prompt_tokens"] == 9
    assert esc.suggest_power(**s)["to_level"] == "high"
