"""code.py — modo «Andromeda Code»: carpetas de trabajo registradas, ajustes preestablecidos y cambios del agente (1.4 §7)."""
from __future__ import annotations

from app.platform_support import paths as _paths
import asyncio
import os
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse

from app.agent.permissions import MODES, PROFILES
from app.code.folders import FolderError, FolderMissing, FolderRegistry

router = APIRouter(prefix="/api/code", tags=["Code"])
MAX_DIFF_FILES = 40
MAX_DIFF_CHARS = 20_000


def _data_dir() -> Path:
    return _paths.data_dir()


def registry() -> FolderRegistry:
    return FolderRegistry(_data_dir())


def _root(fid: str) -> Path:
    """UI-B: una carpeta registrada que ya no existe responde 410 con `err.folder_missing` (la UI la marca y pide elegir otra)."""
    try:
        return registry().resolve(fid)
    except FolderMissing as exc:
        raise HTTPException(410, {"error_key": "err.folder_missing", "error": str(exc), "folder": fid}) from exc
    except FolderError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.get("/presets")
async def presets() -> JSONResponse:
    return JSONResponse({"profiles": {k: sorted(v) for k, v in PROFILES.items()}, "permission_modes": list(MODES)})


@router.get("/folders")
async def list_folders() -> JSONResponse:
    return JSONResponse({"folders": registry().list()})


@router.post("/folders")
async def add_folder(request: Request) -> JSONResponse:
    body = await request.json()
    try:
        return JSONResponse(registry().add(str(body.get("path") or "")))
    except FolderError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/folders/prune")
async def prune_folders() -> JSONResponse:
    """UI-B: limpia los registros que dejó la Prueba (`andromeda-selftest-*`, worktrees incluidos). Las del usuario no se tocan."""
    return JSONResponse({"removed": registry().prune()})


@router.delete("/folders/{fid}")
async def remove_folder(fid: str) -> JSONResponse:
    if not registry().remove(fid):
        raise HTTPException(404, "carpeta no registrada")
    return JSONResponse({"removed": True})


def _store(fid: str):
    from app.data.version_store import store_for
    return store_for(_root(fid))


@router.get("/folders/{fid}/checkpoints")
async def checkpoints(fid: str, conv: str | None = None) -> JSONResponse:
    st = _store(fid)
    rows = st.checkpoints(conv)
    irr = st.irreversible_counts([r["id"] for r in rows])                # CC-03: turnos con efectos que «volver» no puede deshacer
    return JSONResponse({"checkpoints": [{**r, "irreversible": irr.get(r["id"], 0)} for r in rows], "coverage": st.coverage()})


@router.get("/folders/{fid}/changes/{cp}")
async def changes(fid: str, cp: int) -> JSONResponse:
    """Qué cambió el agente en un punto de control (un turno): diff de cada archivo, su estado de revisión y si hay conflicto con ediciones a mano.
    CODE-06: si el archivo es de texto (modificado, no nuevo/borrado/movido ni demasiado grande) trae `hunks` (bloques con id, cabecera, renglones y
    estado) y se puede revisar bloque a bloque; si no, `hunks: null` + `hunks_reason` y solo se revisa el archivo entero."""
    import hashlib

    st = _store(fid)
    rows = st.changes(cp)
    rev = {st.key(k): v for k, v in st.reviews(cp).items()}
    ultimo: dict[str, dict] = {}
    for r in rows:
        ultimo[st.key(r["path"])] = r                                       # el último cambio de cada ruta manda
    out, seen = [], set()
    for r in rows:
        k = st.key(r["path"])
        if k in seen:
            continue
        seen.add(k)
        first = next(x for x in rows if st.key(x["path"]) == k)             # diff del turno entero: antes del primer cambio → después del último
        last = ultimo[k]
        d = st.diff(first["before"], last["after"])
        try:
            p = st._inside(r["path"])                                         # noqa: SLF001
            cur = hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else None
        except Exception:                                                     # noqa: BLE001
            cur = None
        hv = st.hunk_view(cp, r["path"]) if len(out) < MAX_DIFF_FILES else {"supported": False, "reason": "omitted", "hunks": [], "expected": None}
        review = hv["state"] if hv["supported"] and hv["state"] != "pending" else rev.get(k, "pending")
        out.append({"path": r["path"], "op": last["op"] if len(rows) == 1 else (first["op"] if first["op"] == "create" else last["op"]),
                    "tool": last["tool"], "src": first["src"], "diff": d[:MAX_DIFF_CHARS], "truncated": len(d) > MAX_DIFF_CHARS,
                    "review": review, "conflict": cur != (hv["expected"] if hv["supported"] else last["after"]),
                    "hunks": hv["hunks"] if hv["supported"] else None, "hunks_reason": None if hv["supported"] else hv["reason"]})
    shown = out[:MAX_DIFF_FILES]
    cuenta = lambda e: sum(1 for f in out if f["review"] == e)  # noqa: E731
    resumen = {"files": len(out), "accepted": cuenta("accepted"), "rejected": cuenta("rejected"), "pending": cuenta("pending"),
               "partial": cuenta("partial"), "mixed": cuenta("mixed")}
    return JSONResponse({"cp": cp, "files": shown, "omitted": max(0, len(out) - MAX_DIFF_FILES), "summary": resumen, "hunks": True})


@router.post("/folders/{fid}/changes/{cp}/review")
async def review_file(fid: str, cp: int, request: Request) -> JSONResponse:
    """CODE-06: aceptar (queda como está) o rechazar (restaura el archivo EXACTAMENTE) un archivo de un turno, o —con `hunk`— UN bloque.
    Body: {path, action: accept|reject, force?, hunk?}. Rechazar un archivo editado a mano después → 409 con `conflicts`; con force se restaura
    guardando antes tu versión (recuperable desde `undo_cp`).
    Con `hunk` (el `id` que devuelve GET …/changes/{cp}): solo actúa sobre el archivo real si no cambió desde lo último que hizo esta revisión
    (409 `err.code_edited_after`, sin `force`: no se puede reconstruir lo que editaste); 409 `err.code_hunk_stale` si el bloque ya no es el que se
    mostró (recarga); 400 `err.code_hunk_unsupported` si el archivo solo se revisa entero (nuevo, borrado, movido, binario o demasiado grande)."""
    from app.data.version_store import HunkStale, HunkUnsupported, VersionError
    try:
        body = await request.json()
    except ValueError:
        body = {}
    body = body if isinstance(body, dict) else {}
    path, action = str(body.get("path") or ""), str(body.get("action") or "")
    if action not in ("accept", "reject") or not path:
        raise HTTPException(400, "se requiere path y action (accept|reject)")
    st = _store(fid)
    hunk = body.get("hunk")
    try:
        if hunk is not None:
            if not isinstance(hunk, str) or not hunk:
                raise HTTPException(400, "hunk debe ser el id de un bloque")
            try:
                r = st.review_hunk(cp, path, hunk, action)
            except HunkUnsupported as exc:
                return JSONResponse(status_code=400, content={"error": "unsupported", "error_key": "err.code_hunk_unsupported", "reason": str(exc)})
            except HunkStale:
                return JSONResponse(status_code=409, content={"error": "stale", "error_key": "err.code_hunk_stale"})
            if r["conflict"]:
                return JSONResponse(status_code=409, content={"error": "conflict", "error_key": "err.code_edited_after", "conflicts": [path]})
            return JSONResponse({"success": True, "review": r["state"], "hunk": hunk, "undo_cp": r["undo_cp"], "changed": r["changed"]})
        from app.code import autocommit as _ac                       # NEW-46: opt-in; None si el proyecto no lo tiene activado
        if action == "accept":
            estado = st.accept_pending_hunks(cp, path)                # ya hay decisiones por bloque: lo pendiente se acepta y lo rechazado sigue
            if estado is None:
                st.set_review(cp, path, "accepted")
                estado = "accepted"
            out = {"success": True, "review": estado}
            if (acr := _ac.on_accept(fid, st, cp, path)) is not None:
                out["autocommit"] = acr
            return JSONResponse(out)
        r = st.restore_files(cp, [path], force=bool(body.get("force", False)))
        if r["conflicts"] and not r["restored"]:
            return JSONResponse(status_code=409, content={"error": "conflict", "error_key": "err.code_edited_after", **r})
        st.set_review(cp, path, "rejected")
        out = {"success": True, "review": "rejected", **r}
        if (acr := _ac.on_undo(fid, st, cp, path)) is not None:
            out["autocommit"] = acr
        return JSONResponse(out)
    except VersionError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/folders/{fid}/autocommit")
async def autocommit_get(fid: str) -> JSONResponse:
    """NEW-46: ¿commits automáticos activados en este proyecto? Rama aislada, últimos commits. Nunca hay push."""
    from app.code import autocommit as _ac
    return JSONResponse(_ac.status(fid, _root(fid)))


@router.put("/folders/{fid}/autocommit")
async def autocommit_put(fid: str, request: Request) -> JSONResponse:
    """NEW-46: opt-in por proyecto. Body {enabled: bool}. Activar crea `andromeda/auto-<nombre>` desde HEAD sin tocar tu rama ni tu índice;
    409 `err.autocommit_branch_exists` si esa rama ya existe y no la creó Andromeda; 400 si no es un repositorio git."""
    from app.code import autocommit as _ac
    try:
        body = await request.json()
    except ValueError:
        body = {}
    if not isinstance(body, dict) or not isinstance(body.get("enabled"), bool):
        return JSONResponse(status_code=400, content={"error": "bad_request", "error_key": "err.autocommit_bad_request"})
    try:
        return JSONResponse(_ac.enable(fid, _root(fid), body["enabled"]))
    except _ac.AutoCommitError as exc:
        code = 409 if exc.key == "err.autocommit_branch_exists" else 400
        return JSONResponse(status_code=code, content={"error": "autocommit", "error_key": exc.key})


@router.get("/folders/{fid}/rewind/{cp}")
async def rewind_plan(fid: str, cp: int) -> JSONResponse:
    """CODE-07: vista previa de «volver a este punto» (solo código): qué se restaura, qué se borra y qué choca con ediciones a mano."""
    from app.data.version_store import VersionError
    try:
        return JSONResponse(_store(fid).rewind_plan(cp))
    except VersionError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/folders/{fid}/rewind/{cp}")
async def rewind(fid: str, cp: int, request: Request) -> JSONResponse:
    """CODE-07: vuelve al estado de justo antes del turno `cp`. Siempre crea un punto previo fijado (`pre_cp`; `/checkpoints/{pre_cp}/restore`
    lo rehace). Con ediciones a mano posteriores → 409 y no toca nada; `force` las pisa guardándolas antes."""
    from app.data.version_store import VersionError
    try:
        body = await request.json()
    except ValueError:
        body = {}
    try:
        r = _store(fid).rewind(cp, force=bool((body or {}).get("force", False)))
    except VersionError as exc:
        raise HTTPException(400, str(exc)) from exc
    if r["conflicts"] and not r["restored"] and r["pre_cp"] is None:
        return JSONResponse(status_code=409, content={"error": "conflict", "error_key": "err.code_rewind_conflict", **r})
    out = {"success": True, **r}
    if r.get("restored"):
        from app.code import autocommit as _ac                       # NEW-46: la rama automática sigue al deshacer
        if (acr := _ac.on_rewind(fid, _store(fid), cp)) is not None:
            out["autocommit"] = acr
    return JSONResponse(out)


# ── CODE-07: cola de rehacer persistente (mensajes retirados al volver a un punto + punto previo del código) ──
_RQ: dict[str, object] = {}


def _rq():
    """Un almacén por carpeta de datos (la memoria de incógnito vive en él, así que no se recrea por petición)."""
    from app.code.rewind_queue import RewindQueueStore
    k = str(_data_dir())
    if k not in _RQ:
        _RQ[k] = RewindQueueStore(_data_dir())
    return _RQ[k]


@router.put("/rewind-queue/{conv_id}")
async def rewind_queue_put(conv_id: str, request: Request) -> JSONResponse:
    """Guarda la cola de rehacer de una conversación. Body: {cp, pre_cp?, fid?, chat?, messages[], anchor:{count,last_id}, incognito?}.
    Con `incognito: true` solo se guarda en memoria del proceso (nunca en disco). Si la cola pasa del tope de tamaño, `persisted: false`."""
    from app.code.rewind_queue import QueueError
    try:
        body = await request.json()
    except ValueError:
        body = {}
    body = body if isinstance(body, dict) else {}
    try:
        r = _rq().put(conv_id, body, incognito=bool(body.get("incognito")))
    except QueueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return JSONResponse({"success": True, **r})


@router.get("/rewind-queue/{conv_id}")
async def rewind_queue_get(conv_id: str) -> JSONResponse:
    """La cola de rehacer vigente de la conversación (o `queue: null` si no hay o caducó: 7 días)."""
    return JSONResponse({"queue": _rq().get(conv_id)})


@router.delete("/rewind-queue/{conv_id}")
async def rewind_queue_delete(conv_id: str) -> JSONResponse:
    return JSONResponse({"success": True, "deleted": _rq().delete(conv_id)})


@router.post("/folders/{fid}/checkpoints/{cp}/restore")
async def restore(fid: str, cp: int, request: Request) -> JSONResponse:
    from app.data.version_store import VersionError
    try:
        body = await request.json()
    except ValueError:
        body = {}
    try:
        r = _store(fid).restore(cp, force=bool((body or {}).get("force", False)))
    except VersionError as exc:
        raise HTTPException(400, str(exc)) from exc
    if r["conflicts"] and not r["restored"]:
        return JSONResponse(status_code=409, content={"error": "hay archivos editados a mano", **r})
    return JSONResponse({"success": True, **r})


# ── git: estado, diff y worktrees ───────────────────────────────────────────
def _git(fn, *a, **k):
    from app.workspace import git as cg
    try:
        return fn(*a, **k)
    except cg.GitError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/git")
async def git_info() -> JSONResponse:
    from app.workspace import git as cg
    return JSONResponse({"available": cg.available()})


@router.get("/folders/{fid}/git")
async def git_status(fid: str) -> JSONResponse:
    from app.workspace import git as cg
    return JSONResponse(await asyncio.to_thread(_git, cg.status, _root(fid)))         # git en repos grandes paraba toda la app (0,3 s medidos)


@router.get("/folders/{fid}/worktrees")
async def worktrees(fid: str) -> JSONResponse:
    from app.workspace import git as cg
    return JSONResponse({"worktrees": await asyncio.to_thread(_git, cg.list_worktrees, _root(fid))})


@router.post("/folders/{fid}/worktrees")
async def create_worktree(fid: str, request: Request) -> JSONResponse:
    """Crea un worktree junto al repositorio, en la rama andromeda/<nombre>, y lo registra como carpeta de trabajo."""
    from app.workspace import git as cg
    body = await request.json()
    root = _root(fid)
    dest = _git(cg.create_worktree, root, str(body.get("name") or ""), (body.get("base") or None))
    try:
        reg = registry().add(str(dest), parent=fid)
    except FolderError as exc:
        _git(cg.remove_worktree, root, dest, True)       # no dejar un worktree que no se puede usar
        raise HTTPException(400, str(exc)) from exc
    try:                                                 # CC-28: si el repo tiene `.worktreeinclude`, SOLO se muestra la vista previa; copiar exige confirmar aparte
        from app.core import worktree_include as _wi
        if (Path(root) / ".worktreeinclude").is_file():
            reg = {**reg, "worktree_include": {"preview": _wi.plan(Path(root), Path(dest)), "apply": "POST /api/cc/worktree-include/apply (confirm=true + fingerprint)"}}
    except Exception:                                    # noqa: BLE001 — la vista previa nunca impide crear el worktree
        pass
    return JSONResponse(reg)


@router.delete("/folders/{fid}/worktree")
async def remove_worktree(fid: str, request: Request) -> JSONResponse:
    """Quita el worktree `fid` (debe haberse creado desde un padre registrado). Sin `force` falla si tiene cambios sin guardar."""
    from app.workspace import git as cg
    try:
        body = await request.json()
    except ValueError:
        body = {}
    reg = registry()
    parent = reg.parent_of(fid)
    if not parent:
        raise HTTPException(400, "esa carpeta no es un worktree creado por Andromeda")
    _git(cg.remove_worktree, _root(parent), _root(fid), bool((body or {}).get("force", False)))
    reg.remove(fid)
    return JSONResponse({"removed": True})


# ── terminal (no interactivo) ───────────────────────────────────────────────
TERMINAL_MAX_TIMEOUT = 120
TERMINAL_MAX_COMMAND = 4000


def shell_argv(command: str) -> list[str]:
    """`shell=true`: tuberías y redirecciones. Sin shell de inicio de sesión (no carga ~/.zshrc ni perfiles)."""
    if os.name == "nt":
        return ["cmd", "/c", command]
    return ["/bin/sh", "-c", command]


@router.post("/folders/{fid}/terminal")
async def terminal(fid: str, request: Request) -> JSONResponse:
    """Ejecuta UN comando escrito por el usuario dentro de la carpeta (no interactivo: sin teclado ni pty).

    Pasa por el mismo aislamiento que `run_command` del agente (bubblewrap / Seatbelt / AppContainer si existe) y con el mismo
    entorno mínimo. Es acción del usuario, no del agente: por eso no pide confirmación; el agente NO puede llamar a este endpoint
    como herramienta. Body: {"command": "...", "shell": false, "cwd": "subcarpeta", "timeout": 30}.
    """
    from app.execution import commands, sandbox
    from app.execution.tools import ToolError
    from app.core.workspace import WorkspaceError, _resolve_inside
    body = await request.json()
    command = str(body.get("command") or "").strip()
    if not command:
        raise HTTPException(400, "comando vacío")
    if len(command) > TERMINAL_MAX_COMMAND:
        raise HTTPException(413, f"comando demasiado largo (máx. {TERMINAL_MAX_COMMAND})")
    root = _root(fid)
    cwd = root
    if body.get("cwd"):
        try:
            cwd = _resolve_inside(root, str(body["cwd"]))
        except WorkspaceError as exc:
            raise HTTPException(400, str(exc)) from exc
        if not cwd.is_dir():
            raise HTTPException(400, "la subcarpeta no existe")
    try:
        timeout = max(1.0, min(float(body.get("timeout") or commands.TIMEOUT_S), TERMINAL_MAX_TIMEOUT))
    except (TypeError, ValueError):
        raise HTTPException(400, "timeout no válido") from None
    try:
        argv = shell_argv(command) if body.get("shell") else commands.parse_command(command)
        code, output, timed_out = await commands.run_argv(argv, cwd, timeout)
    except ToolError as exc:
        raise HTTPException(400, str(exc)) from exc
    info = await asyncio.to_thread(sandbox.detect)            # DBG-040: las sondas (subprocess, hasta 8 s) no corren en el bucle
    return JSONResponse({"code": code, "output": output, "timed_out": timed_out, "sandbox": info.kind, "sandbox_detail": info.detail,
                         "cwd": str(cwd.relative_to(root)) if cwd != root else ""})


# ── terminal interactiva (PTY por WebSocket, PANE-02) ───────────────────────
def _term_folder_cwd(body: dict) -> tuple[str, Path]:
    from app.core.workspace import WorkspaceError, _resolve_inside
    fid = str(body.get("folder") or "")
    root = _root(fid)
    cwd = root
    if body.get("cwd"):
        try:
            cwd = _resolve_inside(root, str(body["cwd"]))
        except WorkspaceError as exc:
            raise HTTPException(400, str(exc)) from exc
        if not cwd.is_dir():
            raise HTTPException(400, "la subcarpeta no existe")
    return fid, cwd


@router.get("/terminals")
async def terminals_list(folder: str | None = None) -> JSONResponse:
    from app.execution import sandbox
    from app.execution.code_pty import HUB, MAX_TERMINALS, conpty_status
    info = await asyncio.to_thread(sandbox.detect)            # DBG-040
    st = conpty_status()
    return JSONResponse({"terminals": HUB.list(folder), "max": MAX_TERMINALS, "supported": st["supported"],
                         "backend": st["backend"], "reason": st["reason"], "sandbox": info.kind, "sandbox_detail": sandbox.describe(info)})


@router.post("/terminals")
async def terminals_create(request: Request) -> JSONResponse:
    from app.execution.code_pty import HUB, PtyUnavailable
    body = await request.json()
    fid, cwd = _term_folder_cwd(body)
    from app.execution import sandbox as _sb
    await asyncio.to_thread(_sb.detect)                       # DBG-040: Terminal() consulta el aislamiento; la sonda va fuera del bucle
    try:
        t = HUB.create(cwd, fid, isolated=bool(body.get("isolated", True)), cols=int(body.get("cols") or 80), rows=int(body.get("rows") or 24))
    except PtyUnavailable as exc:
        raise HTTPException(409, str(exc)) from exc
    return JSONResponse(t.info())


@router.patch("/terminals/{tid}")
async def terminals_rename(tid: str, request: Request) -> JSONResponse:
    from app.execution.code_pty import HUB, TITLE_MAX
    t = HUB.get(tid)
    if t is None:
        raise HTTPException(404, "terminal inexistente")
    title = str((await request.json()).get("title") or "").strip()[:TITLE_MAX]
    if not title:
        raise HTTPException(400, "título vacío")
    t.title = title
    return JSONResponse(t.info())


@router.delete("/terminals/{tid}")
async def terminals_close(tid: str, force: bool = False) -> JSONResponse:
    from app.execution.code_pty import HUB
    t = HUB.get(tid)
    if t is None:
        raise HTTPException(404, "terminal inexistente")
    if not force and t.alive and t.has_children():
        return JSONResponse(status_code=409, content={"needs_confirm": True, "error_key": "term.busy"})
    HUB.close(tid)
    return JSONResponse({"closed": tid})


# ── HAR-A03: comandos del agente en segundo plano y launch.json ──────────────────────────────────────────────
@router.get("/background")
async def background_list(folder: str | None = None) -> JSONResponse:
    from app.execution import background
    return JSONResponse({"processes": background.listing(str(_root(folder)) if folder else None), "max": background.MAX_BG})


@router.get("/background/{bid}")
async def background_tail(bid: str, chars: int = 8000) -> JSONResponse:
    """Últimas líneas para el panel (no consume la salida que aún no ha leído el agente)."""
    from app.execution import background
    p = background.get(bid)
    if p is None:
        raise HTTPException(404, "proceso inexistente")
    return JSONResponse({**p.info(), "output": background.tail(p, max(100, min(int(chars), 64_000)))})


@router.delete("/background/{bid}")
async def background_stop(bid: str) -> JSONResponse:
    from app.execution import background
    if not await asyncio.to_thread(background.stop, bid):
        raise HTTPException(404, "proceso inexistente")
    return JSONResponse({"stopped": bid})


@router.get("/folders/{fid}/launch")
async def folder_launch(fid: str) -> JSONResponse:
    from app.code import launch
    try:
        return JSONResponse({"configurations": launch.load(_root(fid))})
    except launch.LaunchError as exc:
        return JSONResponse(status_code=422, content={"error": str(exc), "configurations": []})


def _ws_handshake_ok(ws: WebSocket) -> bool:
    """SEC-12: Host y Origin válidos y NINGÚN token en la URL (acabaría en registros). El token llega en el primer mensaje."""
    from app.middleware_security import _origin_allowed, _split_host, allowed_hosts
    host = ws.headers.get("host", "")
    if _split_host(host) not in allowed_hosts():
        return False
    origin = ws.headers.get("origin")
    if origin is not None and not _origin_allowed(origin, host):
        return False
    return "token" not in {k.lower() for k in ws.query_params}


@router.websocket("/terminal/ws")
async def terminal_ws(ws: WebSocket) -> None:
    """Protocolo: 1) el cliente envía {"type":"auth","token","id"}; 2) el servidor responde {"type":"ready",…} y reenvía el
    búfer; 3) entrada {"type":"input","data"} / {"type":"resize","cols","rows"}; salida: binario. Cierre 1008 si falla algo."""
    import asyncio
    import hmac
    import json as _json
    from app.execution.code_pty import HUB
    if not _ws_handshake_ok(ws):
        await ws.close(code=1008)
        return
    await ws.accept()
    try:
        hello = _json.loads(await asyncio.wait_for(ws.receive_text(), timeout=5))
    except (TimeoutError, asyncio.TimeoutError, ValueError, WebSocketDisconnect, RuntimeError):
        await ws.close(code=1008)
        return
    tok = str(hello.get("token") or "")
    if hello.get("type") != "auth" or not hmac.compare_digest(tok.encode(), str(ws.app.state.session_token).encode()):
        await ws.close(code=1008)
        return
    t = HUB.get(str(hello.get("id") or ""))
    if t is None:
        await ws.close(code=1008)
        return
    q = t.attach()
    backlog = t.replay()
    await ws.send_text(_json.dumps({"type": "ready", **t.info()}))
    if backlog:
        await ws.send_bytes(backlog)

    async def salida() -> None:
        while True:
            chunk = await q.get()
            if chunk is None:
                await ws.send_text(_json.dumps({"type": "exit", "code": t.exit_code}))
                return
            await ws.send_bytes(chunk)

    sender = asyncio.create_task(salida())
    try:
        while True:
            msg = _json.loads(await ws.receive_text())
            kind = msg.get("type")
            if kind == "input":
                t.write(str(msg.get("data") or "").encode("utf-8", "ignore"))
            elif kind == "resize":
                t.resize(int(msg.get("cols") or 80), int(msg.get("rows") or 24))
    except (WebSocketDisconnect, ValueError, RuntimeError):
        pass
    finally:
        sender.cancel()
        t.detach()


# ── MCP por proyecto ────────────────────────────────────────────────────────
def _mcp_store():
    from app.execution.code_mcp_project import ProjectMcpStore
    return ProjectMcpStore(_data_dir())


@router.get("/folders/{fid}/mcp")
async def get_project_mcp(fid: str) -> JSONResponse:
    _root(fid)
    return JSONResponse(_mcp_store().get(fid))


@router.put("/folders/{fid}/mcp")
async def put_project_mcp(fid: str, request: Request) -> JSONResponse:
    """Guarda los servidores MCP de esta carpeta. Solo el usuario los define; el agente nunca los lee de archivos del repositorio."""
    from app.execution.code_mcp_project import McpConfigError
    _root(fid)
    try:
        return JSONResponse(_mcp_store().put(fid, await request.json()))
    except McpConfigError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/folders/{fid}/mcp/changes")
async def project_mcp_changes(fid: str) -> JSONResponse:
    """Herramientas MCP nuevas o cambiadas desde que se aprobaron (bloqueadas), con la diferencia."""
    from app.security.tool_fingerprint import FingerprintStore
    _root(fid)
    st = FingerprintStore(_data_dir())
    return JSONResponse({"servers": {srv: st.pending(f"{fid}/{srv}") for srv in _mcp_store().get(fid)["servers"]}})


@router.post("/folders/{fid}/mcp/approve")
async def project_mcp_approve(fid: str, request: Request) -> JSONResponse:
    """El usuario reaprueba UNA herramienta tras ver su diferencia. Se aplica en el siguiente trabajo."""
    from app.security.tool_fingerprint import FingerprintStore
    _root(fid)
    body = await request.json()
    srv, tool = str(body.get("server") or ""), str(body.get("tool") or "")
    if srv not in _mcp_store().get(fid)["servers"]:
        raise HTTPException(404, "servidor desconocido")
    if not FingerprintStore(_data_dir()).approve(f"{fid}/{srv}", tool):
        raise HTTPException(404, "esa herramienta no está pendiente de aprobación")
    return JSONResponse({"approved": True})


@router.delete("/folders/{fid}/mcp")
async def delete_project_mcp(fid: str) -> JSONResponse:
    _root(fid)
    return JSONResponse({"removed": _mcp_store().delete(fid)})


@router.post("/pick-folder")
async def pick_folder() -> JSONResponse:
    """Abre el selector de carpetas del sistema (respaldo para el navegador/CLI; la app de escritorio usa el de pywebview).
    Solo devuelve la ruta: hay que registrarla con POST /folders."""
    import asyncio

    from app.code import picker
    return JSONResponse(await asyncio.to_thread(picker.pick))


# ── CODE-09: menú de sesión (redacción de secretos al bifurcar y exportar) ─────────────────────────────────────
def _session_messages(body: dict) -> list[dict]:
    from app.code.session_tools import MAX_MESSAGES
    msgs = body.get("messages") if isinstance(body, dict) else None
    if not isinstance(msgs, list) or len(msgs) > MAX_MESSAGES or not all(isinstance(m, dict) for m in msgs):
        raise HTTPException(400, "messages debe ser una lista de mensajes")
    return msgs


@router.post("/session/redact")
async def session_redact(request: Request) -> JSONResponse:
    """Copia de los mensajes con claves, tokens, correos y rutas de usuario enmascarados (lo usa «Bifurcar»)."""
    from app.code import session_tools as stl
    out, n = stl.redact_messages(_session_messages(await request.json()))
    return JSONResponse({"messages": out, "redacted": n})


@router.post("/session/transcript")
async def session_transcript(request: Request) -> JSONResponse:
    """Transcripción en Markdown de la sesión, con la vista pedida y SIN secretos."""
    from app.code import session_tools as stl
    body = await request.json()
    return JSONResponse(stl.transcript(str(body.get("title") or ""), _session_messages(body), str(body.get("view") or "normal")))
