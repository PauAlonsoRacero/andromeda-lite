"""footprint.py — NEW-49: perfil de huella mínima, con nombre y medición honesta.

Perfiles: `full` (por defecto) y `minimal`. El mínimo apaga lo que consume memoria/CPU/arranque sin ser necesario para chatear y usar el
agente; NUNCA toca seguridad (permisos, política, aislamiento, modo «Sin red», escáneres, ganchos de seguridad): `SECURITY_UNTOUCHED`.
Qué apaga (`STEPS`), cada paso reutiliza un punto de arranque existente:
  · warmup              — precarga de modelos al arrancar (la primera respuesta tarda más; el modelo se carga al usarlo).
  · semantic_download   — descarga/ajuste en segundo plano del modelo de embeddings (la memoria por significado se activa a mano).
  · background_jobs     — consolidación de memoria en reposo, informe diario y wiki nocturna (se pueden lanzar a mano).
  · quality_snapshots   — instantáneas periódicas de calidad.
  · diag_watchers       — vigilantes de la consola de diagnóstico.
  · full_tool_schemas   — esquemas completos de herramientas: en mínimo van compactos (1.ª frase) y la selección por relevancia
                          (`only`) y la pasarela MCP siguen cargando herramientas bajo demanda.
  · model_size          — recomienda modelos pequeños (≤ `SMALL_MODEL_GB`).
Se aplica en el SIGUIENTE arranque (lo que ya corre no se mata). Volver a `full` es un único cambio.
Medición: al terminar cada arranque se guarda, para el perfil activo, la duración del arranque y la memoria residente del proceso
(`source: measured`, con fecha). La comparación solo se da si hay mediciones REALES de los dos perfiles; si no, `unknown` (nunca una
estimación presentada como medida). Estado en `<datos>/footprint.json`.
"""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

FILE = "footprint.json"
PROFILES = ("full", "minimal")
SMALL_MODEL_GB = 4.0
STEPS = {
    "warmup": "Precarga de modelos al arrancar",
    "semantic_download": "Descarga automática del modelo de memoria por significado",
    "background_jobs": "Consolidación de memoria en reposo, informe diario y wiki nocturna",
    "quality_snapshots": "Instantáneas periódicas de calidad",
    "diag_watchers": "Vigilantes de la consola de diagnóstico",
    "full_tool_schemas": "Descripciones completas de herramientas (pasan a compactas)",
    "model_size": "Modelos grandes recomendados (se recomiendan pequeños)",
}
SECURITY_UNTOUCHED = ("permisos y aprobaciones", "política declarativa", "aislamiento de comandos", "modo Sin red",
                      "escáner de skills", "ganchos de seguridad")
_cache: dict = {}
_LOCK = threading.Lock()


def _path(data_dir=None) -> Path:
    if data_dir is None:
        from app.platform_support import paths
        data_dir = paths.data_dir()
    return Path(data_dir) / FILE


def _load(data_dir=None) -> dict:
    p = _path(data_dir)
    try:
        st = p.stat()
        key = (str(p), st.st_mtime_ns, st.st_size)
    except OSError:
        return {}
    if _cache.get("k") == key:
        return dict(_cache["v"])
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        d = d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        d = {}
    _cache.update(k=key, v=d)
    return dict(d)


def active(data_dir=None) -> str:
    env = os.environ.get("ANDROMEDA_FOOTPRINT")
    if env in PROFILES:
        return env
    p = _load(data_dir).get("profile")
    return p if p in PROFILES else "full"


def allows(step: str, data_dir=None) -> bool:
    """¿Este paso está activo con el perfil actual? (en `full`, todos)."""
    if step not in STEPS:
        raise KeyError(step)
    return active(data_dir) == "full"


def _save(d: dict, data_dir=None) -> None:
    from app.platform_support.fsutil import atomic_write_json
    atomic_write_json(_path(data_dir), d)


def set_profile(name: str, data_dir=None) -> dict:
    if name not in PROFILES:
        raise ValueError("err.footprint_bad_profile")
    with _LOCK:
        d = _load(data_dir)
        d["profile"] = name
        _save(d, data_dir)
    return status(data_dir)


def rss_bytes() -> int | None:
    """Memoria residente del proceso, medida (psutil si está; si no, /proc). None si no se puede medir."""
    try:
        import psutil
        return int(psutil.Process().memory_info().rss)
    except Exception:                                                  # noqa: BLE001
        pass
    try:
        with open("/proc/self/statm", encoding="ascii") as f:
            return int(f.read().split()[1]) * os.sysconf("SC_PAGE_SIZE")
    except (OSError, ValueError, AttributeError):
        return None


def record_startup(ms: float, rss: int | None = None, data_dir=None) -> dict:
    """Guarda la medición del arranque recién terminado para el perfil activo (solo valores medidos)."""
    prof = active(data_dir)
    m = {"startup_ms": {"value": round(float(ms), 1), "source": "measured"},
         "rss_mb": ({"value": round(rss / 1e6, 1), "source": "measured"} if rss else {"value": None, "source": "unknown"}),
         "ts": time.time()}
    with _LOCK:
        d = _load(data_dir)
        d.setdefault("measurements", {})[prof] = m
        _save(d, data_dir)
    return m


def comparison(data_dir=None) -> dict:
    ms = _load(data_dir).get("measurements") or {}
    full, mini = ms.get("full"), ms.get("minimal")
    out = {}
    for k in ("startup_ms", "rss_mb"):
        a = (full or {}).get(k) or {}
        b = (mini or {}).get(k) or {}
        if a.get("source") == "measured" and b.get("source") == "measured" and a.get("value") and b.get("value") is not None:
            out[k] = {"full": a["value"], "minimal": b["value"], "saved": round(a["value"] - b["value"], 1), "source": "measured"}
        else:
            out[k] = {"full": a.get("value"), "minimal": b.get("value"), "saved": None, "source": "unknown"}
    return out


def status(data_dir=None) -> dict:
    prof = active(data_dir)
    return {"profile": prof, "forced_by_env": os.environ.get("ANDROMEDA_FOOTPRINT") in PROFILES,
            "loses": [{"id": k, "text": v} for k, v in STEPS.items()], "security_untouched": list(SECURITY_UNTOUCHED),
            "restart_required": True, "small_model_gb": SMALL_MODEL_GB,
            "measurements": _load(data_dir).get("measurements") or {}, "comparison": comparison(data_dir)}


def model_ok(size_gb: float | None, data_dir=None) -> bool:
    """Con el perfil mínimo solo se recomiendan modelos pequeños (tamaño desconocido → no se recomienda)."""
    if allows("model_size", data_dir):
        return True
    return size_gb is not None and size_gb <= SMALL_MODEL_GB
