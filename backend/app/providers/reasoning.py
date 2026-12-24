"""
reasoning.py — Mismo modelo, más o menos cómputo.

Los modelos de razonamiento pueden pensar antes de responder o no. Ollama lo
controla con el parámetro `think` (booleano; en gpt-oss, "low" | "medium" | "high").
Es la forma real de graduar la potencia SIN cambiar de modelo:

    Rápido / Equilibrado  → sin razonamiento (responde al momento)
    Fuerte                → razona (gpt-oss: esfuerzo medio)
    Máximo                → razona a fondo (gpt-oss: esfuerzo alto)

Además, qwen3 razona SIEMPRE por defecto: hasta un "hola" generaba un
razonamiento oculto largo antes de contestar. Con esto, los mensajes sencillos
van directos.

Solo se envía a familias que lo admiten: a un modelo sin razonamiento, Ollama
responde con error.
"""
from __future__ import annotations

import re

_BOOLEANO = ("gemma4:12b", "qwen3", "deepseek-r1", "qwq", "magistral", "phi4-reasoning", "cogito", "ornith", "inkling", "nemotron3", "nemotron-3")
_ESFUERZO = ("gpt-oss",)
# 15-dic: Qwen 4 gradúa el razonamiento con niveles propios (off/low/high/xhigh según la ficha de Ollama del 14-dic). «xhigh» no se
# envía hasta medirlo (puede alargar mucho la respuesta); si el runtime rechaza un nivel, el backend reintenta sin `think`.
_NIVELES_QWEN4 = ("qwen4",)
_SIN_RAZONAMIENTO = ("qwen3-coder", "qwen3-vl", "qwen3-embedding")


# Q3: lo que Ollama declara en /api/show («thinking» en capabilities) manda sobre la tabla de nombres. Se rellena desde
# agent/capabilities.model_capabilities; la tabla queda como respaldo para modelos aún no consultados.
_DECLARADO: dict[str, bool] = {}


def register_thinking(model: str, thinking: bool) -> None:
    if model:
        _DECLARADO[model.lower()] = bool(thinking)
        if model.lower().endswith(":latest"):
            _DECLARADO[model.lower()[:-7]] = bool(thinking)


def supports_thinking(model: str | None) -> bool:
    m = (model or "").lower()
    if m in _DECLARADO:
        return _DECLARADO[m]
    if any(m.startswith(x) for x in _SIN_RAZONAMIENTO):
        return False
    return any(m.startswith(x) for x in _BOOLEANO + _ESFUERZO + _NIVELES_QWEN4)

# Gemma 4 (sobre todo en GGUF) razona aunque Ollama no declare «thinking»: sin `think: false` podía gastar el tope sin escribir nada.
_RAZONA_SIN_DECLARAR = re.compile(r"gemma[-_]?4(?!\d)")


def think_option(model: str | None, level: str | None):
    """Valor de `think` para Ollama, o None si no hay que enviarlo."""
    if not supports_thinking(model):
        # apagarlo es seguro sin la capacidad declarada; encenderlo no, así que en potencia alta no se manda nada
        if (level or "").lower() not in ("high", "ultra") and _RAZONA_SIN_DECLARAR.search((model or "").lower()):
            return False
        return None
    m = (model or "").lower()
    nivel = (level or "").lower()
    if any(m.startswith(x) for x in _ESFUERZO):
        return {"low": "low", "mid": "low", "high": "medium", "ultra": "high"}.get(nivel, "medium")
    if any(m.startswith(x) for x in _NIVELES_QWEN4):
        return {"low": False, "mid": "low", "high": "high", "ultra": "high"}.get(nivel)
    if nivel in ("low", "mid"):
        return False
    if nivel in ("high", "ultra"):
        return True
    return None          # sin nivel conocido: el comportamiento por defecto del modelo


def apply(payload: dict, model: str | None, level: str | None) -> dict:
    valor = think_option(model, level)
    if valor is not None:
        payload["think"] = valor
    return payload
