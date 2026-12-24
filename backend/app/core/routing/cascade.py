"""cascade.py — verificadores de resultado; si una tarea VERIFICABLE falla, se sube COMO MÁXIMO un nivel (P23)."""
from __future__ import annotations

import ast
import json
import re

LEVELS = ["low", "mid", "high", "ultra"]


def verify(kind: str, output: str, *, sources: list[str] | None = None) -> tuple[bool, str]:
    if kind == "json":
        try:
            json.loads(re.sub(r"^```(json)?|```$", "", (output or "").strip()).strip())
            return True, "JSON válido"
        except ValueError as exc:
            return False, f"JSON inválido: {exc}"
    if kind == "python":
        m = re.search(r"```(?:python)?\n(.*?)```", output or "", re.S)
        try:
            ast.parse(m.group(1) if m else output)
            return True, "Python compila"
        except SyntaxError as exc:
            return False, f"Python no compila: {exc.msg} (línea {exc.lineno})"
    if kind == "citations":
        citas = set(re.findall(r"\[(\d+)\]", output or ""))
        malas = [c for c in citas if not sources or int(c) < 1 or int(c) > len(sources)]
        return (not malas, "citas válidas" if not malas else f"citas inexistentes: {', '.join(sorted(malas))}")
    return True, "no verificable"


def next_level(level: str, available: set[str] | None = None) -> str | None:
    """Un solo escalón hacia arriba (si existe y está disponible)."""
    i = LEVELS.index(level)
    if i + 1 >= len(LEVELS):
        return None
    sig = LEVELS[i + 1]
    return sig if not available or sig in available else None
