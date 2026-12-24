"""embedding_catalog.py — modelos de embeddings que Andromeda sabe usar, con datos para compararlos en la biblioteca.

Los tamaños son aproximados (los de la ficha de Ollama en el momento de escribir esto; confírmalos en ollama.com/library).
Elegir uno NO lo instala: `ollama pull <modelo>`. Cambiar de modelo reindexa la memoria sola, en segundo plano."""
from __future__ import annotations

from app.platform_support import paths as _paths
import os
from pathlib import Path

# id, etiqueta de tamaño, disco aprox. (GB), dimensiones, contexto (tokens), idiomas, licencia, calidad (1-5), velocidad (1-5), nota
CATALOG: tuple[dict, ...] = (
    {"id": "bge-m3", "params": "567M", "gb": 1.2, "dim": 1024, "ctx": 8192, "langs": "100+ (es, ca, de, fr, zh…)", "license": "MIT",
     "quality": 4, "speed": 3, "recommended": True,
     "note": "El mejor equilibrio para Lite en varios idiomas. Recomendado."},
    {"id": "qwen3-embedding:0.6b", "params": "0.6B", "gb": 0.64, "dim": 1024, "ctx": 32768, "langs": "100+", "license": "Apache 2.0",
     "quality": 4, "speed": 4, "recommended": False, "note": "Multilingüe y pequeño; contexto enorme."},
    {"id": "qwen3-embedding:4b", "params": "4B", "gb": 2.5, "dim": 2560, "ctx": 32768, "langs": "100+", "license": "Apache 2.0",
     "quality": 5, "speed": 2, "recommended": False, "note": "Más calidad; ocupa memoria junto al LLM."},
    {"id": "qwen3-embedding:8b", "params": "8B", "gb": 4.7, "dim": 4096, "ctx": 32768, "langs": "100+", "license": "Apache 2.0",
     "quality": 5, "speed": 1, "recommended": False, "note": "El de más calidad; solo con VRAM de sobra."},
    {"id": "nomic-embed-text-v2-moe", "params": "475M", "gb": 0.96, "dim": 768, "ctx": 512, "langs": "~100", "license": "Apache 2.0",
     "quality": 3, "speed": 3, "recommended": False, "note": "Versión multilingüe de nomic."},
    {"id": "snowflake-arctic-embed2", "params": "568M", "gb": 1.2, "dim": 1024, "ctx": 8192, "langs": "multilingüe", "license": "Apache 2.0",
     "quality": 4, "speed": 3, "recommended": False, "note": "Alternativa a bge-m3."},
    {"id": "granite-embedding:278m", "params": "278M", "gb": 0.56, "dim": 768, "ctx": 512, "langs": "12", "license": "Apache 2.0",
     "quality": 3, "speed": 4, "recommended": False, "note": "Pequeño; pocos idiomas."},
    {"id": "nomic-embed-text", "params": "137M", "gb": 0.27, "dim": 768, "ctx": 2048, "langs": "inglés (centrado)", "license": "Apache 2.0",
     "quality": 2, "speed": 5, "recommended": False, "note": "Respaldo ligero cuando no hay nada mejor instalado: rápido, pero flojo en español/catalán."},
)


def _file() -> Path:
    base = str(_paths.data_dir())
    return Path(base) / "embed_model.txt"


def saved_choice() -> str | None:
    """Modelo de embeddings elegido por el usuario en la biblioteca (None = automático: el mejor instalado)."""
    try:
        v = _file().read_text(encoding="utf-8").strip()
        return v or None
    except OSError:
        return None


def save_choice(model: str | None) -> None:
    p = _file()
    p.parent.mkdir(parents=True, exist_ok=True)
    if model:
        p.write_text(model.strip(), encoding="utf-8")
    elif p.exists():
        p.write_text("", encoding="utf-8")


def valid_ids() -> set[str]:
    return {c["id"] for c in CATALOG} | {c["id"].split(":")[0] for c in CATALOG}
