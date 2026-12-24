"""core/backend_profiles.py — perfiles DECLARATIVOS de backend y modelo (AD4 BE-01): datos, no código.

Un perfil de backend: id, tipo (`ollama` | `openai_compat`), URL, y por modelo (patrón fnmatch) plantilla, etiquetas de razonamiento,
parámetros y límites, más `model_map` (nombre del modelo en ese backend). Reglas:
  · `ollama` existe siempre y es el único activo por defecto.
  · Un perfil nuevo se guarda SIEMPRE desactivado; solo `activate()` lo activa y exige la sonda de turno confirmada (BE-02, G-04).
  · Un servidor que no es loopback exige `allow_remote: true` explícito (los mensajes saldrían del equipo).
  · La clave de API nunca se guarda: `api_key_env` es el NOMBRE de una variable de entorno.
Persistencia: `backend_profiles.json` en la carpeta de datos. Reversión: `remove(id)` o borrar el fichero.
"""
from __future__ import annotations

import fnmatch
import json
import os
import re
import threading
from dataclasses import asdict, dataclass, field
from pathlib import Path
from urllib.parse import urlparse

from app.providers import backend_caps
from app.providers.backend_iface import is_loopback

KINDS = ("ollama", "openai_compat")
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
_ENV_RE = re.compile(r"^[A-Z_][A-Z0-9_]{0,63}$")
_LOCK = threading.RLock()


@dataclass
class BackendProfile:
    id: str
    kind: str
    base_url: str
    label: str = ""
    enabled: bool = False
    experimental: bool = True
    allow_remote: bool = False
    api_key_env: str | None = None
    model_map: dict = field(default_factory=dict)       # nombre del modelo en Andromeda → nombre en este backend
    models: dict = field(default_factory=dict)          # patrón → {"template": str, "reasoning_tags": [abre, cierra], "params": {}, "limits": {}}


def _path() -> Path:
    from app.platform_support import paths
    return paths.data_dir() / "backend_profiles.json"


def ollama_default() -> BackendProfile:
    from app.ollama_resolver import ollama_url                       # B5: la URL por defecto sale de un solo sitio
    url = os.environ.get("ANDROMEDA_OLLAMA_BASE_URL") or os.environ.get("OLLAMA_HOST") or ollama_url()
    if not url.startswith("http"):
        url = "http://" + url
    return BackendProfile("ollama", "ollama", url, "Ollama (por defecto)", enabled=True, experimental=False, allow_remote=True)


def _read() -> dict:
    try:
        d = json.loads(_path().read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except Exception:                                    # noqa: BLE001
        return {}


def _write(d: dict) -> None:
    p = _path()
    p.parent.mkdir(parents=True, exist_ok=True)
    from app.platform_support.fsutil import atomic_write_json
    atomic_write_json(p, d, ensure_ascii=False, indent=1, sort_keys=True)


def validate(raw: dict) -> tuple[BackendProfile | None, str | None]:
    """(perfil, None) o (None, motivo). Lo recibido es no confiable: solo se copian campos conocidos y tipados."""
    if not isinstance(raw, dict):
        return None, "perfil no válido"
    pid, kind, url = str(raw.get("id") or ""), str(raw.get("kind") or ""), str(raw.get("base_url") or "").strip()
    if not _ID_RE.match(pid):
        return None, "id no válido (a-z, 0-9, _ y -, máx. 32)"
    if pid == "ollama":
        return None, "«ollama» está reservado"
    if kind not in KINDS:
        return None, f"tipo no admitido (usa {', '.join(KINDS)})"
    u = urlparse(url)
    if u.scheme not in ("http", "https") or not u.hostname or u.username or u.password or u.query or u.fragment:
        return None, "URL no válida (http/https, sin credenciales ni parámetros)"
    allow = bool(raw.get("allow_remote"))
    if not is_loopback(url) and not allow:
        return None, "servidor no local: exige allow_remote=true (los mensajes saldrían de este equipo)"
    env = raw.get("api_key_env")
    if env is not None and not (isinstance(env, str) and _ENV_RE.match(env)):
        return None, "api_key_env debe ser el NOMBRE de una variable de entorno, no la clave"
    mm = {str(k)[:120]: str(v)[:120] for k, v in (raw.get("model_map") or {}).items()} if isinstance(raw.get("model_map"), dict) else {}
    models = {}
    for pat, d in (raw.get("models") or {}).items() if isinstance(raw.get("models"), dict) else []:
        if isinstance(d, dict):
            tags = d.get("reasoning_tags")
            models[str(pat)[:120]] = {"template": str(d["template"])[:4000] if d.get("template") else None,
                                      "reasoning_tags": [str(x)[:40] for x in tags[:2]] if isinstance(tags, list) and len(tags) == 2 else None,
                                      "params": d.get("params") if isinstance(d.get("params"), dict) else {},
                                      "limits": d.get("limits") if isinstance(d.get("limits"), dict) else {}}
    return BackendProfile(pid, kind, url.rstrip("/"), str(raw.get("label") or pid)[:60], enabled=False, experimental=True,
                          allow_remote=allow, api_key_env=env, model_map=mm, models=models), None


def load_all() -> dict[str, BackendProfile]:
    out = {"ollama": ollama_default()}
    with _LOCK:
        for raw in (_read().get("profiles") or []):
            p, _err = validate(raw)
            if p:
                p.enabled = bool(raw.get("enabled"))          # `enabled` solo lo escribe activate()
                out[p.id] = p
    return out


def get(backend_id: str) -> BackendProfile | None:
    return load_all().get(backend_id)


def save_profile(raw: dict) -> tuple[BackendProfile | None, str | None]:
    """Añade o sustituye un perfil NO activo. Activarlo exige sondas (`activate`)."""
    p, err = validate(raw)
    if err:
        return None, err
    with _LOCK:
        d = _read()
        d["profiles"] = [x for x in (d.get("profiles") or []) if x.get("id") != p.id] + [asdict(p)]
        _write(d)
        backend_caps.forget(p.id)                              # otro servidor bajo el mismo id: las sondas anteriores no valen
    return p, None


def remove(backend_id: str) -> bool:
    if backend_id == "ollama":
        return False
    with _LOCK:
        d = _read()
        n = len(d.get("profiles") or [])
        d["profiles"] = [x for x in (d.get("profiles") or []) if x.get("id") != backend_id]
        d["chain"] = [x for x in (d.get("chain") or []) if x != backend_id]
        _write(d)
    backend_caps.forget(backend_id)
    return len(d["profiles"]) < n


def backend_model(p: BackendProfile, model: str) -> str:
    return p.model_map.get(model, model)


def is_active(p: BackendProfile, model: str) -> tuple[bool, str | None]:
    """¿Se puede usar este backend para este modelo? Ollama sí si está activo; los demás, solo con la sonda de turno confirmada."""
    if not p.enabled:
        return False, "desactivado"
    if p.kind == "ollama":
        return True, None
    c = backend_caps.get_capability(p.id, backend_model(p, model), "turn")
    return (True, None) if c["available"] else (False, f"sin sondas confirmadas ({c['reason'] or 'turno no verificado'})")


def activate(backend_id: str, model: str) -> tuple[bool, str | None]:
    """Activa un backend solo si las sondas guardadas para ese modelo confirman el turno básico."""
    p = get(backend_id)
    if p is None:
        return False, "backend desconocido"
    if p.kind != "ollama":
        c = backend_caps.get_capability(p.id, backend_model(p, model), "turn")
        if not c["available"]:
            return False, f"no se activa sin sondas: {c['reason'] or 'turno no verificado'}"
    with _LOCK:
        d = _read()
        for x in d.get("profiles") or []:
            if x.get("id") == backend_id:
                x["enabled"] = True
        _write(d)
    return True, None


def deactivate(backend_id: str) -> bool:
    with _LOCK:
        d = _read()
        hit = False
        for x in d.get("profiles") or []:
            if x.get("id") == backend_id:
                x["enabled"], hit = False, True
        if hit:
            _write(d)
    return hit


def get_chain_order() -> list[str]:
    order = [str(x) for x in (_read().get("chain") or [])]
    return order if order and order[0] == "ollama" or not order else ["ollama"] + [x for x in order if x != "ollama"]


def set_chain_order(ids: list[str]) -> tuple[bool, str | None]:
    known = load_all()
    if not ids or any(i not in known for i in ids):
        return False, "cadena vacía o con backends desconocidos"
    if len(set(ids)) != len(ids):
        return False, "backends repetidos"
    with _LOCK:
        d = _read()
        d["chain"] = ids
        _write(d)
    return True, None


def resolve_model_profile(p: BackendProfile, model: str) -> dict:
    """Perfil declarativo del modelo: coincidencia exacta; si no, el primer patrón fnmatch (orden alfabético, determinista)."""
    name = backend_model(p, model)
    if name in p.models:
        return dict(p.models[name])
    for pat in sorted(p.models):
        if fnmatch.fnmatch(name, pat):
            return dict(p.models[pat])
    return {}
