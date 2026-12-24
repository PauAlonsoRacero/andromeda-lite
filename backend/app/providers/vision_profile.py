"""vision_profile.py — NEW-13: capacidad de visión MEDIDA por modelo/runtime/equipo, no deducida del nombre.

Hasta ahora `routes/multimodal.VISION_MODELS` y `core/vision.is_vision_model` daban un modelo por «soportado» al ver su nombre.
Aquí se separan tres cosas:
  · `declared`: lo que dice el runtime (`/api/show` → `capabilities` contiene `vision`); None si no declara nada;
  · `measured`: el resultado de una sonda real EN ESTE EQUIPO (imagen generada aquí, respuesta comprobada con una regla
    independiente: el color); se guarda con runtime, huella del hardware, formatos probados, latencia y tokens;
  · `status`: `verified` (medido bien aquí) | `failed` (medido mal aquí) | `unverified` (sin medición aquí, aunque lo declare
    o lo sugiera el nombre) | `not_declared` (el runtime dice que no tiene visión y no hay medición).
Nunca se devuelve «supported» por el nombre. Una medición de otro equipo o de otra versión del runtime no cuenta como de este.
Privacidad: el almacén no guarda imágenes, preguntas ni respuestas; solo el veredicto y las cifras.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import json
import time
from collections.abc import Awaitable, Callable
from pathlib import Path

from app.platform_support import paths as _paths

PROBE_VERSION = 1
STATUSES = ("verified", "failed", "unverified", "not_declared")
# Llamada al runtime: (mensajes) -> (texto, uso). `uso` puede traer eval_count / prompt_eval_count.
CallFn = Callable[[list[dict]], Awaitable[tuple[str, dict]]]


def _store_path() -> Path:
    return _paths.data_dir() / "vision_profiles.json"


def hw_key(hardware) -> str:
    """Huella corta del equipo (CPU, RAM, GPU, aceleración). Sin hardware detectado → «unknown»."""
    if hardware is None:
        return "unknown"
    g = lambda k, d=None: getattr(hardware, k, None) if not isinstance(hardware, dict) else hardware.get(k, d)  # noqa: E731
    gpus = sorted(str((x or {}).get("name", "")) for x in (g("gpus") or []))
    raw = json.dumps([g("os"), g("cpu_model"), round(float(g("ram_total_gb") or 0)), gpus, g("acceleration")])
    return hashlib.sha256(raw.encode()).hexdigest()[:12]


def _key(model: str, runtime: str, hw: str) -> str:
    return f"{model}|{runtime}|{hw}"


def _load() -> dict:
    try:
        d = json.loads(_store_path().read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(data: dict) -> None:
    from app.platform_support.fsutil import atomic_write_text as _awt  # CORE-04
    p = _store_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    _awt(p, json.dumps(data, ensure_ascii=False, indent=1))


def all_measurements() -> list[dict]:
    return sorted(_load().values(), key=lambda m: (m.get("model", ""), m.get("measured_at", 0)))


def get(model: str, runtime: str, hw: str) -> dict | None:
    m = _load().get(_key(model, runtime, hw))
    return m if m and m.get("probe_version") == PROBE_VERSION else None


def _png(rgb: tuple[int, int, int], side: int = 16) -> bytes:
    import struct
    import zlib

    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    filas = b"".join(b"\x00" + bytes(rgb) * side for _ in range(side))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", side, side, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(filas)) + chunk(b"IEND", b""))


def _jpeg(rgb: tuple[int, int, int]) -> bytes | None:
    try:
        from PIL import Image
    except ImportError:
        return None
    out = io.BytesIO()
    Image.new("RGB", (16, 16), rgb).save(out, format="JPEG", quality=95)
    return out.getvalue()


# Sondas: (formato, color, bytes, palabras aceptadas). La comprobación es independiente del modelo: el color lo fija el test.
def _probes() -> list[tuple[str, str, bytes, tuple[str, ...]]]:
    out = [("image/png", "red", _png((255, 0, 0)), ("red", "rojo", "roja", "rouge", "rot", "vermell", "红"))]
    j = _jpeg((0, 0, 255))
    if j:
        out.append(("image/jpeg", "blue", j, ("blue", "azul", "bleu", "blau", "蓝")))
    return out


_PREGUNTA = "What is the single dominant colour of this image? Answer with one word."


async def measure(call: CallFn, model: str, *, runtime: str, hw: str, declared: bool | None,
                  timeout_s: float = 120.0) -> dict:
    """Mide de verdad y guarda el resultado. Si se cancela no guarda nada (una medición a medias no es una medición)."""
    formats_ok, formats_failed, errors = [], [], []
    tokens_in = tokens_out = 0
    tokens_known = True
    t0 = time.monotonic()
    for fmt, _color, data, palabras in _probes():
        try:
            texto, uso = await asyncio.wait_for(
                call([{"role": "user", "content": _PREGUNTA, "images": [base64.b64encode(data).decode()]}]), timeout=timeout_s)
        except asyncio.CancelledError:
            raise
        except asyncio.TimeoutError:
            formats_failed.append(fmt)
            errors.append("timeout")
            continue
        except Exception as exc:                          # noqa: BLE001 — cualquier fallo = este formato no queda verificado
            formats_failed.append(fmt)
            errors.append(type(exc).__name__)
            continue
        if isinstance(uso, dict) and "eval_count" in uso:
            tokens_in += int(uso.get("prompt_eval_count") or 0)
            tokens_out += int(uso.get("eval_count") or 0)
        else:
            tokens_known = False
        (formats_ok if any(p in (texto or "").lower() for p in palabras) else formats_failed).append(fmt)
    ok = bool(formats_ok) and not formats_failed
    rec = {"model": model, "runtime": runtime, "hardware": hw, "probe_version": PROBE_VERSION, "declared": declared,
           "measured_ok": ok, "formats_ok": formats_ok, "formats_failed": formats_failed, "errors": errors[:5],
           "latency_ms": int((time.monotonic() - t0) * 1000),
           "tokens": {"in": tokens_in, "out": tokens_out} if tokens_known else None,
           "output": "text", "measured_at": time.time()}
    data = _load()
    data[_key(model, runtime, hw)] = rec
    _save(data)
    return rec


def status(model: str, *, declared: bool | None, runtime: str, hw: str) -> dict:
    """Estado mostrado. Solo una medición de ESTE runtime y equipo vale como verificación."""
    m = get(model, runtime, hw)
    if m is not None:
        st = "verified" if m.get("measured_ok") else "failed"
    else:
        st = "not_declared" if declared is False else "unverified"
    return {"model": model, "declared": declared, "status": st, "measured": m, "runtime": runtime, "hardware": hw}


def usable(model: str, *, declared: bool | None, runtime: str, hw: str) -> bool:
    """¿Se le pueden mandar imágenes? No si el runtime dice que no o si aquí se midió que no. Sin medición: sí, pero
    quien lo use debe presentarlo como «no verificado»."""
    return status(model, declared=declared, runtime=runtime, hw=hw)["status"] in ("verified", "unverified")


def failed_here(model: str) -> bool:
    """Para el chat (que no conoce runtime/equipo en ese punto): ¿la medición vigente más reciente de este modelo falló?"""
    ms = [m for m in _load().values() if m.get("model") == model and m.get("probe_version") == PROBE_VERSION]
    if not ms:
        return False
    return not max(ms, key=lambda m: m.get("measured_at", 0)).get("measured_ok")
