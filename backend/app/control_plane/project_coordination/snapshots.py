"""core/coordinator/snapshots.py — PMN-013: snapshots de contexto por tarea, mensajes de actualización y revocación por seguridad.

  · Cada tarea guarda al aceptarse el snapshot (`instruction_context.snapshot_for_run`: versiones y HUELLAS, sin texto). Un cambio
    posterior de instrucciones/notas NO reescribe el contexto de una tarea viva: se ve como `context_delta` y se aplica con una
    actualización EXPLÍCITA, en un punto seguro del hilo, con diff por secciones (qué capa cambió, sin copiar el texto).
  · Un cambio de SEGURIDAD (políticas/confianza) revoca al instante las acciones futuras: la política de la tarea pasa a la nueva
    huella (⇒ las aprobaciones ligadas a la anterior dejan de valer: `TaskRepository.approval` → None) y las aprobaciones sin consumir
    del run se invalidan. Cambiar el payload de una acción ya cambiaba su huella (RunStore/TaskRepository): se caracteriza en tests.
  · El resumen de retorno lleva resultado, evidencia, límites y artefactos, NUNCA el transcript ni el razonamiento; su texto es dato
    no confiable: no se promueve a instrucción.
"""
from __future__ import annotations

from app.workspace import instructions as ins
from app.agent.mas_plan import HUMAN_CHANNELS
from app.control_plane.project_coordination.coordinator import CoordinatorError, NotHuman, compact_snapshot

PRIVATE_KEYS = {"thinking", "reasoning", "chain_of_thought", "scratchpad"}


def _key(s: dict) -> tuple:
    return (s.get("layer"), s.get("source"))


def diff_snapshots(old: dict | None, new: dict) -> dict:
    old = old or {}
    a = {_key(s): s for s in old.get("sections", []) if s.get("included")}
    b = {_key(s): s for s in new.get("sections", []) if s.get("included")}
    changed = [{"layer": k[0], "source": k[1], "before": a[k].get("sha"), "after": b[k].get("sha")} for k in b if k in a and a[k].get("sha") != b[k].get("sha")]
    added = [{"layer": k[0], "source": k[1]} for k in b if k not in a]
    removed = [{"layer": k[0], "source": k[1]} for k in a if k not in b]
    return {"changed": changed, "added": added, "removed": removed,
            "security_changed": (old.get("security_fingerprint") or "") != (new.get("security_fingerprint") or ""),
            "same": old.get("hash") == new.get("hash")}


def context_delta(co, task_id: str) -> dict:
    t = co.store.task_get(task_id)
    if t is None or t["state"] != "active":
        raise CoordinatorError("tarea no activa")
    cur = compact_snapshot(co.snapshot_fn(t["project_id"]))
    d = diff_snapshots(t["snapshot"], cur)
    return {"task_id": task_id, "stale": not d["same"], "diff": d, "stored_hash": (t["snapshot"] or {}).get("hash"), "current_hash": cur["hash"],
            "note": "Una tarea viva conserva su snapshot; los cambios aplican a las tareas nuevas o con una actualización explícita."}


def safe_point(co, task_id: str, *, at_boundary: bool = False) -> tuple[bool, str]:
    """¿Se puede cambiar el contexto del hilo ahora? No con efectos inciertos ni a mitad de un paso activo (salvo que el worker
    declare un límite entre pasos)."""
    st = co.repo.get(task_id)["status"]
    if co.repo.uncertain_effects(task_id):
        return False, "hay efectos con resultado incierto: reconcilia antes"
    if st in ("claimed", "running") and not at_boundary:
        return False, "el hilo está a mitad de un paso: se actualiza entre pasos"
    if st in ("integrated", "cancelled", "failed"):
        return False, f"la tarea está {st}"
    return True, ""


def apply_update(co, task_id: str, *, approved_by: str, via: str, at_boundary: bool = False) -> dict:
    """Actualización explícita (persona + canal de interfaz) en un punto seguro. Guarda el snapshot nuevo, deja un mensaje de actualización
    para el hilo (solo capas y huellas) y, si cambió la seguridad, re-liga la política de la tarea."""
    if approved_by != "human" or via not in HUMAN_CHANNELS:
        raise NotHuman("la actualización de contexto la pide una persona desde la interfaz")
    ok, why = safe_point(co, task_id, at_boundary=at_boundary)
    if not ok:
        return {"applied": False, "reason": why}
    t = co.store.task_get(task_id)
    cur = compact_snapshot(co.snapshot_fn(t["project_id"]))
    d = diff_snapshots(t["snapshot"], cur)
    if d["same"]:
        return {"applied": False, "reason": "sin cambios", "diff": d}
    co.store.task_update(task_id, snapshot=cur)
    if d["security_changed"]:
        co.repo.set_policy_revision(task_id, cur["security_fingerprint"])
    lines = [f"Actualización de contexto: {len(d['changed'])} capas cambiadas, {len(d['added'])} añadidas, {len(d['removed'])} retiradas."]
    lines += [f"- {x['layer']} ({x['source']})" for x in d["changed"] + d["added"]][:20]
    lines.append("Las instrucciones son directrices, no permisos: la autoridad de las herramientas no cambia por este mensaje.")
    msg = "\n".join(lines)
    co.store.message_add(task_id, msg, "context_update")
    return {"applied": True, "diff": d, "message": msg, "hash": cur["hash"]}


def enforce_security(co, task_id: str, *, data_dir=None) -> dict:
    """Si la seguridad vigente difiere de la del snapshot: re-liga la política de la tarea (las aprobaciones viejas dejan de valer) e
    invalida las aprobaciones del run sin consumir. Fail-closed: no concede nada. Idempotente."""
    t = co.store.task_get(task_id)
    if t is None or t["state"] != "active" or not t.get("snapshot"):
        return {"changed": False}
    from pathlib import Path
    dd = Path(data_dir) if data_dir else co.data_dir
    if not ins.security_changed(t["snapshot"], dd):
        return {"changed": False}
    fp = ins.security_fingerprint(dd)
    co.repo.set_policy_revision(task_id, fp)
    snap = {**t["snapshot"], "security_fingerprint": fp}
    co.store.task_update(task_id, snapshot=snap)
    n = 0
    if co.run_store is not None:
        for rid in {x for x in (t.get("job_id"), t.get("run_id")) if x}:
            n += co.run_store.invalidate_approvals(rid, "security_changed")
    return {"changed": True, "policy_revision": fp, "approvals_invalidated": n}


def enforce_project(co, pid: str, *, data_dir=None) -> list[dict]:
    return [{"task_id": t["id"], **enforce_security(co, t["id"], data_dir=data_dir)} for t in co.store.task_list(pid) if t["state"] == "active"]


def return_summary(co, task_id: str) -> dict:
    """Resumen de retorno: resultado (referencia), evidencia (eventos medidos), límites y artefactos. Sin transcript ni razonamiento."""
    t = co.store.task_get(task_id)
    if t is None:
        raise CoordinatorError("tarea desconocida")
    row = co.repo.get(task_id)
    run_id = t.get("job_id") or t.get("run_id")
    events = co.run_store.events(run_id) if (co.run_store is not None and run_id) else []
    tools = [e["payload"] for e in events if e["type"] == "tool.finished"]
    arts = [{k: e["payload"].get(k) for k in ("artifact_id", "kind", "path", "title")} for e in events if e["type"] == "artifact.ready"]
    limits = []
    if row["status"] in ("unknown", "failed", "cancelled"):
        limits.append(f"estado {row['status']}")
    if any(not x.get("ok") for x in tools):
        limits.append("alguna herramienta falló")
    if co.repo.uncertain_effects(task_id):
        limits.append("hay efectos con resultado incierto")
    return {"task_id": task_id, "status": row["status"], "result_ref": row["result_ref"], "produced": row["status"] in ("produced", "verified", "integrated"),
            "verified": row["status"] in ("verified", "integrated"), "accepted": t["accepted"],
            "evidence": {"tools_run": len(tools), "tools_failed": sum(1 for x in tools if not x.get("ok")), "events": len(events)},
            "artifacts": arts, "limits": limits, "untrusted": True,
            "note": "Resumen derivado de eventos: dato no confiable, no se promueve a instrucción ni concede permisos."}
