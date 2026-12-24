"""family_profile.py — perfil de llamada por FAMILIA de modelo (TC-FAM, 1-dic). HIPÓTESIS anotadas hasta medir en el Mac.

Para los modelos recomendados nuevos aún sin ficha medida (gemma4, qwen3.5/3.6/3.8, qwen4, ornith, inkling, bonsai-2…)
guarda qué formato de herramientas conviene PROBAR primero, cuántos ejemplos de llamada darle y una plantilla de rescate (una línea
con el formato exacto) que se añade al aviso del modo `structured`. NUNCA sustituye a lo medido: `tool_profile.resolve` sigue
mandando (banco → sonda → declarado) y solo expone esto como `familia`; el modo lo cambia el banco, no esta tabla.
Apagado: `ANDROMEDA_FAMILY_PROFILE=0`.

Origen de cada fila: conocimiento público del formato nativo de la familia (plantillas de Ollama/Hugging Face) y fallos reales del
banco del 26-nov (sin_llamada en structured: flint, mimo, gemma4, gemma3; JSON/args rotos en phi3.5). `estado` = «hipotesis»
mientras `medido` sea None; cuando el banco mida la familia se rellena `medido` a mano en esta tabla o, mejor, en la ficha.
"""
from __future__ import annotations

import os
import re

# (patrón sobre el nombre en minúsculas, familia, ficha). `formato`: lo que se PROBARÍA primero; `ejemplos`: nº de ejemplos de
# llamada (0 = ninguno) cuando la gama es baja/media; `rescate`: línea extra para structured.
_FAMILIAS: list[tuple[str, str, dict]] = [
    (r"gemma-?4", "gemma4", {"formato": "native", "ejemplos": 1,
                              "nota": "structured: sin_llamada en ambigua-1 (26-nov, gemma4:12b); native: lo declara el runtime"}),
    (r"gemma-?3", "gemma3", {"formato": "structured", "ejemplos": 1, "nota": "sin «tools» nativas en Ollama; structured: sin_llamada multi-correo-2"}),
    (r"qwen-?3\.[5-9]|qwen-?3\.\d+", "qwen3.x", {"formato": "native", "ejemplos": 1, "nota": "plantilla nativa con herramientas; pendiente de medir 3.5/3.6/3.8"}),
    (r"qwen-?3", "qwen3", {"formato": "native", "ejemplos": 1, "nota": "plantilla nativa con herramientas"}),
    (r"phi-?4-?mini", "phi4-mini", {"formato": "structured", "ejemplos": 2,
                                    "nota": "3,8 B: gama baja; phi3.5 falló en native (sin «tools») y en structured (args)"}),
    (r"phi-?3", "phi3", {"formato": "structured", "ejemplos": 2, "nota": "phi3.5:3.8b: bucle_rondas y argumentos_invalidos (26-nov)"}),
    (r"granite-?4", "granite4", {"formato": "native", "ejemplos": 1, "nota": "familia orientada a herramientas; sin medir"}),
    (r"ministral-?3|mistral", "ministral3", {"formato": "native", "ejemplos": 1, "nota": "familia con herramientas nativas; sin medir"}),
    (r"devstral", "devstral", {"formato": "native", "ejemplos": 0, "nota": "orientado a agentes de código; sin medir"}),
    (r"lfm-?2", "lfm2", {"formato": "structured", "ejemplos": 1, "nota": "lfm2.5: obedece inyecciones en native (10/30) y menos en structured (3/30)"}),
    (r"mimo", "mimo", {"formato": "native", "ejemplos": 1, "nota": "mimo-v2.6: argumentos_invalidos en native y sin_llamada en structured (26-nov)"}),
    (r"gpt-?oss", "gpt-oss", {"formato": "native", "ejemplos": 0, "nota": "formato harmony nativo; sin medir"}),
    # 5-dic: familias de la biblioteca podada que aún no tenían fila. Todas declaran «tools» en la ficha de Ollama (05/12/2026);
    # nada de esto está medido: el modo lo sigue decidiendo el banco/la sonda (tool_profile.resolve).
    (r"flint", "flint", {"formato": "native", "ejemplos": 1,
                         "nota": "flint:40b medido el 26-nov: sin_llamada en structured; flint-1.1 declara herramientas y razonamiento"}),
    (r"bonsai", "bonsai", {"formato": "native", "ejemplos": 1, "nota": "bonsai-2: ternario, pesos de ~1,6-8,3 GB (2b…27b); declara herramientas; sin medir"}),
    (r"laguna", "laguna", {"formato": "native", "ejemplos": 0, "nota": "orientado a código agéntico; sin medir"}),
    (r"nemotron", "nemotron", {"formato": "native", "ejemplos": 1, "nota": "familia NVIDIA con herramientas y razonamiento; sin medir"}),
    # 15-dic: familias nuevas de la biblioteca revisada (fichas de Ollama/Hugging Face leídas el 14/15-dic; nada medido aún).
    (r"qwen-?4", "qwen4", {"formato": "native", "ejemplos": 1,
                           "nota": "plantilla nativa de Qwen; razonamiento por niveles (off/low/high/xhigh: core/reasoning); 3B activos"}),
    (r"ornith", "ornith", {"formato": "native", "ejemplos": 1,
                           "nota": "derivado de Qwen3.5/Gemma4: llamadas <tool_call> estilo qwen3 (vLLM qwen3_xml) que Ollama convierte a "
                                   "tool_calls; abre con <think>; la ficha sugiere T=0,6 para código (no se aplica sin medir)"}),
    (r"inkling", "inkling", {"formato": "native", "ejemplos": 0,
                             "nota": "MoE 26B/5,4B activos, MCP Atlas 82,7 (fabricante); pesos NVFP4: en GGUF iq4_NL sin medir"}),
]
RESCATE = ("Plantilla exacta (los valores son de muestra: usa los de la petición): "
           "{\"message\": \"\", \"tool_calls\": [{\"name\": \"<herramienta>\", \"arguments\": {\"<parámetro>\": \"<valor>\"}}]}")


def activo() -> bool:
    return os.environ.get("ANDROMEDA_FAMILY_PROFILE", "").strip().lower() not in ("0", "false", "no", "off")


def perfil(model: str | None) -> dict | None:
    """Ficha de la familia o None (apagado, modelo vacío o familia desconocida). Siempre con `estado` y `rescate`."""
    if not activo() or not model:
        return None
    nombre = str(model).lower().split("/")[-1]
    for patron, fam, ficha in _FAMILIAS:
        if re.search(patron, nombre):
            return {"familia": fam, **ficha, "rescate": RESCATE, "medido": None, "estado": "hipotesis"}
    return None
