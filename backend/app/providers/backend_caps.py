"""core/backend_caps.py — tabla de capacidades DECLARADAS por backend y modelo (AD4 BE-02).

Contrato que leen otras funciones (DC-02, PDF-01…):
  get_capability(backend_id, model, name) -> {"available": bool, "checked_at": str, "backend_version": str, "reason": str|None}
  logprobs_supported(backend_id, model) -> bool

Reglas (G-04): una capacidad solo es «available» si una sonda (core/backend_probes.py) la confirmó; sin sonda guardada es False
con motivo «sin sonda». Una capacidad declarada por el servidor (p. ej. /api/show) que falla la sonda se guarda como no disponible.
Las lecturas NUNCA lanzan. El fichero vive en la carpeta de datos (`backend_caps.json`); borrarlo = volver a «sin sondas».
"""
from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from pathlib import Path

CAP_NAMES = ("turn", "streaming", "tools", "structured", "logprobs", "interrupt", "context", "prefix_reuse", "reasoning_control")
MAX_AGE_DAYS = 30
_LOCK = threading.RLock()


def table_path() -> Path:
    from app.platform_support import paths
    return paths.data_dir() / "backend_caps.json"


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _key(backend_id: str, model: str) -> str:
    return f"{backend_id}|{model}"


def _load() -> dict:
    try:
        d = json.loads(table_path().read_text(encoding="utf-8"))
        return d if isinstance(d, dict) and isinstance(d.get("entries"), dict) else {"version": 1, "entries": {}}
    except Exception:                                    # noqa: BLE001 — ausente o corrupto = sin sondas
        return {"version": 1, "entries": {}}


def _save(d: dict) -> None:
    p = table_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    from app.platform_support.fsutil import atomic_write_json
    atomic_write_json(p, d, ensure_ascii=False, indent=1, sort_keys=True)


def _absent(reason: str = "sin sonda") -> dict:
    return {"available": False, "checked_at": "", "backend_version": "", "reason": reason}


def get_capability(backend_id: str, model: str, name: str) -> dict:
    """Capacidad confirmada por sonda. Sin sonda, o ante cualquier error de lectura: available False (nunca lanza)."""
    try:
        with _LOCK:
            e = _load()["entries"].get(_key(str(backend_id), str(model)))
        if not e:
            return _absent()
        c = (e.get("caps") or {}).get(name)
        if not isinstance(c, dict):
            return _absent("capacidad no sondeada")
        return {"available": bool(c.get("available")),
                "checked_at": str(e.get("checked_at") or ""), "backend_version": str(e.get("backend_version") or ""),
                "reason": c.get("reason")}
    except Exception:                                    # noqa: BLE001
        return _absent("tabla ilegible")


def logprobs_supported(backend_id: str, model: str) -> bool:
    """¿Devolvió la sonda probabilidades por token con las etiquetas pedidas? False por defecto. Nunca lanza."""
    try:
        return bool(get_capability(backend_id, model, "logprobs")["available"])
    except Exception:                                    # noqa: BLE001
        return False


def reconcile(declared: set[str] | list[str], probed: dict[str, dict]) -> dict[str, dict]:
    """Capacidad declarada (el servidor dice que la tiene) + sonda fallida ⇒ no disponible, con motivo explícito.
    Cada resultado: {available, reason, declared, detail}. Sin declarar y sin sonda positiva ⇒ no disponible."""
    decl = {str(x) for x in declared or []}
    out: dict[str, dict] = {}
    for name, r in probed.items():
        ok = bool(r.get("available"))
        reason = r.get("reason")
        if not ok and name in decl:
            reason = f"declarada por el servidor pero la sonda falla: {reason or 'sin detalle'}"
        out[name] = {"available": ok, "reason": None if ok else (reason or "la sonda no la confirma"),
                     "declared": name in decl, "detail": r.get("detail") or {}}
    return out


def save_result(backend_id: str, model: str, backend_version: str, caps: dict[str, dict], *, checked_at: str | None = None) -> dict:
    """Guarda el resultado de la batería (sustituye la entrada anterior del par backend|modelo)."""
    entry = {"checked_at": checked_at or now_iso(), "backend_version": str(backend_version or "unknown"), "caps": caps}
    with _LOCK:
        d = _load()
        d["entries"][_key(backend_id, model)] = entry
        _save(d)
    return entry


def entry(backend_id: str, model: str) -> dict | None:
    with _LOCK:
        return _load()["entries"].get(_key(str(backend_id), str(model)))


def entries(backend_id: str | None = None) -> dict[str, dict]:
    with _LOCK:
        e = _load()["entries"]
    return {k: v for k, v in e.items() if backend_id is None or k.split("|", 1)[0] == backend_id}


def needs_reprobe(backend_id: str, model: str, current_version: str | None, *, now: datetime | None = None) -> str | None:
    """Motivo para repetir las sondas (None = vigentes): sin sonda, versión del backend distinta o resultado de más de 30 días."""
    e = entry(backend_id, model)
    if not e:
        return "sin sonda guardada"
    if str(current_version or "unknown") != str(e.get("backend_version") or "unknown"):
        return f"el backend cambió de versión ({e.get('backend_version')} → {current_version or 'unknown'})"
    try:
        t = datetime.fromisoformat(e["checked_at"])
        if ((now or datetime.now(timezone.utc)) - t).days >= MAX_AGE_DAYS:
            return f"sondas de hace {MAX_AGE_DAYS}+ días"
    except Exception:                                    # noqa: BLE001
        return "fecha de sonda ilegible"
    return None


def forget(backend_id: str, model: str | None = None) -> int:
    """Reversión: borra las sondas (y las observaciones en uso) de un modelo o de todo el backend."""
    with _LOCK:
        d = _load()
        ks = [k for k in d["entries"] if k.split("|", 1)[0] == backend_id and (model is None or k == _key(backend_id, model))]
        for k in ks:
            d["entries"].pop(k)
        obs = d.get("observed") if isinstance(d.get("observed"), dict) else {}
        ko = [k for k in obs if k.split("|", 1)[0] == backend_id and (model is None or k == _key(backend_id, model))]
        for k in ko:
            obs.pop(k)
        if ks or ko:
            _save(d)
    return len(ks)


# ── Observaciones en uso real (hallazgo de las pruebas reales, 08/12/2026) ───────────────────────────────────────────────────
# Una sonda cuesta una batería entera; en cambio el propio runtime avisa cuando algo no se admite (p. ej. Ollama responde
# «HTTP 400: … does not support tools» a phi3.5). Esa respuesta se recuerda aquí, aparte de las sondas (una sonda nueva NO la borra:
# `save_result` conserva la sección `observed`), para no repetir la petición fallida en cada tarea. `effective()` solo ROMPE a la
# baja: una capacidad que el servidor declara y el runtime o la sonda desmienten deja de contar; nunca se «sube» una no declarada.
def observe(backend_id: str, model: str, name: str, available: bool, reason: str = "") -> dict:
    """Guarda lo que el runtime demostró en uso real. Nunca lanza (medir no debe romper la tarea)."""
    rec = {"available": bool(available), "reason": str(reason or "")[:200], "observed_at": now_iso()}
    try:
        with _LOCK:
            d = _load()
            obs = d.get("observed") if isinstance(d.get("observed"), dict) else {}
            d["observed"] = obs
            obs.setdefault(_key(str(backend_id), str(model)), {})[str(name)] = rec
            _save(d)
    except Exception:                                    # noqa: BLE001
        pass
    return rec


def observed(backend_id: str, model: str, name: str) -> dict | None:
    try:
        with _LOCK:
            d = _load()
        o = (d.get("observed") or {}).get(_key(str(backend_id), str(model)), {}).get(name)
        return o if isinstance(o, dict) else None
    except Exception:                                    # noqa: BLE001
        return None


def effective(declared: bool, backend_id: str, model: str, name: str) -> tuple[bool, str | None]:
    """(¿vale la capacidad?, motivo si se degradó). `declared` = lo que dice el servidor. Solo degrada: declarada + (observación o
    sonda) negativa ⇒ False. Gana lo más reciente entre la sonda y la observación. Nunca lanza."""
    if not declared:
        return False, None
    try:
        o = observed(backend_id, model, name)
        e = entry(backend_id, model)
        c = ((e or {}).get("caps") or {}).get(name)
        probe = c if isinstance(c, dict) else None
        cand = []
        if o is not None:
            cand.append((str(o.get("observed_at") or ""), bool(o.get("available")), "el runtime lo rechazó en uso real: " + str(o.get("reason") or "sin detalle")))
        if probe is not None:
            cand.append((str((e or {}).get("checked_at") or ""), bool(probe.get("available")),
                         "declarada por el servidor pero la sonda falla: " + str(probe.get("reason") or "sin detalle")))
        if not cand:
            return True, None
        _, ok, why = max(cand, key=lambda t: t[0])
        return (True, None) if ok else (False, why)
    except Exception:                                    # noqa: BLE001
        return True, None
