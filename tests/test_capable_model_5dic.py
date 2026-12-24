"""Cambio automático a un modelo compatible ya descargado cuando el elegido no sirve para herramientas (5-dic-2026)."""
import asyncio

from app.core import capable_model as cm
from app.core.model_catalog import CATALOG

CAT = {m["name"].lower(): m for m in CATALOG}


def _clasif(tabla):
    return lambda m: tabla.get(m, {})


def _elegir(actual, instalados, clase, tabla, **kw):
    return cm.elegir(actual, instalados, clase_actual=clase, datos={}, catalogo=CAT, clasificar=_clasif(tabla),
                     es_embedding=lambda n: "embed" in n or n.startswith("bge"), es_vision=lambda n: "vl" in n,
                     tools_declaradas=lambda n: n in ("gemma4:12b", "qwen3.5:9b", "phi4-mini:3.8b"), **kw)


def test_solo_chat_cambia_al_adaptado_instalado_mas_parecido():
    r = _elegir("legacy:8b", ["legacy:8b", "qwen3.5:9b", "gemma4:12b", "bge-m3"], {"class": "solo_chat"},
                {"gemma4:12b": {"class": "adaptado"}, "qwen3.5:9b": {"class": "compatible"}})
    assert r["to"] == "gemma4:12b" and r["reason"] == "solo_chat" and r["evidence"] == "adaptado" and r["key"] == "model_auto_switch"
    assert "legacy:8b" in r["text"] and "Tu selección no cambia" in r["text"]


def test_sin_tools_declaradas_y_sin_adaptar_cambia_pero_adaptado_no_se_toca():
    assert _elegir("x:7b", ["x:7b", "qwen3.5:9b"], {"class": "compatible", "declared_tools": False}, {})["to"] == "qwen3.5:9b"
    assert _elegir("x:7b", ["x:7b", "qwen3.5:9b"], {"class": "adaptado", "declared_tools": False}, {}) is None


def test_compatible_declarado_o_sin_medir_funciona_y_no_se_cambia():
    assert _elegir("qwen3.5:9b", ["qwen3.5:9b", "gemma4:12b"], {"class": "compatible", "declared_tools": True}, {}) is None
    assert _elegir("qwen3.5:9b", ["qwen3.5:9b", "gemma4:12b"], {"class": "compatible"}, {}) is None


def test_sin_candidato_instalado_no_inventa_nada():
    assert _elegir("legacy:8b", ["legacy:8b", "bge-m3", "otro:3b"], {"class": "solo_chat"}, {}) is None      # otro:3b sin evidencia
    assert _elegir("legacy:8b", ["legacy:8b"], {"class": "solo_chat"}, {}) is None


def test_nunca_cloud_ni_embedding_ni_decision_ni_otro_solo_chat():
    inst = ["legacy:8b", "gemma4:31b-cloud", "bge-m3", "d3:4b", "qwen3.5:9b"]
    tabla = {"qwen3.5:9b": {"class": "solo_chat"}, "gemma4:31b-cloud": {"class": "adaptado"}, "d3:4b": {"class": "adaptado"}}
    assert _elegir("legacy:8b", inst, {"class": "solo_chat"}, tabla) is None


def test_prefiere_evidencia_medida_y_luego_tamano_parecido():
    tabla = {"gemma4:12b": {"class": "compatible", "tools_status": "native_verified"}}
    r = _elegir("legacy:8b", ["legacy:8b", "gemma4:12b", "qwen3.5:9b"], {"class": "solo_chat"}, tabla)
    assert r["to"] == "gemma4:12b" and r["evidence"] == "compatible_medido"          # medido gana a «declarado» aunque 9b esté más cerca
    r2 = _elegir("legacy:8b", ["legacy:8b", "gemma4:12b", "qwen3.5:9b"], {"class": "solo_chat"}, {})
    assert r2["to"] == "qwen3.5:9b" and r2["evidence"] == "declarado"                   # empate de evidencia: el más cercano en tamaño


def test_si_la_tarea_lleva_imagenes_exige_vision():
    inst = ["legacy:8b", "qwen3.5:9b", "qwen3-vl:8b"]
    tabla = {"qwen3-vl:8b": {"class": "adaptado"}}
    assert _elegir("legacy:8b", inst, {"class": "solo_chat"}, tabla, necesita_vision=True)["to"] == "qwen3-vl:8b"
    assert _elegir("legacy:8b", ["legacy:8b", "phi4-mini:3.8b"], {"class": "solo_chat"}, {}, necesita_vision=True) is None   # sin visión


def test_no_cambia_a_uno_que_no_cabe_en_memoria():
    assert _elegir("legacy:8b", ["legacy:8b", "gemma4:12b"], {"class": "solo_chat"}, {}, memoria_gb=6.0) is None
    assert _elegir("legacy:8b", ["legacy:8b", "gemma4:12b"], {"class": "solo_chat"}, {}, memoria_gb=16.0)["to"] == "gemma4:12b"


def test_apagado_por_entorno(monkeypatch):
    monkeypatch.setenv("ANDROMEDA_AUTO_TOOL_MODEL", "0")
    assert _elegir("legacy:8b", ["legacy:8b", "gemma4:12b"], {"class": "solo_chat"}, {}) is None


def test_la_ruta_del_agente_cambia_de_modelo_y_avisa(monkeypatch, tmp_path):
    """Integración: _auto_tool_model usa el registro de instalados y la clase medida; la tarea arranca con el modelo compatible."""
    from types import SimpleNamespace

    from app.agent import auto_model as _am
    from app.routes import agent as ag
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(ag, "_data_dir", lambda: tmp_path)

    async def caps(base, model):
        return SimpleNamespace(tool_mode="structured", tools=False)
    monkeypatch.setattr(ag, "model_capabilities", caps)
    from app.providers import hardware_limits as hl
    monkeypatch.setattr(hl, "memory_for_models", lambda hw=None: (32.0, "ram"))          # que no dependa de la memoria del equipo
    from app.core import model_class as mc
    monkeypatch.setattr(mc, "classify", lambda m, c=None, **kw: {"class": "solo_chat", "model": m} if m == "legacy:8b"
                        else {"class": "adaptado", "model": m, "tools_status": "native_verified", "declared_tools": True})
    req = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(
        registry=SimpleNamespace(available_models=["legacy:8b", "gemma4:12b"]), hardware=None)))
    r = asyncio.run(_am.auto_tool_model(req, "http://x", "legacy:8b", [{"role": "user", "content": "crea un archivo"}], model_capabilities=caps, data_dir=ag._data_dir()))
    assert r and r["to"] == "gemma4:12b"
    assert asyncio.run(_am.auto_tool_model(req, "http://x", "gemma4:12b", [{"role": "user", "content": "hola"}], model_capabilities=caps, data_dir=ag._data_dir())) is None
