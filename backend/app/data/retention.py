"""core/retention.py — política de retención validada, consentimiento de trazas caducable y purga idempotente (RET-01..04).

Valores iniciales = maestro ver4.2 §10.1 (política de producto, no conclusión legal): papelera 30 d; contenido de trazas opt-in
máximo 7 d; auditoría sin contenido 365 d; invitado 30 d; backups 35 d; registro de memoria (deshacer) 30 d.

  · RET-01: `RetentionPolicy.from_dict` rechaza claves desconocidas, tipos no enteros (también bool) y valores fuera de rango;
    `save_policy` valida ANTES de escribir (atómico) y deja una entrada en la cadena de auditoría con las claves cambiadas
    (nunca contenido). Un archivo ilegible o inválido NO relaja nada: se usan los valores por defecto.
  · RET-03: `run_purge` ejecuta tareas idempotentes (cada una devuelve cuántos elementos retiró): repetirla devuelve ceros.
    La evidencia son contadores y nombres de tarea; si una tarea falla se anota solo el tipo de excepción.
  · RET-04: el consentimiento de «guardar contenido en trazas» lleva fecha; al cumplirse `trace_content_days` deja de permitirse
    guardar contenido nuevo (y la purga apaga el flag). Sin fecha → cerrado (no hay contenido).
Los tombstones de borrado viven en cada almacén (memoria: ids y huellas de texto; vectores: por proyecto); aquí no se copia contenido.
"""
from __future__ import annotations

import json
import os
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, fields
from pathlib import Path

POLICY_FILE = "retention.json"
AUDIT_FILE = "retention_audit.jsonl"
TRACE_FLAG = "andromeda_trace_content"
TRACE_SINCE = "andromeda_trace_content_since"

# (mínimo, máximo) en días. trace_content_days=0 desactiva por completo el contenido en trazas.
LIMITS: dict[str, tuple[int, int]] = {
    "trash_days": (1, 365),
    "trace_content_days": (0, 7),
    "audit_days": (30, 3650),
    "guest_days": (1, 90),
    "backup_days": (1, 365),
    "memory_log_days": (1, 90),
}


class RetentionError(ValueError):
    pass


@dataclass(frozen=True)
class RetentionPolicy:
    trash_days: int = 30
    trace_content_days: int = 7
    audit_days: int = 365
    guest_days: int = 30
    backup_days: int = 35
    memory_log_days: int = 30

    def __post_init__(self) -> None:
        for f in fields(self):
            v = getattr(self, f.name)
            lo, hi = LIMITS[f.name]
            if isinstance(v, bool) or not isinstance(v, int):
                raise RetentionError(f"{f.name}: se esperaba un número entero de días")
            if not lo <= v <= hi:
                raise RetentionError(f"{f.name}: debe estar entre {lo} y {hi} días")

    @classmethod
    def from_dict(cls, d: object) -> RetentionPolicy:
        if not isinstance(d, dict):
            raise RetentionError("la política debe ser un objeto")
        desconocidas = sorted(str(k)[:40] for k in set(d) - set(LIMITS))
        if desconocidas:
            raise RetentionError("claves desconocidas: " + ", ".join(desconocidas))
        return cls(**d)

    def to_dict(self) -> dict:
        return asdict(self)


def data_dir() -> Path:
    base = os.environ.get("ANDROMEDA_DATA_DIR")
    if base:
        return Path(base)
    db = os.environ.get("ANDROMEDA_MEMORY_DB_PATH")
    return Path(db).parent if db else Path("data")


def load_policy(base: Path | str | None = None) -> RetentionPolicy:
    """Política guardada o la de por defecto. Ilegible o inválida → por defecto (nunca más permisiva que ella)."""
    p = Path(base or data_dir()) / POLICY_FILE
    try:
        return RetentionPolicy.from_dict(json.loads(p.read_text(encoding="utf-8")))
    except (OSError, ValueError):                               # RetentionError es ValueError
        return RetentionPolicy()


def save_policy(changes: dict, base: Path | str | None = None, *, actor: str = "user") -> RetentionPolicy:
    """Valida `changes` sobre la política actual; si es válida la guarda (atómico) y la audita. Si no, lanza y no toca nada."""
    from app.platform_support.audit import AuditLog
    from app.platform_support.fsutil import atomic_write_json
    if not isinstance(changes, dict):
        raise RetentionError("la política debe ser un objeto")
    base = Path(base or data_dir())
    antes = load_policy(base)
    nueva = RetentionPolicy.from_dict({**antes.to_dict(), **changes})
    cambiadas = sorted(k for k, v in nueva.to_dict().items() if v != getattr(antes, k))
    atomic_write_json(base / POLICY_FILE, nueva.to_dict())
    AuditLog(base, AUDIT_FILE).record("retention", "policy_change", {"changed": cambiadas}, 0, True, 0,
                                      changed=cambiadas, actor=str(actor)[:20], after={k: getattr(nueva, k) for k in cambiadas})
    return nueva


# ── RET-04: consentimiento de trazas caducable ──────────────────────────────
def _on(v: object) -> bool:
    return v is True or (isinstance(v, str) and v.lower() in ("true", "1", "yes", "on"))


def stamp_consent(state: dict, key: str, value: object, now: float | None = None) -> dict:
    """Mantiene la fecha de consentimiento junto al flag en el estado de UI: se fija al encender y se quita al apagar."""
    if key != TRACE_FLAG:
        return state
    if _on(value):
        state[TRACE_SINCE] = int(time.time() if now is None else now)
    else:
        state.pop(TRACE_SINCE, None)
    return state


def trace_content_allowed(state: dict, policy: RetentionPolicy | None = None, now: float | None = None) -> tuple[bool, str]:
    """(permitido, motivo). Cerrado por defecto: sin flag, sin fecha válida, caducado o con política 0 → no hay contenido."""
    pol = policy or RetentionPolicy()
    if not _on(state.get(TRACE_FLAG)):
        return False, "apagado"
    if pol.trace_content_days <= 0:
        return False, "politica_sin_contenido"
    desde = state.get(TRACE_SINCE)
    if isinstance(desde, bool) or not isinstance(desde, (int, float)):
        return False, "sin_fecha_de_consentimiento"
    ahora = time.time() if now is None else now
    if desde > ahora + 300:                                     # fecha futura: manipulada o reloj roto → cerrado
        return False, "fecha_invalida"
    if ahora - desde >= pol.trace_content_days * 86400:
        return False, "caducado"
    return True, "vigente"


def expire_trace_consent(state_path: Path | str, policy: RetentionPolicy | None = None, now: float | None = None) -> int:
    """Si el consentimiento caducó (o no tiene fecha) apaga el flag en el estado de UI. Idempotente. Devuelve 1 si cambió algo."""
    from app.platform_support.fsutil import atomic_write_json, locked
    p = Path(state_path)
    with locked(p):
        try:
            st = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return 0
        if not isinstance(st, dict) or not _on(st.get(TRACE_FLAG)):
            return 0
        if trace_content_allowed(st, policy, now)[0]:
            return 0
        st[TRACE_FLAG] = False
        st.pop(TRACE_SINCE, None)
        atomic_write_json(p, st, indent=2, ensure_ascii=False)
        return 1


# ── RET-03: purga idempotente ───────────────────────────────────────────────
def run_purge(policy: RetentionPolicy, tasks: dict[str, Callable[[RetentionPolicy], int]], base: Path | str | None = None) -> dict:
    """Ejecuta cada tarea (idempotente, devuelve cuántos retiró). Una que falla no impide las demás.
    Deja una entrada de auditoría con contadores (sin contenido) y devuelve el mismo informe."""
    from app.platform_support.audit import AuditLog
    informe: dict = {"purged": {}, "errors": []}
    for nombre, tarea in tasks.items():
        try:
            informe["purged"][nombre] = int(tarea(policy) or 0)
        except Exception as exc:                                # noqa: BLE001 — solo el tipo: el mensaje podría llevar contenido
            informe["errors"].append({"task": nombre, "error": type(exc).__name__})
    informe["total"] = sum(informe["purged"].values())
    try:
        AuditLog(Path(base or data_dir()), AUDIT_FILE).record("retention", "purge", {"tasks": sorted(tasks)}, 0, not informe["errors"], 0,
                                                              purged=informe["purged"], errors=[e["task"] for e in informe["errors"]])
    except OSError:
        informe["audit"] = "no_escrita"
    return informe


def default_tasks(*, memory_store=None, run_store=None, version_store=None, ui_state_path: Path | str | None = None) -> dict:
    """Tareas de purga para los almacenes disponibles (los que no se pasan se omiten)."""
    t: dict[str, Callable[[RetentionPolicy], int]] = {}
    if memory_store is not None:
        t["memory_log"] = lambda p: memory_store.expire_log(days=p.memory_log_days)
    if run_store is not None:
        t["runs"] = lambda p: run_store.enforce_retention()
    if version_store is not None:
        t["trash"] = lambda p: int((version_store.gc(days=p.trash_days) or {}).get("objects_removed", 0))
    if ui_state_path is not None:
        t["trace_consent"] = lambda p: expire_trace_consent(ui_state_path, p)
    return t
