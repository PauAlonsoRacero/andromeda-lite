"""facts.py — datos EXACTOS de una conversación de agente, extraídos sin modelo (§6.2-2 del prompt 1.4).

Un resumen escrito por un modelo local pequeño pierde o inventa detalles. Lo mecánico (qué archivos se tocaron, qué
comandos se ejecutaron, qué falló) se saca directamente del registro de llamadas a herramientas, que es literal.
Solo cubre el modo NATIVO (mensajes `tool_calls` + `role=tool`); en los otros modos no hay estructura fiable y no se inventa.
"""
from __future__ import annotations

FACTS_HEADER = "Datos exactos (extraídos sin modelo):"
_WRITE = {"write_file": ("path",), "edit_file": ("path",), "apply_patch": ("path",), "delete": ("path",), "copy": ("dst",), "move": ("dst",)}
_READ = {"read_file": ("path",)}
MAX_FILES, MAX_CMDS, MAX_ERRS, CMD_CHARS, ERR_CHARS = 12, 8, 6, 100, 140


def _uniq(items: list[str], cap: int) -> list[str]:
    seen, out = set(), []
    for x in items:
        if x and x not in seen:
            seen.add(x)
            out.append(x)
    return out[-cap:]                 # lo más reciente importa más que lo primero


def _args(call: dict) -> dict:
    a = (call.get("function") or {}).get("arguments")
    return a if isinstance(a, dict) else {}


def extract_facts(messages: list[dict]) -> dict:
    written, read, cmds, errs = [], [], [], []
    pend: list[str] = []                                   # nombres de las llamadas del último assistant, en orden
    for m in messages:
        role = m.get("role")
        if role == "assistant" and m.get("tool_calls"):
            pend = []
            for c in m["tool_calls"]:
                name = (c.get("function") or {}).get("name") or ""
                pend.append(name)
                a = _args(c)
                for key in _WRITE.get(name, ()):
                    if isinstance(a.get(key), str):
                        written.append(a[key])
                for key in _READ.get(name, ()):
                    if isinstance(a.get(key), str):
                        read.append(a[key])
                if name == "run_command" and isinstance(a.get("command"), str):
                    cmds.append(" ".join(a["command"].split())[:CMD_CHARS])
        elif role == "tool":
            name = m.get("tool_name") or (pend.pop(0) if pend else "herramienta")
            txt = str(m.get("content") or "").lstrip()
            if txt.startswith("Error"):
                errs.append(f"{name} → {' '.join(txt.split())[:ERR_CHARS]}")
    written = _uniq(written, MAX_FILES)
    return {"written": written, "read": [p for p in _uniq(read, MAX_FILES) if p not in written],
            "commands": _uniq(cmds, MAX_CMDS), "errors": _uniq(errs, MAX_ERRS)}


def render_facts(f: dict) -> str:
    """Texto para el bloque de resumen; vacío si no hay nada que decir (no se añade ruido)."""
    lines = []
    if f["written"]:
        lines.append("- Archivos modificados: " + ", ".join(f["written"]))
    if f["read"]:
        lines.append("- Archivos leídos: " + ", ".join(f["read"]))
    if f["commands"]:
        lines.append("- Comandos: " + "; ".join(f"`{c}`" for c in f["commands"]))
    if f["errors"]:
        lines.append("- Errores: " + " | ".join(f["errors"]))
    return (FACTS_HEADER + "\n" + "\n".join(lines)) if lines else ""
