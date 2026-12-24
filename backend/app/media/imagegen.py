"""
imagegen.py — Generación de imágenes 100 % local a través de Ollama (1.3).

Ollama ofrece generación de imagen EXPERIMENTAL en /api/generate con modelos de
imagen (p. ej. `x/z-image-turbo`). La API puede cambiar: por eso
  · el modelo lo elige el usuario (no se decide por prefijo de nombre);
  · la extracción de la imagen acepta las formas conocidas (`image`, `images[0]`);
  · cualquier fallo se devuelve como error legible, nunca se inventa una imagen.
NO verificado contra una instalación real de Ollama con modelo de imagen.
"""
from __future__ import annotations

import base64
import hashlib
import re
import time
from pathlib import Path

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
MIN_SIDE, MAX_SIDE, STEP = 256, 2048, 64
MAX_PROMPT = 2000
SUGGESTED = ["x/z-image-turbo"]
NAME_RE = re.compile(r"^[0-9a-f]{16}\.png$")


class ImageGenError(Exception):
    """Error mostrable al usuario."""


def validate_params(prompt: str, width: int | None, height: int | None, steps: int | None) -> tuple[str, int, int, int]:
    p = (prompt or "").strip()
    if not p:
        raise ImageGenError("Escribe qué imagen quieres.")
    if len(p) > MAX_PROMPT:
        raise ImageGenError(f"El texto es demasiado largo (máximo {MAX_PROMPT} caracteres).")

    def side(v, default):
        v = default if v in (None, 0) else int(v)
        if not (MIN_SIDE <= v <= MAX_SIDE):
            raise ImageGenError(f"El tamaño debe estar entre {MIN_SIDE} y {MAX_SIDE} px.")
        return (v // STEP) * STEP          # los modelos de difusión piden múltiplos de 64

    st = 0 if steps in (None, 0) else int(steps)
    if not (0 <= st <= 100):
        raise ImageGenError("Los pasos deben estar entre 0 y 100.")
    return p, side(width, 1024), side(height, 1024), st


def extract_image_b64(resp: dict) -> str:
    """Saca el PNG en base64 de la respuesta de Ollama; lanza ImageGenError si no hay imagen."""
    if not isinstance(resp, dict):
        raise ImageGenError("Respuesta inesperada de Ollama.")
    if resp.get("error"):
        raise ImageGenError(str(resp["error"])[:300])
    cand = resp.get("image")
    if not cand and isinstance(resp.get("images"), list) and resp["images"]:
        cand = resp["images"][0]
    if not cand or not isinstance(cand, str):
        raise ImageGenError("El modelo no devolvió ninguna imagen. ¿Es un modelo de imagen compatible con tu versión de Ollama?")
    return cand.split(",", 1)[-1] if cand.startswith("data:") else cand


def decode_png(b64: str, max_bytes: int = 40 * 1024 * 1024) -> bytes:
    try:
        raw = base64.b64decode(b64, validate=False)
    except Exception as exc:  # noqa: BLE001
        raise ImageGenError("La imagen devuelta no es base64 válido.") from exc
    if not raw.startswith(PNG_MAGIC):
        raise ImageGenError("La imagen devuelta no es un PNG.")
    if len(raw) > max_bytes:
        raise ImageGenError("La imagen devuelta es demasiado grande.")
    return raw


def save_png(folder: Path, raw: bytes) -> str:
    folder.mkdir(parents=True, exist_ok=True)
    name = hashlib.sha256(raw).hexdigest()[:16] + ".png"
    (folder / name).write_bytes(raw)
    return name


def build_request(model: str, prompt: str, width: int, height: int, steps: int, seed: int | None) -> dict:
    body: dict = {"model": model, "prompt": prompt, "stream": False, "width": width, "height": height}
    if steps:
        body["steps"] = steps
    if seed is not None:
        body["options"] = {"seed": int(seed)}
    return body


def timed() -> float:
    return time.monotonic()
