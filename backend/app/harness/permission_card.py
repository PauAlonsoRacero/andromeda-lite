"""permission_card.py — CODE-05: tarjeta de aprobación estructurada (destino y argumentos exactos, sin recortar).

La tarjeta es lo que ve el usuario antes de decidir; su `fingerprint` es el mismo que el motor compara después con lo que se ejecuta
(`PermissionEngine.verify_shown`). No se recorta nada relevante para la decisión: el diff, el comando y los argumentos van completos
(la interfaz los muestra con desplazamiento, no con «…»).
"""
from __future__ import annotations

import json
from urllib.parse import urlparse

_FILE_TOOLS = {"write_file", "edit_file", "apply_patch", "copy", "move", "delete", "mkdir"}
_NET_TOOLS = {"fetch_url", "web_search"}
_CMD_TOOLS = {"run_command", "run_cli", "cli", "run_code", "python_exec"}


def _risk(engine, name: str) -> str:
    from app.security.tool_risk import riesgo_declarado
    tool = engine.registry.get(name)
    return riesgo_declarado(tool) if tool is not None else "unknown"


def _destination(engine, name: str, args: dict) -> dict:
    if name in _FILE_TOOLS:
        raw = str(args.get("dst") or args.get("path") or "")
        rel = engine._dentro(raw)                                                       # noqa: SLF001 — misma normalización que decide()
        from app.agent.permissions import _fuera
        d = {"kind": "file", "value": rel, "inside_workspace": not _fuera(rel)}
        if args.get("src"):
            d["source"] = engine._dentro(str(args["src"]))                              # noqa: SLF001
        return d
    if name in _NET_TOOLS:
        url = str(args.get("url") or args.get("query") or "")
        return {"kind": "network", "value": url, "host": (urlparse(url).hostname or "") if name == "fetch_url" else ""}
    if name in _CMD_TOOLS:
        return {"kind": "command", "value": str(args.get("command") or args.get("code") or "")}
    return {"kind": "other", "value": name}


def build_card(engine, name: str, args: dict, reason: str) -> dict:
    args = args if isinstance(args, dict) else {}
    dest = _destination(engine, name, args)
    kind = {"file": "file", "network": "network", "command": "command"}.get(dest["kind"], "other")
    card = {
        "tool": name, "kind": kind, "risk": _risk(engine, name), "reason": reason, "destination": dest,
        "args": json.loads(json.dumps(args, ensure_ascii=False, default=str)),
        "fingerprint": engine.fingerprint(name, args), "truncated": False,
    }
    if kind == "command":
        card["command"] = dest["value"]
    if kind == "file":
        card["diff"] = engine.preview(name, args)                                       # diff unificado completo (write_file) o la edición literal
    com = engine._commitment(name, args) if hasattr(engine, "_commitment") else None    # noqa: SLF001 — NEW-42
    if com is not None:
        card["kind"] = "commitment"
        card["risk"] = "commitment"
        card["commitment"] = com.commitment.as_card()                                   # texto exacto, destinatarios e importe completos
    return card
