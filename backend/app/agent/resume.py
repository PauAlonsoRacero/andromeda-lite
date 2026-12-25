"""resume.py — libro de efectos y reanudación tras un cierre inesperado (Fase 1.4).

Cada ejecución del agente deja en el registro de eventos (0.4): `state_change started` → … → un estado final
(`done` | `stopped` | `error` | `discarded` | `resumed`). Si el proceso muere (kill -9, corte de luz) NO queda estado final:
al consultarlo, esa ejecución es «interrumpida». No hay que escribir nada en el momento del cierre.

Cada herramienta lleva una clase de reanudación:
  safe    repetirla no cambia nada (lecturas, búsquedas)           → puede repetirse
  ask     repetirla suele ser inocuo pero cambia archivos           → se pregunta antes
  unsafe  repetirla puede duplicar un efecto externo o destruir     → NUNCA se repite sola
Una herramienta desconocida es `unsafe` (falla cerrado). Solo se guardan metadatos (nombre, rutas): sin cuerpos.
"""
from __future__ import annotations

TERMINAL = frozenset({"done", "stopped", "error", "cancelled", "discarded", "resumed"})
ASK_TOOLS = frozenset({"write_file", "edit_file", "apply_patch", "copy", "create_presentation", "create_document", "edit_document", "memory_write", "memory_edit", "memory_forget", "update_plan"})
UNSAFE_TOOLS = frozenset({"delete", "move", "run_command", "send_email", "run_skill"})

CHECKED = {
    "not_started": "Quedó a medias {what}: comprobado, no llegó a cambiar nada. Hazla si sigue haciendo falta.",
    "conflict": "Quedó a medias {what}: el archivo no está ni como antes ni como iba a quedar. Léelo y pregunta al usuario antes de tocarlo.",
    "running": "Quedó a medias {what}: todavía puede estar en marcha. NO la repitas; díselo al usuario.",
    "unknown": "Quedó a medias {what}: no se puede saber si terminó. NO la repitas sin preguntar; comprueba su efecto y díselo al usuario.",
}


def replay_class(name: str, read_only: bool = False, external: bool = False) -> str:
    if name in UNSAFE_TOOLS:
        return "unsafe"
    if name in ASK_TOOLS:
        return "ask"
    if read_only and not name.startswith("mcp"):          # un MCP «de solo lectura» por su nombre no basta (Fase 1.5)
        return "safe"
    return "unsafe"


def interrupted_runs(events: list[dict]) -> list[dict]:
    """De los eventos de una sesión, las ejecuciones sin estado final. Devuelve más reciente primero."""
    runs: dict[str, dict] = {}
    for e in events:
        rid = e.get("run_id")
        if not rid:
            continue
        r = runs.setdefault(rid, {"run_id": rid, "started": False, "final": None, "calls": {}, "order": [], "last_seq": 0, "ts": e.get("ts")})
        r["last_seq"] = max(r["last_seq"], e.get("seq", 0))
        p, t = e.get("payload") or {}, e.get("type")
        if t == "state_change":
            if p.get("state") == "started":
                r["started"] = True
            elif p.get("state") in TERMINAL:
                r["final"] = p["state"]
        elif t == "tool_call_started":
            cid = p.get("call_id") or f"{p.get('name')}#{len(r['order'])}"
            r["calls"][cid] = {"call_id": cid, "name": p.get("name"), "replay": p.get("replay") or "unsafe",
                               "target": p.get("target"), "finished": False, "ok": None}
            r["order"].append(cid)
        elif t == "tool_call_finished":
            cid = p.get("call_id")
            c = r["calls"].get(cid) if cid else next((r["calls"][i] for i in r["order"] if not r["calls"][i]["finished"]
                                                      and r["calls"][i]["name"] == p.get("name")), None)
            if c:
                c["finished"], c["ok"] = True, p.get("ok")
    out = []
    for r in runs.values():
        if r["started"] and r["final"] is None:
            calls = [_estado(r["calls"][i]) for i in r["order"]]
            done = [c for c in calls if c["finished"]]
            pend = [c for c in calls if not c["finished"]]
            out.append({"run_id": r["run_id"], "status": "interrumpido", "completed": done, "pending": pend,
                        "failed": [c for c in done if c["ok"] is False],             # POST-HAR-02: error CONFIRMADO ≠ resultado desconocido
                        "blocked": [c for c in pend if c["replay"] == "unsafe"], "last_seq": r["last_seq"]})
    return sorted(out, key=lambda x: -x["last_seq"])


def _estado(c: dict) -> dict:
    """POST-HAR-02: confirmed (terminó bien) | failed (terminó con error) | unknown (empezó y no hay constancia de su final)."""
    c["state"] = "unknown" if not c["finished"] else ("confirmed" if c["ok"] is not False else "failed")
    return c


def unresolved_effects(events: list[dict]) -> list[dict]:
    """POST-HAR-02: llamadas que empezaron y no tienen final en ejecuciones que SÍ acabaron (cancelada/detenida/error/descartada):
    p. ej. cancelar mientras una petición externa seguía en curso. Su efecto es DESCONOCIDO (no «cancelado»): hay que comprobarlo
    en el recurso, nunca darlo por no hecho ni repetirlo. Solo las que no son de lectura."""
    runs: dict[str, dict] = {}
    for e in events:
        rid, p, t = e.get("run_id"), e.get("payload") or {}, e.get("type")
        if not rid:
            continue
        r = runs.setdefault(rid, {"final": None, "calls": {}})
        if t == "state_change" and p.get("state") in TERMINAL:
            r["final"] = p["state"]
        elif t == "tool_call_started":
            cid = p.get("call_id") or f"{p.get('name')}#{len(r['calls'])}"
            r["calls"][cid] = {"run_id": rid, "call_id": cid, "name": p.get("name"), "replay": p.get("replay") or "unsafe",
                               "target": p.get("target"), "state": "unknown"}
        elif t == "tool_call_finished":
            cid = p.get("call_id")
            if cid in r["calls"]:
                r["calls"].pop(cid)
    return [c for r in runs.values() if r["final"] in ("cancelled", "stopped", "error", "discarded")
            for c in r["calls"].values() if c["replay"] != "safe"]


def resume_message(run: dict) -> str:
    """Mensaje para continuar sin repetir lo hecho. Las herramientas `unsafe` pendientes NUNCA se piden de nuevo."""
    lines = ["La tarea anterior se interrumpió de forma inesperada. Continúa desde donde quedó, SIN repetir lo ya hecho."]
    ok = [c for c in run.get("completed", []) if c.get("ok") is not False]
    ko = [c for c in run.get("completed", []) if c.get("ok") is False]
    if ok:
        lines.append("Ya completado: " + ", ".join(f"{c['name']}" + (f" ({c['target']})" if c.get("target") else "") for c in ok[-12:]) + ".")
    if ko:
        lines.append("Terminó con ERROR (no cuenta como hecho; comprueba el estado antes de reintentar): "
                     + ", ".join(f"{c['name']}" + (f" ({c['target']})" if c.get("target") else "") for c in ko[-12:]) + ".")
    for c in run.get("pending", []):
        tgt = f" ({c['target']})" if c.get("target") else ""
        if c.get("checked"):                                  # comprobado en el diario de acciones y en el disco (effect_journal.review)
            lines.append(CHECKED[c["checked"]].format(what=f"«{c['name']}»{tgt}")
                         + (f" Archivos cambiados desde entonces: {', '.join(c['changed'])}." if c.get("changed") else ""))
            continue
        if c["replay"] == "safe":
            lines.append(f"Quedó a medias «{c['name']}»{tgt}: es una lectura, puedes repetirla.")
        elif c["replay"] == "ask":
            lines.append(f"Quedó a medias «{c['name']}»{tgt}: COMPRUEBA el estado actual antes de repetirla y pide confirmación al usuario.")
        else:
            lines.append(f"Quedó a medias «{c['name']}»{tgt}: NO la repitas. Puede haberse ejecutado ya; comprueba su efecto y díselo al usuario.")
    return "\n".join(lines)
