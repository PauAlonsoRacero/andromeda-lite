"""harness/command_review.py — después de cada comando: ¿ha dejado algo que otro programa ejecutará? (24-dic)

Si lo hay, primero se desactiva (execution/leftovers.undo) y luego se pregunta: mientras la persona decide, o si la app se cierra, no queda nada
armado. «Dejarlo» lo vuelve a poner; «Deshacer», caducar o no haber nadie lo deja deshecho. Un comando en segundo plano se revisa cada
vez que se lee, se detiene o se lanza otro comando en la misma carpeta.
"""
from __future__ import annotations

import asyncio
import hashlib
import json

from app.execution import leftovers

TOOL = "command_leftovers"              # nombre de la solicitud (la interfaz le pone título); no es una herramienta
REASON = "el comando ha dejado archivos que otro programa ejecutará después, fuera del aislamiento"
PARTIAL = "[La carpeta es muy grande: no se ha podido revisar entera por si el comando dejó archivos que otros programas ejecutan.]"
_COMMANDS = ("run_command", "command_output", "command_stop")
_live: dict[str, tuple[leftovers.Snapshot, list[list[str]]]] = {}       # carpeta con comandos en segundo plano → (foto, comandos)


def _argv(args) -> list[str]:
    from app.execution.commands import parse_command
    try:
        return parse_command(str((args or {}).get("command") or ""))
    except Exception:                                            # noqa: BLE001 — si no se entiende, ningún cambio se da por esperado
        return []


def _alive(root: str) -> bool:
    from app.execution import background
    return any(p.get("alive") for p in background.listing(root))


async def run(loop, name: str, args: dict, tool) -> str:
    """`loop._exec_tool` con la revisión alrededor (solo comandos)."""
    root = str(loop.ctx.workspace.root)
    if name not in _COMMANDS or (name != "run_command" and root not in _live):
        return await loop._exec_tool(name, args, tool)           # noqa: SLF001
    before, argvs = _live.get(root) or (await asyncio.to_thread(leftovers.snapshot, root), [])
    if name == "run_command":
        argvs = [*argvs, _argv(args)]
    from app.agent.loop_support import Cancelled
    try:
        res = await loop._exec_tool(name, args, tool)            # noqa: SLF001
    except (Cancelled, asyncio.CancelledError):
        await asyncio.sleep(0.5)                                 # el hilo del comando mata su árbol al ver la cancelación
        await _review(loop, root, before, argvs, ask=False)
        raise
    except Exception as exc:
        if note := await _review(loop, root, before, argvs):
            exc.args = (f"{exc}\n{note}",)
        raise
    note = await _review(loop, root, before, argvs)
    return f"{res}\n{note}" if note else res


async def _review(loop, root: str, before, argvs, *, ask: bool = True) -> str:
    after = await asyncio.to_thread(leftovers.snapshot, root)
    chs = await asyncio.to_thread(leftovers.changes, before, after, *argvs)
    notes = [PARTIAL] if after.partial else []
    if chs:
        done = await asyncio.to_thread(leftovers.undo, root, chs)
        if ask and await _keep(loop, chs):
            if failed := await asyncio.to_thread(leftovers.redo, root, done):
                notes.append(f"[No se ha podido volver a poner: {', '.join(failed[:12])}. Está en la papelera de la carpeta.]")
        else:
            notes.append(leftovers.undone_note(chs, done.fallos))
            loop._emit(type="warning", key="leftovers_undone", text=notes[-1].strip("[]"))   # noqa: SLF001
        after = await asyncio.to_thread(leftovers.snapshot, root)
    if _alive(root):
        _live[root] = (after, argvs)
    else:
        _live.pop(root, None)
    return "\n".join(notes)


async def _keep(loop, chs) -> bool:
    """La persona decide. Sin nadie que conteste, o si algo falla al preguntar, no se deja."""
    if loop.approver is None:
        return False
    from app.agent.permissions import ApprovalRequest
    args = {"files": [{"path": c.path, "change": c.kind, "sha": leftovers.digest(c)} for c in chs]}      # el visto bueno vale para ESTE contenido
    fp = hashlib.sha256(json.dumps([TOOL, args], sort_keys=True).encode()).hexdigest()[:16]
    req = ApprovalRequest(id=fp, tool=TOOL, args=args, preview=leftovers.describe(chs), reason=REASON, fingerprint=fp)
    loop._emit(type="approval", id=req.id, name=TOOL, args=args, preview=req.preview, reason=req.reason, card=None)   # noqa: SLF001
    try:
        ok = bool(await loop.approver(req))
    except Exception:                                            # noqa: BLE001
        ok = False
    loop._log("approval", name=TOOL, id=req.id, decision="allow" if ok else "deny")                      # noqa: SLF001
    return ok
