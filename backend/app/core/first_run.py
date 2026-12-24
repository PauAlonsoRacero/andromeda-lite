"""BOOT-02 — ¿mostrar la Bienvenida? Fuente de verdad: `first_run.json` en la carpeta de datos, escrito por Python con
escritura atómica. Solo biblioteca estándar: desktop.py lo carga por ruta antes que el paquete `app` (como paths.py).

Escenarios:
  1. Instalación nueva (no hay estado previo)                       → se muestra.
  2. Actualización (hay datos de una versión anterior)               → se muestra una vez (`SCENE`): también cuando la escena
                                                                       cambia o cuando una versión anterior la cortó a medias.
  3. Ya vista                                                        → no se muestra.
  4. Cierre prematuro (se mostró y no terminó ni se saltó)           → se vuelve a mostrar (solo `mark_seen` la da por vista).
  Archivo corrupto → como instalación nueva, sin fallar. Controles: ANDROMEDA_WELCOME=force|skip y `request_replay()`.
No usa localStorage ni el backend como fuente de verdad.
"""
from __future__ import annotations

import json
import os
import tempfile
import time
from pathlib import Path

FILE = "first_run.json"
VERSION = 1
SCENE = 2                        # sube cuando la Bienvenida deba verse otra vez; las vistas con una escena anterior no cuentan
# Lo que el arranque crea antes de decidir (no cuenta como «estado previo» del usuario)
_IGNORAR = {FILE, "andromeda.log", "andromeda.log.1", "backend.port", "desktop.lock", ".lock", "logs", "tmp", "cache", ".andromeda-owner.json", ".andromeda-owner.lock"}


def _path(data_dir: Path | str) -> Path:
    return Path(data_dir) / FILE


def _write(data_dir: Path | str, rec: dict) -> None:
    p = _path(data_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".first_run.", dir=str(p.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(rec, f, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, p)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def read(data_dir: Path | str) -> dict | None:
    """El registro, o None si no existe o está corrupto (no lanza)."""
    try:
        d = json.loads(_path(data_dir).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) and d.get("version") == VERSION else None
    except (OSError, ValueError):
        return None


def has_prior_state(data_dir: Path | str) -> bool:
    try:
        return any(x.name not in _IGNORAR and not x.name.startswith(".first_run.") for x in Path(data_dir).iterdir())
    except OSError:
        return False


def decide(data_dir: Path | str, *, env: dict | None = None, app_version: str = "") -> dict:
    """{"show": bool, "reason": str}. Puede escribir el registro de una actualización (para no recalcularlo)."""
    env = os.environ if env is None else env
    ctl = str(env.get("ANDROMEDA_WELCOME", "")).lower()
    if ctl == "force":
        return {"show": True, "reason": "forced"}
    if ctl == "skip":
        return {"show": False, "reason": "skipped_by_env"}
    existia = _path(data_dir).exists()
    rec = read(data_dir)
    if rec is not None:
        if rec.get("replay"):
            return {"show": True, "reason": "replay"}
        if rec.get("welcome_seen") and rec.get("scene") == SCENE:
            return {"show": False, "reason": "seen"}
        if rec.get("scene") != SCENE:                                      # registro de una versión anterior
            return {"show": True, "reason": "upgrade"}
        return {"show": True, "reason": "not_finished"}                   # se mostró y se cerró antes de terminar
    if existia:                                                            # corrupto → instalación nueva
        return {"show": True, "reason": "corrupt"}
    if has_prior_state(data_dir):
        try:
            _write(data_dir, {"version": VERSION, "install": "upgrade", "welcome_seen": False, "replay": False,
                              "app_version": app_version, "at": time.time()})
        except OSError:
            pass
        return {"show": True, "reason": "upgrade"}
    return {"show": True, "reason": "new"}


def mark_started(data_dir: Path | str, app_version: str = "") -> None:
    """Se va a mostrar: queda constancia, pero NO como vista (un cierre a mitad la repetirá)."""
    rec = read(data_dir) or {"version": VERSION, "install": "new"}
    rec.update({"scene": SCENE, "welcome_seen": False, "replay": False, "started_at": time.time(), "app_version": app_version or rec.get("app_version", "")})
    _write(data_dir, rec)


def mark_seen(data_dir: Path | str, app_version: str = "", *, skipped: bool = False) -> None:
    """Terminó o el usuario la saltó: no se vuelve a mostrar."""
    rec = read(data_dir) or {"version": VERSION, "install": "new"}
    rec.update({"scene": SCENE, "welcome_seen": True, "replay": False, "skipped": bool(skipped), "seen_at": time.time(),
                "app_version": app_version or rec.get("app_version", "")})
    _write(data_dir, rec)


def wait_scene(evaluate, limit: float, hidden_max: float = 600.0) -> str:
    """Espera a la escena: "done", "skipped", "" (pasó `limit` a la vista) o "unseen" (la ventana no llegó a verse: pantalla
    bloqueada o tapada). El rato que no se ve no gasta `limit`; `evaluate` ejecuta JavaScript en la ventana."""
    seen = hidden = 0.0
    last = time.monotonic()
    while seen < limit and hidden < hidden_max:
        try:
            res = evaluate("window.__welcome || (window.__welcomeHidden && __welcomeHidden() ? 'hidden' : '')") or ""
        except Exception:                                                  # noqa: BLE001 — la ventana aún no responde
            res = ""
        if res in ("done", "skipped"):
            return res
        time.sleep(0.15)
        step, last = time.monotonic() - last, time.monotonic()
        if res == "hidden":
            hidden += step
        else:
            seen += step
    return "" if seen >= limit else "unseen"


def request_replay(data_dir: Path | str) -> None:
    """Desde Acerca de: la Bienvenida se verá en el próximo arranque."""
    rec = read(data_dir) or {"version": VERSION, "install": "new", "welcome_seen": True}
    rec["replay"] = True
    _write(data_dir, rec)
