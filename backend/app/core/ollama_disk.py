"""Rastro en disco de Ollama. Desde la 0.40.22, Ollama guarda en disco (hasta 24 h) el estado interno de las conversaciones con modelos
MLX. No es texto legible, pero sale de la conversación: en incógnito hay que evitarlo o avisar.

Si a Ollama lo lanza Andromeda, se desactiva (`inference_tuning.launch_env`). Si ya estaba abierto no se toca: se avisa.
"""
from __future__ import annotations

import asyncio
import os
import re
import subprocess
import sys

import httpx

from app.security.netpolicy import guarded_client

VAR = "OLLAMA_KV_CACHE_DISK_SIZE"
DESDE = (0, 40, 22)


def _version(texto: str) -> tuple[int, ...]:
    m = re.match(r"(\d+)\.(\d+)\.(\d+)", texto or "")
    return tuple(map(int, m.groups())) if m else ()


def _desactivado(valor: str | None) -> bool:
    return bool(re.fullmatch(r"0+\s*(%|[KMGT]?i?B)?", (valor or "").strip(), re.I))


def _ajuste_del_servidor() -> str:
    """El valor con el que corre Ollama, hasta donde se puede saber desde fuera."""
    from app.core.processes import children
    from app.platform_support.env import build_child_env
    if any(c.owner == "ollama" for c in children()):                       # lo lanzó Andromeda: launch_env
        return os.environ.get(VAR, "0")
    if sys.platform == "darwin":
        try:
            r = subprocess.run(["/bin/launchctl", "getenv", VAR], capture_output=True, text=True, timeout=3,
                               env=build_child_env("launchctl"))
            return r.stdout.strip()
        except (OSError, subprocess.SubprocessError):
            return ""
    return os.environ.get(VAR, "")


async def con_rastro(base: str, tags: list[dict]) -> list[str]:
    """Modelos instalados cuyas conversaciones Ollama puede dejar en disco. Ante la duda (sin versión), se avisa."""
    mlx = [m["name"] for m in tags if m.get("name") and (m.get("details") or {}).get("format") == "safetensors"]
    if not mlx or _desactivado(await asyncio.to_thread(_ajuste_del_servidor)):
        return []
    try:
        async with guarded_client("ollama") as c:
            v = _version((await c.get(f"{base}/api/version", timeout=2.0)).json().get("version", ""))
    except (httpx.HTTPError, ValueError, AttributeError):
        v = ()
    return [] if v and v < DESDE else mlx
