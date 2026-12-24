"""15-dic: una tarea de varios pasos en un modelo PEQUEÑO elegido por Andromeda pasa a uno mayor ya descargado."""
from __future__ import annotations

import pytest

from app.core import capable_model as cm

CAJAS = ("Tengo 3 cajas. En la primera hay el doble de bolas que en la segunda y en la tercera 5 menos que en la primera. "
         "Si en total hay 45 bolas, ¿cuántas hay en cada caja?")
CAT = {m: {"name": m, "params_b": p} for m, p in (("qwen3.5:4b", 4), ("qwen3.5:9b", 9), ("gemma4:12b", 12), ("qwen3.8:27b", 27),
                                                  ("gemma4:31b", 31))}


def _elige(actual, inst, prompt=CAJAS, **kw):
    return cm.mayor_para_varios_pasos(actual, inst, prompt=prompt, datos={}, catalogo=CAT,
                                      clasificar=lambda m: {"class": "adaptado"}, es_embedding=lambda m: False,
                                      es_vision=lambda m: False, tools_declaradas=lambda m: True, **kw)


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv("ANDROMEDA_MULTISTEP_BIGGER", raising=False)


def test_pequeno_con_varios_pasos_sube_al_menor_que_llega_al_objetivo():
    c = _elige("qwen3.5:4b", list(CAT))
    assert c and c["to"] == "qwen3.8:27b" and c["reason"] == "varios_pasos" and "varios pasos" in c["text"]


def test_si_ninguno_llega_al_objetivo_el_mayor_disponible():
    assert _elige("qwen3.5:4b", ["qwen3.5:4b", "qwen3.5:9b", "gemma4:12b"])["to"] == "gemma4:12b"


def test_no_cambia_sin_motivo():
    assert _elige("qwen3.5:4b", list(CAT), prompt="hola, ¿qué tal?") is None          # no es de varios pasos
    assert _elige("gemma4:12b", list(CAT)) is None                                     # ya no es pequeño
    assert _elige("qwen3.5:4b", ["qwen3.5:4b"]) is None                                 # no hay uno mayor instalado


def test_respeta_memoria_e_interruptor(monkeypatch):
    monkeypatch.setattr(cm, "_memoria_gb", lambda m, c: {"qwen3.8:27b": 20.0, "gemma4:31b": 22.0}.get(m, 6.0))
    assert _elige("qwen3.5:4b", list(CAT), memoria_gb=10.0)["to"] == "gemma4:12b"       # lo que no cabe no se ofrece
    monkeypatch.setenv("ANDROMEDA_MULTISTEP_BIGGER", "0")
    assert _elige("qwen3.5:4b", list(CAT)) is None


def test_la_interfaz_dice_si_el_modelo_lo_eligio_andromeda():
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "frontend/src/stores/agent.js").read_text(encoding="utf-8")
    assert "model_auto: !forcedModel() || undefined" in src
    rt = (Path(__file__).resolve().parents[1] / "backend/app/routes/agent.py").read_text(encoding="utf-8")
    assert 'auto_elegido=bool(body.get("model_auto"))' in rt
