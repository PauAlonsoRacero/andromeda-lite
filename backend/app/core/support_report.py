"""support_report.py — «Crear informe para soporte» (§4.16-6).

Reúne lo imprescindible para diagnosticar un fallo y **nunca** conversaciones, memoria, archivos ni claves.
Todo texto pasa por `sanitize` (rutas del usuario → «~», claves y tokens → «[oculto]»). El usuario ve la
vista previa de cada sección antes de guardar el .zip.
"""
from __future__ import annotations

from app.security.log_redaction import sanitize as sanitize

import io
import json
import logging
import os
import platform
import re
import shutil
import sys
import time
import zipfile
from collections import deque
from pathlib import Path
from app.ollama_resolver import ollama_url as _ollama_url

NEVER = ["conversaciones", "memoria y perfil", "archivos del proyecto", "claves y tokens", "el texto de tus consultas web"]
_RECENT: deque[dict] = deque(maxlen=200)


class _Ring(logging.Handler):
    def emit(self, record: logging.LogRecord) -> None:           # noqa: D401
        try:
            _RECENT.append({"ts": record.created, "level": record.levelname, "logger": record.name, "msg": record.getMessage()})
        except Exception:                                         # noqa: BLE001
            pass


_installed = False


def install() -> None:
    """Guarda en memoria los últimos avisos/errores de `andromeda.*` (no escribe nada en disco)."""
    global _installed
    if _installed:
        return
    h = _Ring(level=logging.WARNING)
    logging.getLogger("andromeda").addHandler(h)
    _installed = True



def _versions(app) -> dict:
    return {"andromeda": getattr(app.state.settings, "app_version", "?"), "python": sys.version.split()[0],
            "so": f"{platform.system()} {platform.release()}", "arquitectura": platform.machine()}


async def _ollama(app) -> dict:
    from app.providers import ollama_compat as oc
    url = _ollama_url(app.state.settings)
    v = await oc.fetch_version(url)
    return {"version": v, **oc.assess(v)}


def _models(data_dir: Path) -> list[dict]:
    try:
        raw = json.loads((data_dir / "model_profiles.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    keep = ("recommended_mode", "reason", "native_ok", "structured_ok", "schema_ok", "calls", "probe_version")
    return [{"modelo": m, **{k: p.get(k) for k in keep if k in p}} for m, p in raw.items()]


def _disk(base: Path) -> dict | None:
    try:
        du = shutil.disk_usage(base if base.exists() else base.parent)
        return {"libre_gb": round(du.free / 1e9, 1), "total_gb": round(du.total / 1e9, 1)}
    except OSError:
        return None


def _net() -> list[dict]:
    from app.security.netpolicy import policy
    return [{"ts": e["ts"], "motivo": e["purpose"], "destino": e["host"], "permitida": e["allowed"]} for e in policy.log(200)]


def _errors() -> list[str]:
    lines = [f"{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(e['ts']))} {e['level']} {e['logger']}: {e['msg']}" for e in _RECENT]
    return [sanitize(ln) for ln in lines]


async def collect(app) -> dict:
    from app.data import backup as bk
    base = bk.data_dir(app)
    kv = os.environ.get("OLLAMA_KV_CACHE_TYPE") or os.environ.get("ANDROMEDA_OLLAMA_KV_CACHE_TYPE") or "f16 (por defecto)"
    sn = getattr(app.state, "session_numctx", None)
    numctx = {}
    if sn is not None:
        numctx = {m: {"num_ctx": c.num_ctx} for m, c in getattr(sn, "_fixed", {}).items()}
    return {
        "versiones": {**_versions(app), "ollama": await _ollama(app)},
        "modelos": _models(base),
        "contexto": {"num_ctx_por_modelo": numctx, "kv_cache": kv},
        "errores": _errors(),
        "migraciones": {"solo_lectura": getattr(app.state, "read_only_reason", None) or False},
        "disco": _disk(base),
        "red": _net(),
    }


async def preview(app) -> dict:
    data = await collect(app)
    secciones = []
    for nombre, valor in data.items():
        txt = json.dumps(valor, ensure_ascii=False, indent=1)
        secciones.append({"name": nombre, "items": len(valor) if hasattr(valor, "__len__") else 1,
                          "sample": sanitize(txt)[:600]})
    return {"sections": secciones, "never_included": NEVER}


async def build_zip(app) -> bytes:
    data = await collect(app)
    errores = data.pop("errores")
    red = data.pop("red")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("informe.json", sanitize(json.dumps({"creado": time.strftime("%Y-%m-%d %H:%M:%S"), **data},
                                                       ensure_ascii=False, indent=1)))
        z.writestr("errores-recientes.txt", "\n".join(errores) or "(sin errores recientes en esta sesión)")
        z.writestr("red.json", json.dumps(red, ensure_ascii=False, indent=1))
        z.writestr("LEEME.txt", "Informe de soporte de Andromeda.\nNo contiene: " + ", ".join(NEVER) +
                                ".\nLas rutas de tu usuario aparecen como «~». Revísalo antes de enviarlo.\n")
    return buf.getvalue()
