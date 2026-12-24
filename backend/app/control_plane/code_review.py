"""control_plane/code_review.py — «Revisión» de una conversación de Andromeda Code: solo los turnos, archivos, hallazgos y comprobaciones
de ese hilo. El diff de cada turno y sus acciones siguen siendo las rutas de `routes/code.py`; aquí se reúne qué hay que revisar.
"""
from __future__ import annotations

import re

from app.data.thread_data import ThreadData

_EXIT = re.compile(r"código de salida (-?\d+)")
MAX_TURNS = 40


def _test_command(args) -> str:
    """El comando si es una comprobación conocida (pruebas, lint, tipos…)."""
    from app.agent.verify_step import classify
    command = args.get("command") if isinstance(args, dict) else None
    if not isinstance(command, str):
        return ""
    argv, _ = classify(command, from_user=False)
    return command.strip()[:300] if argv else ""


def receipts(events: list[dict]) -> list[dict]:
    """Comprobaciones que se ejecutaron de verdad en un turno. De un mismo comando cuenta la última vez."""
    out: dict[str, dict] = {}
    for e in events:
        if e.get("type") == "tool" and e.get("name") == "run_command" and (command := _test_command(e.get("args"))):
            found = _EXIT.search(str(e.get("result") or ""))
            state = "unknown" if found is None else "passed" if found.group(1) == "0" else "failed"
            out.pop(command, None)
            out[command] = {"name": command, "state": state, "detail": str(e.get("result") or "")[-1500:]}
        elif e.get("type") == "verify_report" and e.get("status") in ("verified", "failed", "assumed"):
            state = {"verified": "passed", "failed": "failed"}.get(e["status"], "unknown")
            out["verify"] = {"name": "verify", "state": state, "detail": str(e.get("footer") or "")}
        elif e.get("type") == "page_check":
            out.pop("page " + str(e.get("target")), None)
            out["page " + str(e.get("target"))] = {"name": "browser", "state": e.get("state"), "detail": str(e.get("detail") or ""), "target": str(e.get("target") or "")[:200],
                                                   "shots": e.get("shots") or {}}
    return list(out.values())


def save_receipts(data: ThreadData, conv: str, cp: int | None, events: list[dict]) -> int:
    rows = receipts(events)
    for r in rows:
        data.add_check(conv, cp, r["name"], r["state"], r["detail"], **{k: r[k] for k in ("target", "shots") if k in r})
    return len(rows)


def save_review(data: ThreadData, conv: str, cp: int | None, report: dict, source: str = "revisor") -> None:
    """Lo que encontró el revisor independiente (vacío = no encontró nada, y también se dice)."""
    findings = list(report.get("findings") or [])
    data.add_findings(conv, cp, source, findings)
    data.add_check(conv, cp, source, "failed" if any(f.get("severity") == "high" for f in findings) else "passed",
                   str(report.get("summary") or ""), findings=len(findings))


def save_bug_pass(data: ThreadData, conv: str, cp: int | None, workspace) -> int:
    """Pasada de fallos sobre lo que ha cambiado el turno, tal como queda al final. Sin cambios no deja recibo."""
    from app.harness.bug_pass import report, scan, workspace_reader
    from app.harness.turn_changes import turn_changes
    changes = turn_changes(workspace)
    if not changes:
        return 0
    found = scan(changes, workspace_reader(workspace.root))
    save_review(data, conv, cp, report(found), "bugbot")
    return len(found)


def overview(store, data: ThreadData, conv: str) -> dict:
    """`store`: historial de versiones de la carpeta donde trabaja el hilo."""
    turns, files = [], {}
    rows = [r for r in store.checkpoints(conv, limit=MAX_TURNS) if r["files"]]
    irreversible = store.irreversible_counts([r["id"] for r in rows])
    for r in rows:
        paths = list(dict.fromkeys(c["path"] for c in store.changes(r["id"])))
        turns.append({"cp": r["id"], "label": r["label"], "turn": r["turn"], "created": r["created"], "files": paths[:200],
                      "irreversible": irreversible.get(r["id"], 0)})
        for p in paths:
            files.setdefault(p, r["id"])                                # el turno más reciente que lo tocó
    findings = data.findings(conv)
    return {"conv": conv, "turns": turns, "files": [{"path": p, "cp": cp} for p, cp in files.items()], "findings": findings,
            "checks": data.checks(conv), "open": sum(1 for f in findings if f["state"] == "open")}
