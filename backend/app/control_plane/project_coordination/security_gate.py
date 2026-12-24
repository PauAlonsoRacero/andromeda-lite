"""core/coordinator/security_gate.py — PMN-013: reevaluar la política VIGENTE antes de cada acción si la seguridad cambió.

`PermissionEngine` recibe su política al arrancar el turno. Si policies.json/trust.json cambian mientras el worker vive, las acciones
aún no ejecutadas deben juzgarse con la política NUEVA (un cambio más restrictivo se aplica también a lo pendiente). `guard` envuelve
`engine.decide`: si la huella de seguridad difiere, relee la política y descarta las concesiones «en esta sesión»; si no puede releerla,
DENIEGA (falla cerrado). No relaja nada: solo sustituye la política por la vigente.
"""
from __future__ import annotations

from pathlib import Path

from app.workspace import instructions as ins


def guard(engine, data_dir, root, *, loader=None):
    """Instala el envoltorio una sola vez. Devuelve el mismo `engine`. `engine.security_reloads` cuenta las relecturas."""
    if getattr(engine, "_security_guarded", False):
        return engine
    dd = Path(data_dir)
    state = {"fp": ins.security_fingerprint(dd)}
    orig = engine.decide
    engine.security_reloads = 0

    def _load():
        if loader is not None:
            return loader()
        from app.agent.policy import PolicyStore
        return PolicyStore(dd / "policies.json").get(root)

    def decide(name, args):
        now = ins.security_fingerprint(dd)
        if now != state["fp"]:
            try:
                engine.policy = _load()
            except Exception:                                             # noqa: BLE001 — no se puede releer: nunca seguir con la vieja a ciegas
                from app.agent.permissions import Decision
                return Decision("deny", "la política de seguridad cambió y no se pudo releer: acción denegada (falla cerrado)")
            state["fp"] = now
            engine.security_reloads += 1
            getattr(engine, "session_grants", set()).clear()              # lo permitido «en esta sesión» se vuelve a preguntar
        return orig(name, args)

    engine.decide = decide
    engine._security_guarded = True
    return engine


def record_run_snapshot(run_store, run_id: str, project_id: str, *, mode: str = "agent", client_instructions=None, user_instructions: str = "",
                        snapshot_fn=None) -> dict | None:
    """Al arrancar una tarea: guarda en el run el hash del snapshot de contexto con el que arrancó. Nunca rompe la tarea."""
    if run_store is None or not project_id:
        return None
    try:
        if snapshot_fn is None:
            from app.harness import instruction_context as ic
            snap = ic.snapshot_for_run(project_id, mode=mode, user_instructions=user_instructions, client_instructions=client_instructions)
        else:
            snap = snapshot_fn(project_id)
        run_store.note_context(run_id, snap)
        return snap
    except Exception:                                                     # noqa: BLE001 — sin snapshot solo se pierde la trazabilidad
        return None
