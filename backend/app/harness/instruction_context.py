"""core/instruction_context.py — PMN-008/PMN-009: qué instrucciones recibirá la próxima tarea de un proyecto (SOLO LECTURA).

Reúne, con las mismas funciones que usa el prompt real (`projects.agents_md`, `conventions.block_info`, `instructions.
load_instructions`, `project_memory.read`), cada capa de instrucciones con su procedencia, su recorte y su huella, y construye el
snapshot del contrato (`instructions.build_snapshot`). No modifica datos, no ejecuta nada y no concede nada: el texto de las
instrucciones es contenido, no autoridad. Los datos de memoria solo se describen (huella/tokens), nunca se muestran aquí.
"""
from __future__ import annotations

import difflib
from pathlib import Path

from app.workspace import instructions as ins
from app.memory import conventions as cv
from app.memory import project_store as ps
from app.memory import projects as pj

VIEW_TEXT_MAX = 6000
PLANTILLA = ("## Objetivo\n\n## Criterios de entrega\n\n## Estilo\n\n## Verificación\n\n## Límites (nunca / sin mi aprobación)\n")
MODES = ("chat", "agent")


def _scrub(t: str) -> str:
    try:
        from app.security.credentials import scrub
        return scrub(t)
    except Exception:                                       # noqa: BLE001
        return t


def _stale(stored: str, client: str | None) -> bool | None:
    """None si el navegador no envió nada. True si lo que envió no contiene las instrucciones del almacén (revisión vieja)."""
    if client is None:
        return None
    s = (stored or "").strip()
    return bool(s) and s not in client


def collect(pid: str, *, mode: str = "chat", user_instructions: str = "", prompt: str = "", trust=None,
            user_dir: Path | None = None, use_claude_files: bool = False) -> tuple[list[dict], dict]:
    """(secciones, proyecto). Lanza ProjectError si el proyecto no existe."""
    if mode not in MODES:
        raise pj.ProjectError("modo no válido")
    p = ps.get(pid)
    if p is None:
        raise pj.ProjectError("no existe")
    sec: list[dict] = []
    ui = (user_instructions or "").strip()[:8000]
    if ui:
        sec.append(ins.make_section("user_global", "ajustes/usuario", ui))
    stored = p.get("instructions") or ""
    if stored.strip():
        sec.append(ins.make_section("project_instructions", f"project.json#r{p.get('revision', 1)}", stored.strip()))
    ag = pj.agents_md(pid, prompt)
    if ag["text"]:
        sec.append(ins.make_section("workspace_file", "AGENTS.md (proyecto)", ag["text"], truncated=bool(ag["truncated"]),
                                    extra={"files": ag["sources"]}))
    root = pj.project_root(pid)
    if mode == "agent":
        if trust is None:
            from app.agent.permissions import TrustStore
            trust = TrustStore(pj._data_dir() / "trust.json")
        i = ins.load_instructions(root, trust=trust, user_dir=user_dir, use_claude_files=use_claude_files)
        if not i.trusted:
            sec.append(ins.make_section("workspace_file", "ANDROMEDA.md/AGENTS.md", "", included=False, trusted=False,
                                        reason="folder_untrusted", extra={"warning": i.warning}))
        elif i.text:
            dup = "AGENTS.md" in i.sources and bool(ag["text"])
            sec.append(ins.make_section("workspace_file", ", ".join(i.sources), i.text, truncated=i.truncated,
                                        reason="duplicate_agents_md" if dup else "",
                                        extra={"dropped_critical": i.dropped_critical, "kept_critical": i.kept_critical,
                                               "needs_shortening": i.needs_shortening, "warning": i.warning,
                                               "verify_command_declared": bool(i.verify)}))
        for r in i.rules:
            sec.append(ins.make_section("scoped_rules", f".andromeda/rules/{r.name}", r.body, included=False,
                                        reason="solo_al_tocar_archivos_que_coinciden", extra={"paths": r.paths}))
    elif (root / ins.PRIMARY).is_file():
        sec.append(ins.make_section("workspace_file", ins.PRIMARY, "", included=False, reason="chat_no_carga_andromeda_md"))
    cb = cv.block_info(pid)
    if cb["text"]:
        sec.append(ins.make_section("imported_conventions", "conventions.json", cb["text"], truncated=cb["truncated"],
                                    extra={"dropped_critical": cb["dropped_critical"], "imports": cb["sources"]}))
    from app.memory import project_memory as pm
    mem = pm.read(pid).strip()
    if mem:
        sec.append(ins.make_section("project_memory", "memory.md", mem, data_only=True))
    return sec, p


def snapshot_for_run(pid: str, *, mode: str = "chat", user_instructions: str = "", prompt: str = "", client_instructions: str | None = None,
                     trust=None, user_dir: Path | None = None, use_claude_files: bool = False) -> dict:
    """Snapshot (versión + huellas, SIN texto) que una ejecución debe guardar al arrancar."""
    sec, p = collect(pid, mode=mode, user_instructions=user_instructions, prompt=prompt, trust=trust, user_dir=user_dir,
                     use_claude_files=use_claude_files)
    sf = ins.security_fingerprint(pj._data_dir())
    return ins.build_snapshot(sec, project_id=pid, project_revision=int(p.get("revision") or 1), security_fingerprint=sf,
                              client_stale=_stale(p.get("instructions") or "", client_instructions))


def _view(s: dict) -> dict:
    v = {k: val for k, val in s.items() if k != "text"}
    if s.get("data_only") or not s["included"] and not s["text"]:
        v["text"] = ""
        v["text_hidden"] = bool(s.get("data_only"))
    else:
        t = _scrub(s["text"])
        v["text"] = t[:VIEW_TEXT_MAX]
        v["text_cut"] = len(t) > VIEW_TEXT_MAX
    return v


def preview(pid: str, *, mode: str = "chat", user_instructions: str = "", prompt: str = "", client_instructions: str | None = None,
            snapshot_hash: str | None = None, num_ctx: int | None = None, trust=None, user_dir: Path | None = None,
            use_claude_files: bool = False) -> dict:
    """«Qué recibirá la próxima tarea»: secciones reales, excluidas/recortadas, tokens, conflictos y si una ejecución viva
    (snapshot_hash) está desactualizada. Solo lectura."""
    sec, p = collect(pid, mode=mode, user_instructions=user_instructions, prompt=prompt, trust=trust, user_dir=user_dir,
                     use_claude_files=use_claude_files)
    sf = ins.security_fingerprint(pj._data_dir())
    snap = ins.build_snapshot(sec, project_id=pid, project_revision=int(p.get("revision") or 1), security_fingerprint=sf,
                              client_stale=_stale(p.get("instructions") or "", client_instructions))
    out = {"mode": mode, "snapshot": snap, "sections": [_view(s) for s in sorted(sec, key=lambda x: (x["rank"], x["source"]))],
           "excluded": [{"layer": s["layer"], "source": s["source"], "reason": s["reason"]} for s in sec if not s["included"]],
           "truncated": [{"layer": s["layer"], "source": s["source"]} for s in sec if s["included"] and s["truncated"]],
           "template": PLANTILLA}
    if mode == "chat" and num_ctx:                # en chat las instrucciones viajan en el bloque `rag` con tope de ContextBudget
        from app.core.budget import ContextBudget
        cap = ContextBudget(int(num_ctx)).caps({})["rag"]
        usado = sum(s["tokens"] for s in sec if s["included"] and s["layer"] != "project_memory" and s["layer"] != "user_global")
        out["budget"] = {"num_ctx": int(num_ctx), "rag_cap_tokens": cap, "instruction_tokens": usado, "over_budget": usado > cap}
        if usado > cap:
            snap["warnings"].append("over_budget")
    if snapshot_hash:
        out["live"] = {"snapshot_hash": snapshot_hash, "current_hash": snap["hash"], "stale": snapshot_hash != snap["hash"],
                       "note": "Una ejecución en curso conserva el snapshot con el que arrancó; los cambios aplican a las tareas nuevas. "
                               "Un cambio de seguridad se aplica además a las acciones aún pendientes."}
    return out


def analyze_edit(pid: str, instructions: str, revision: int) -> dict:
    """Editor con revisión y diff: compara el texto propuesto con el guardado, avisa de conflicto de revisión y analiza el
    contrato (restricciones, conflictos, intentos de conceder, límite de 20000). No guarda nada."""
    p = ps.get(pid)
    if p is None:
        raise pj.ProjectError("no existe")
    texto = str(instructions or "")
    tope = ps.CAMPOS["instructions"]
    guardado = p.get("instructions") or ""
    diff = "\n".join(difflib.unified_diff(guardado.splitlines(), texto.splitlines(), "guardado", "propuesto", lineterm=""))
    sec = [ins.make_section("project_instructions", "propuesto", texto)]
    snap = ins.build_snapshot(sec, project_id=pid, project_revision=int(p.get("revision") or 1))
    from app.security import plain_rules
    sug = []
    for c in ins.critical_lines(texto)[:20]:
        r = plain_rules.compile_rule(c)
        if r.ok and r.rule.get("action") in ("deny", "ask"):
            sug.append({"text": c, "action": r.rule["action"], "translation": r.translation, "fingerprint": r.fingerprint})
    return {"revision": int(p.get("revision") or 1), "conflict": int(revision) != int(p.get("revision") or 1),
            "chars": len(texto), "max_chars": tope, "over_limit": len(texto) > tope, "tokens": ins.tokens_of(texto),
            "diff": diff, "changed": texto != guardado, "critical_lines": ins.critical_lines(texto),
            "conflicts": snap["conflicts"], "grants_ignored": snap["grants_ignored"],
            "suggested_rules": sug,
            "note": "Estas líneas son directrices recordadas, no política ejecutable. Para restringir de verdad, activa una regla "
                    "(botón «Restringir») desde Reglas: el texto por sí solo nunca concede ni bloquea herramientas."}


def api_preview(pid: str, body: dict, data_dir: Path | None = None) -> dict:
    """Cuerpo de POST /api/projects/{id}/context-preview → preview(). Valida y acota la entrada (la ruta solo llama a esto).
    {mode?, user_instructions?, prompt?, client_instructions?, snapshot_hash?, num_ctx?}"""
    b = body if isinstance(body, dict) else {}
    cli = b.get("client_instructions")
    try:
        nctx = int(b.get("num_ctx") or 0) or None
    except (TypeError, ValueError):
        nctx = None
    base = Path(data_dir) if data_dir else pj._data_dir()
    from app.agent.permissions import TrustStore
    return preview(pid, mode=str(b.get("mode") or "chat"), user_instructions=str(b.get("user_instructions") or "")[:8000],
                   prompt=str(b.get("prompt") or "")[:2000], client_instructions=None if cli is None else str(cli)[:20_000],
                   snapshot_hash=(str(b.get("snapshot_hash") or "")[:64] or None), num_ctx=nctx,
                   trust=TrustStore(base / "trust.json"), user_dir=base, use_claude_files=bool(b.get("use_claude_files")))
