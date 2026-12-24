"""Perfil de memoria por modelo y presupuesto configurable (lote M3a, Andromeda Lite 1.2).

Principio: Andromeda usa la cantidad justa que pide cada modelo en cada PC. Ninguna
cifra de memoria va escrita en el código de decisión:

  · la HUELLA REAL de cada modelo se aprende del `size` de `/api/ps` la primera vez que
    se carga, y se guarda con digest + contexto + versión de Ollama; si cambia alguno,
    la medida se descarta y se vuelve a medir;
  · antes de la primera medida se usa la estimación del catálogo (`model_catalog`);
  · los pocos valores que no se pueden medir (holguras) viven en `config/hardware_policies.yaml`,
    sección `memory_budget`, con nombre y comentario. `_DEFAULTS` es solo la copia de seguridad.

Unidad interna: bytes. Para mostrar y comparar con el presupuesto, GiB (`BYTES_PER_GIB`).
"""
from __future__ import annotations

from app.platform_support import paths as _paths
import json
import logging
import os
import threading
import time
from pathlib import Path
from typing import Callable

logger = logging.getLogger("andromeda.memory_profile")

# Única definición de unidades de memoria de Andromeda (el resto de módulos las importa).
BYTES_PER_GIB = 1024 ** 3      # GiB: unidad para mostrar y comparar con el presupuesto
BYTES_PER_GB = 1000 ** 3       # GB decimales: lo que informa /api/ps vía single_model.loaded
BYTES_PER_MB = 1024 ** 2

_DEFAULTS = {
    "headroom_fraction": 0.85,        # holgura para el sistema, el KV cache y la propia app
    "cpu_only_ram_fraction": 0.6,     # sin GPU, parte de la RAM que puede ocupar un modelo
    "swap_alert_percent": 50,         # (no macOS) swap a partir del cual se recorta el presupuesto
    "swap_factor": 0.6,               # factor que se aplica entonces
}
_cfg: dict = dict(_DEFAULTS)


def configure(section: dict | None) -> None:
    global _cfg
    merged = dict(_DEFAULTS)
    for k, v in (section or {}).items():
        if k in merged:
            merged[k] = v
    _cfg = merged


def budget_cfg() -> dict:
    return _cfg


# ── huella aprendida ─────────────────────────────────────────────────────────
# Formato (B2): {"version": 2, "modelos": {nombre: {"digest", "version", "ultimo": "<ctx>", "t",
#                                                   "puntos": {"<ctx>": bytes, ...}}}}
# Varios puntos (contexto → bytes) por modelo: así se ve cuánto crece la memoria con el contexto (pendiente por 1.000
# tokens) en vez de pisar la medida anterior. Un contexto que /api/ps no informa se guarda como «desconocido», nunca como 0.
# El fichero NO se llama memory_profile.json: ese es el perfil de memoria DEL USUARIO (memory/profile.py) y compartir nombre
# hacía que una escritura pisara a la otra.
DESCONOCIDO = "desconocido"
_FILE = "model_footprints.json"
_LEGACY_FILE = "memory_profile.json"
_lock = threading.Lock()
_entries: dict[str, dict] = {}
_ollama_version: str | None = None
_loaded_from_disk = False


def _dir() -> Path:
    return _paths.data_dir()


def _path() -> Path:
    return _dir() / _FILE


def _persist_enabled() -> bool:
    return os.environ.get("ANDROMEDA_ENVIRONMENT") != "test"


def _ctx_key(ctx: int | None) -> str:
    try:
        c = int(ctx or 0)
    except (TypeError, ValueError):
        c = 0
    return str(c) if c > 0 else DESCONOCIDO


def _migrate_entry(old: dict) -> dict | None:
    """Formato antiguo {digest, ctx, version, bytes, t} → formato con puntos."""
    try:
        b = int(old["bytes"])
    except (KeyError, TypeError, ValueError):
        return None
    if b <= 0:
        return None
    k = _ctx_key(old.get("ctx"))
    return {"digest": old.get("digest") or "", "version": old.get("version") or "", "ultimo": k,
            "t": int(old.get("t") or 0), "puntos": {k: b}}


def _migrate_legacy() -> None:
    """Trae las huellas del `memory_profile.json` antiguo (copia de seguridad antes) sin tocar lo que sea del perfil del usuario."""
    legacy = _dir() / _LEGACY_FILE
    try:
        data = json.loads(legacy.read_text(encoding="utf-8"))
    except Exception:                                          # noqa: BLE001 — no existe o no es nuestro
        return
    if not isinstance(data, dict) or not isinstance(data.get("modelos"), dict):
        return
    try:
        stamp = time.strftime("%Y%m%d-%H%M%S")
        legacy.with_name(f"{_LEGACY_FILE}.bak-{stamp}").write_bytes(legacy.read_bytes())
    except OSError as exc:
        logger.warning("no se pudo hacer copia de %s; no se migra: %s", legacy.name, exc)
        return
    for name, old in data["modelos"].items():
        if isinstance(old, dict) and "puntos" not in old and name not in _entries and (e := _migrate_entry(old)):
            _entries[name] = e
    resto = {k: v for k, v in data.items() if k != "modelos"}
    try:
        if resto:
            from app.platform_support.fsutil import atomic_write_json  # CORE-04
            atomic_write_json(legacy, resto, ensure_ascii=False, indent=1)                         # perfil del usuario intacto
        else:
            legacy.unlink()                                    # solo eran huellas nuestras
    except OSError as exc:
        logger.debug("no se pudo limpiar %s: %s", legacy.name, exc)
    _save()


def _load() -> None:
    global _loaded_from_disk
    if _loaded_from_disk:
        return
    _loaded_from_disk = True
    if not _persist_enabled():
        return
    try:
        data = json.loads(_path().read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("modelos"), dict):
            for name, e in data["modelos"].items():
                if isinstance(e, dict) and isinstance(e.get("puntos"), dict):
                    _entries[name] = e
    except Exception:                                          # noqa: BLE001 — sin fichero o ilegible: se mide de nuevo
        pass
    _migrate_legacy()


def _save() -> None:
    if not _persist_enabled():
        return
    try:
        p = _path()
        p.parent.mkdir(parents=True, exist_ok=True)
        from app.platform_support.fsutil import atomic_write_text as _awt  # CORE-04
        _awt(p, json.dumps({"version": 2, "modelos": _entries}, ensure_ascii=False, indent=1))
    except Exception as exc:                                   # noqa: BLE001
        logger.debug("no se pudo guardar el perfil de memoria: %s", exc)


def set_ollama_version(version: str | None) -> None:
    """Versión de Ollama actual. Si cambia, las medidas hechas con otra versión dejan de valer."""
    global _ollama_version
    with _lock:
        _load()
        _ollama_version = version or None


def _vigente(e: dict, digest: str | None = None) -> bool:
    if _ollama_version and e.get("version") and e["version"] != _ollama_version:
        return False
    return not (digest and e.get("digest") and e["digest"] != digest)


def observe(name: str, digest: str | None, ctx: int | None, size_bytes: int | float | None) -> None:
    """Anota lo que ocupa `name` cargado con ese contexto (campo `size` de /api/ps)."""
    if not name or not size_bytes or size_bytes <= 0:
        return
    with _lock:
        _load()
        e = _entries.get(name)
        if e is not None and not _vigente(e, digest):
            e = None                                           # otro digest u otra versión de Ollama: los puntos viejos no valen
        if e is None:
            e = {"digest": digest or "", "version": _ollama_version or "", "ultimo": "", "t": 0, "puntos": {}}
        k = _ctx_key(ctx)
        if _entries.get(name) is e and e["puntos"].get(k) == int(size_bytes) and e.get("ultimo") == k:
            return                                             # igual que lo ya guardado: no se reescribe el disco
        e["puntos"][k] = int(size_bytes)
        e["ultimo"], e["t"] = k, int(time.time())
        e["digest"] = digest or e.get("digest") or ""
        e["version"] = _ollama_version or e.get("version") or ""
        _entries[name] = e
        _save()


def _numericos(e: dict) -> list[tuple[int, int]]:
    """[(contexto, bytes)] ordenados, sin el punto «desconocido»."""
    return sorted((int(k), int(v)) for k, v in e["puntos"].items() if k != DESCONOCIDO)


def _ajuste(pts: list[tuple[int, int]]) -> tuple[float, float] | None:
    """Recta bytes = base + pendiente·contexto (mínimos cuadrados). Necesita ≥2 contextos distintos."""
    if len({c for c, _ in pts}) < 2:
        return None
    n = len(pts)
    sx, sy = sum(c for c, _ in pts), sum(b for _, b in pts)
    sxx, sxy = sum(c * c for c, _ in pts), sum(c * b for c, b in pts)
    den = n * sxx - sx * sx
    if den == 0:
        return None
    pend = (n * sxy - sx * sy) / den
    return (sy - pend * sx) / n, pend


def measured_gib(name: str, *, digest: str | None = None, ctx: int | None = None) -> float | None:
    """Huella medida (GiB) o None si no hay medida válida.

    Con `ctx` solo vale el punto medido con ESE contexto; sin `ctx`, la última medida. Se descarta si se midió con otra
    versión de Ollama o si el digest pedido difiere.
    """
    with _lock:
        _load()
        e = _entries.get(name)
        if not e or not _vigente(e, digest):
            return None
        k = _ctx_key(ctx) if ctx else e.get("ultimo")
        b = e["puntos"].get(k) if k else None
        return round(b / BYTES_PER_GIB, 2) if b else None


def slope_gib_per_1k(name: str, *, digest: str | None = None) -> float | None:
    """GiB que añade cada 1.000 tokens de contexto (necesita ≥2 contextos medidos)."""
    with _lock:
        _load()
        e = _entries.get(name)
        aj = _ajuste(_numericos(e)) if e and _vigente(e, digest) else None
        return aj[1] * 1000 / BYTES_PER_GIB if aj else None


def base_gib(name: str, *, digest: str | None = None) -> float | None:
    """GiB con contexto 0 (pesos + lo fijo), de la recta ajustada."""
    with _lock:
        _load()
        e = _entries.get(name)
        aj = _ajuste(_numericos(e)) if e and _vigente(e, digest) else None
        return aj[0] / BYTES_PER_GIB if aj else None


def predicted_gib(name: str, ctx: int, *, digest: str | None = None, extrapolate: bool = False) -> float | None:
    """Huella para un contexto no medido, por interpolación. Fuera del rango medido solo con `extrapolate=True`."""
    with _lock:
        _load()
        e = _entries.get(name)
        if not e or not _vigente(e, digest):
            return None
        pts = _numericos(e)
        aj = _ajuste(pts)
        if not aj or not ctx:
            return None
        if not extrapolate and not (pts[0][0] <= int(ctx) <= pts[-1][0]):
            return None
        return (aj[0] + aj[1] * int(ctx)) / BYTES_PER_GIB


def estimate_gib(name: str, fallback: Callable[[str], float], *, digest: str | None = None,
                 ctx: int | None = None) -> float:
    """Huella medida si la hay; si no, la interpolada entre contextos medidos; si no, la estimación del catálogo."""
    m = measured_gib(name, digest=digest, ctx=ctx)
    if m is None and ctx:
        m = predicted_gib(name, ctx, digest=digest)
        m = round(m, 2) if m is not None else None
    return m if m is not None else float(fallback(name))


def reset() -> None:
    """Solo para pruebas."""
    global _loaded_from_disk, _ollama_version
    with _lock:
        _entries.clear()
        _loaded_from_disk = False
        _ollama_version = None
