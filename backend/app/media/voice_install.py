"""
voice_install.py — Instalar el modelo de dictado (faster-whisper) con el consentimiento del usuario.

Nada se descarga solo: la interfaz muestra qué se baja, de dónde y cuánto pesa, y solo con un «sí»
explícito (`consent: true`) se inicia. La descarga:
  · respeta el modo «Sin red» / la salida de red de Capacidades (netpolicy.guard) y queda anotada en el panel de red;
  · va a un directorio temporal y solo se mueve a su sitio si el tamaño y el SHA-256 (cuando el
    servidor lo publica) coinciden; si falla o se cancela no queda un modelo a medias;
  · pide todo a UN host (HF_BASE, por defecto huggingface.co); Hugging Face redirige los ficheros grandes a su CDN y
    esas redirecciones se siguen (límite honesto: el aviso al usuario nombra el host inicial, no el CDN).
NO verificado contra el Hugging Face real en este entorno: solo con un servidor falso que imita su API
(`/api/models/<repo>/tree/main` y `/<repo>/resolve/main/<fichero>`). Los tamaños del catálogo son aproximados.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import shutil
from pathlib import Path
from urllib.parse import urlparse

import httpx

from app.security.netpolicy import guarded_client

logger = logging.getLogger("andromeda.voice.install")

CATALOG = {
    "tiny":  {"repo": "Systran/faster-whisper-tiny",  "approx_mb": 75,  "quality": 1},
    "base":  {"repo": "Systran/faster-whisper-base",  "approx_mb": 145, "quality": 2},
    "small": {"repo": "Systran/faster-whisper-small", "approx_mb": 480, "quality": 3},
}
DEFAULT_MODEL = "base"
SKIP = {".gitattributes", "README.md"}
_STATE_IDLE = {"status": "idle", "model": None, "progress": 0, "done_bytes": 0, "total_bytes": 0, "error": ""}
STATE: dict = dict(_STATE_IDLE)
_task: asyncio.Task | None = None


def hf_base() -> str:
    return (os.environ.get("ANDROMEDA_HF_BASE") or "https://huggingface.co").rstrip("/")


def model_dir(data_dir: Path) -> Path:
    from app.media.voice import _model_dir
    return _model_dir(data_dir)


def installed(data_dir: Path) -> bool:
    return (model_dir(data_dir) / "model.bin").is_file()


def package_available() -> bool:
    """R1: saber si está instalado SIN importarlo (importar faster_whisper arrastra PyAV: ~0,4 s en el bucle)."""
    import importlib.util
    try:
        return importlib.util.find_spec("faster_whisper") is not None
    except (ImportError, ValueError):
        return False


def info(data_dir: Path) -> dict:
    return {
        "installed": installed(data_dir), "package": package_available(), "default": DEFAULT_MODEL,
        "host": (urlparse(hf_base()).hostname or ""), "path": str(model_dir(data_dir)),
        "models": [{"id": k, **{a: b for a, b in v.items() if a != "repo"}} for k, v in CATALOG.items()],
        "job": dict(STATE),
    }


def _reset(**kw) -> None:
    STATE.clear(); STATE.update(_STATE_IDLE); STATE.update(kw)


async def _download(client: httpx.AsyncClient, url: str, dest: Path, expect_size: int | None, expect_sha: str | None) -> None:
    h = hashlib.sha256()
    size = 0
    async with client.stream("GET", url, follow_redirects=True, timeout=httpx.Timeout(60, connect=15)) as r:
        r.raise_for_status()
        with open(dest, "wb") as f:
            async for chunk in r.aiter_bytes(1 << 20):
                f.write(chunk); h.update(chunk); size += len(chunk)
                STATE["done_bytes"] += len(chunk)
                tot = STATE["total_bytes"] or 1
                STATE["progress"] = min(99, int(STATE["done_bytes"] * 100 / tot))
    if expect_size is not None and size != expect_size:
        raise RuntimeError(f"tamaño incorrecto en {dest.name}: {size} ≠ {expect_size}")
    if expect_sha and h.hexdigest() != expect_sha:
        raise RuntimeError(f"la suma SHA-256 de {dest.name} no coincide")


async def run(data_dir: Path, model: str, guard=None) -> None:
    """Descarga e instala `model`. Actualiza STATE; nunca lanza (el error queda en STATE)."""
    spec = CATALOG[model]
    final = model_dir(data_dir)
    tmp = final.parent / (final.name + ".partial")
    _reset(status="downloading", model=model)
    try:
        base = hf_base()
        if guard:
            guard("voice-model", base, f"modelo de dictado {model}")
        shutil.rmtree(tmp, ignore_errors=True)
        tmp.mkdir(parents=True, exist_ok=True)
        async with guarded_client("voice_download", trust_env=True) as client:
            r = await client.get(f"{base}/api/models/{spec['repo']}/tree/main", timeout=20)
            r.raise_for_status()
            files = [e for e in r.json() if e.get("type") == "file" and Path(e["path"]).name not in SKIP and "/" not in e["path"]]
            if not any(e["path"] == "model.bin" for e in files):
                raise RuntimeError("el repositorio no contiene model.bin")
            STATE["total_bytes"] = sum(int(e.get("size") or 0) for e in files)
            for e in files:
                name = e["path"]
                sha = (e.get("lfs") or {}).get("oid")
                await _download(client, f"{base}/{spec['repo']}/resolve/main/{name}", tmp / name, int(e["size"]) if e.get("size") is not None else None, sha)
        STATE.update(status="verifying", progress=99)
        if final.exists():
            shutil.rmtree(final)
        final.parent.mkdir(parents=True, exist_ok=True)
        tmp.rename(final)
        STATE.update(status="ready", progress=100, error="")
    except asyncio.CancelledError:
        STATE.update(status="cancelled", error="")
        raise
    except Exception as exc:                                     # noqa: BLE001
        logger.warning(f"Instalación del modelo de voz falló: {exc}")
        STATE.update(status="error", error=str(exc)[:200])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def start(data_dir: Path, model: str, guard=None) -> bool:
    """Lanza la descarga en segundo plano. False si ya hay una en curso."""
    global _task
    if _task and not _task.done():
        return False
    from app.core.background import spawn
    _task = spawn(run(data_dir, model, guard), name="voice-model-install")
    return True


def cancel() -> bool:
    if _task and not _task.done():
        _task.cancel()
        return True
    return False


def remove(data_dir: Path) -> bool:
    d = model_dir(data_dir)
    if d.exists():
        shutil.rmtree(d) if d.is_dir() else d.unlink()
        _reset()
        return True
    return False
