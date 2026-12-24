"""core/command_classifier.py — clasificador MÍNIMO de comandos destructivos (versión autocontenida de lo que AND-246 pediría; AND-246 no existe en este repo).

NO ejecuta nada. Reutiliza `agent.commands.assess_command` (bloqueos duros y avisos ya existentes) y añade patrones destructivos que esa
función solo avisaba o ignoraba. Veredictos: `allow` | `confirm` (pide confirmación; en modo no interactivo pasa a aviso) | `block` (bloqueo duro).
"""
from __future__ import annotations

import re
from app.platform_support import cmdline

_CONFIRM = [
    (re.compile(r"\brm\s+(-[a-zA-Z]*[rR][a-zA-Z]*|--recursive)\b"), "borrado recursivo"),
    (re.compile(r"\bgit\s+(reset\s+--hard|clean\s+-[a-z]*f|checkout\s+--\s|push\s+(.*\s)?(-f|--force)\b|branch\s+-D)"), "git descarta trabajo"),
    (re.compile(r"\b(drop|truncate)\s+(table|database|schema)\b", re.I), "SQL destructivo"),
    (re.compile(r"\bdelete\s+from\s+\w+\s*(;|$)", re.I), "DELETE sin WHERE"),
    (re.compile(r"\b(mkfs|fdisk|parted|shred|wipefs)\b"), "altera discos"),
    (re.compile(r">\s*/dev/(sd|nvme|disk)"), "escribe sobre un dispositivo"),
    (re.compile(r"\bdocker\s+(system\s+prune|volume\s+(rm|prune)|rm\s+-f)"), "borra datos de Docker"),
    (re.compile(r"\bkubectl\s+delete\b"), "borra recursos de Kubernetes"),
    (re.compile(r"\b(del|rd|rmdir)\s+(/s|/q)", re.I), "borrado recursivo (Windows)"),
    (re.compile(r"\bRemove-Item\b.*-Recurse", re.I), "borrado recursivo (PowerShell)"),
]


def classify_command(command: str) -> dict:
    """{'verdict': allow|confirm|block, 'reasons': [..]} para una línea de comando (texto)."""
    reasons_block: list[str] = []
    reasons: list[str] = []
    try:
        argv = cmdline.split(command)
    except ValueError:
        argv = command.split()
    if argv:
        from app.execution.commands import assess_command
        a = assess_command(argv)
        reasons_block += a["blocked"]
    for rx, why in _CONFIRM:
        if rx.search(command):
            reasons.append(why)
    if reasons_block:
        return {"verdict": "block", "reasons": reasons_block + reasons}
    if reasons:
        return {"verdict": "confirm", "reasons": reasons}
    return {"verdict": "allow", "reasons": []}
