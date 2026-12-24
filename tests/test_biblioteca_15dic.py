"""Revisión de la biblioteca del 15-dic-2026: 5-6 LLM por tier, modelos nuevos adaptados al harness (herramientas, razonamiento,
visión, gamas) y retirados que siguen funcionando como legado."""
import pytest

from app.agent import family_profile as fp
from app.core import model_catalog as mc
from app.core import model_gamas as G
from app.core import reasoning
from app.core import vision

NUEVOS = ("gemma4:e2b", "ornith-1.5:9b", "bonsai-2:27b", "nemotron-3.5-lightning:30b", "inkling-2-mini:26b-a5b", "qwen4:35b-a3b")
RETIRADOS = ("ministral-3:3b", "ministral-3:14b", "devstral-small-2:24b", "laguna-xs.2")
POR = {m["name"]: m for m in mc.CATALOG}


@pytest.mark.parametrize("name", NUEVOS)
def test_nuevos_en_la_biblioteca_con_ficha_completa(name):
    m = POR[name]
    assert m["license"] and m["source"] and m["added"] == "2026-12-15" and m["medicion"] == "sin medir" and m["eval_candidato"]
    assert m.get("size_gb") and m.get("best_for")
    assert mc.supports_tools(name) and fp.perfil(name)["formato"] == "native"
    assert G.estado(name) == "sin medir"


@pytest.mark.parametrize("name", RETIRADOS)
def test_retirados_fuera_de_la_biblioteca_pero_como_legado(name):
    assert name not in POR
    assert G.es_legado(name)                                   # instalado sigue funcionando, pero no se recomienda


@pytest.mark.parametrize("name,tier", [("gemma4:e2b", 1), ("ornith-1.5:9b", 2), ("bonsai-2:27b", 2), ("nemotron-3.5-lightning:30b", 3),
                                       ("inkling-2-mini:26b-a5b", 3), ("qwen4:35b-a3b", 4)])
def test_tier_de_los_nuevos(name, tier):
    assert mc.enrich_model(POR[name])["tier"] == tier


def test_contexto_declarado_de_los_nuevos():
    assert POR["qwen4:35b-a3b"]["context"] == POR["inkling-2-mini:26b-a5b"]["context"] == 1048576
    assert POR["nemotron-3.5-lightning:30b"]["context"] == 1048576
    assert POR["gemma4:e2b"]["context"] == 131072 and POR["ornith-1.5:9b"]["context"] == 262144


def test_gemma4_12b_verificado_en_la_ficha_oficial():
    m = POR["gemma4:12b"]
    assert m["verified"] is True and "audio" not in m["description"].lower()


@pytest.mark.parametrize("nivel,esperado", [("low", False), ("mid", "low"), ("high", "high"), ("ultra", "high"), (None, None)])
def test_qwen4_razona_por_niveles_sin_xhigh(nivel, esperado):
    assert reasoning.think_option("qwen4:35b-a3b", nivel) == esperado


def test_ornith_e_inkling_razonan_con_booleano():
    for n in ("ornith-1.5:9b", "inkling-2-mini:26b-a5b"):
        assert reasoning.think_option(n, "high") is True and reasoning.think_option(n, "low") is False


def test_lo_declarado_por_ollama_manda_sobre_la_tabla():
    reasoning.register_thinking("qwen4:35b-a3b", False)
    try:
        assert reasoning.think_option("qwen4:35b-a3b", "high") is None
    finally:
        reasoning._DECLARADO.pop("qwen4:35b-a3b", None)


@pytest.mark.parametrize("name", ["qwen4:35b-a3b", "inkling-2-mini:26b-a5b", "ornith-1.5:9b", "bonsai-2:27b", "mimo-v2.6:9b"])
def test_familias_nuevas_con_imagen_se_detectan_como_vision(name):
    assert vision.is_vision_model(name)
