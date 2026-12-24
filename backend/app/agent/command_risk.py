"""command_risk.py — modo «auto»: qué comandos son de riesgo BAJO y pueden ejecutarse sin preguntar. Todo lo demás pregunta como siempre.

Clasificador determinista, sin modelo. Riesgo bajo =
  · leer el proyecto (ls, cat, grep, git status/diff/log…) o pedir una versión;
  · una comprobación conocida (pruebas, lint, tipos) sin arreglos automáticos;
y además: sin ningún aviso de `assess_command`, en primer plano y con aislamiento completo de archivos y red en este equipo.
Quien llama ya ha aplicado lo que manda más: bloqueos, política, reglas, contenido externo y pruebas debilitadas.
"""
from __future__ import annotations

FULL_ISOLATION = ("bwrap", "seatbelt", "appcontainer")
_READERS = frozenset({"ls", "dir", "pwd", "cat", "head", "tail", "wc", "grep", "egrep", "fgrep", "rg", "find", "diff", "cmp", "stat", "file", "tree",
                      "basename", "dirname", "du", "type"})
_FIXERS = ("--fix", "--fix-only", "--unsafe-fixes", "--write", "--in-place", "-u", "--update-snapshot", "--updatesnapshot", "--snapshot-update")
_FORMATTERS = ("format", "fmt", "black", "isort")


def isolated() -> bool:
    from app.execution import sandbox
    info = sandbox.detect()
    return bool(info.available and info.kind in FULL_ISOLATION and sandbox.blocked_by_policy(info) is None and not sandbox.network_allowed())


def low_risk(command: str, argv: list[str], cwd=None) -> str | None:
    """Motivo si el comando es de riesgo bajo; None si hay que preguntar."""
    import os
    from app.agent.verify_step import classify
    from app.execution import cli_runner
    if not argv or not isolated():
        return None
    exe = os.path.basename(argv[0].replace("\\", "/")).lower().removesuffix(".exe")
    rest = [a.lower() for a in argv[1:]]
    if argv[0] != os.path.basename(argv[0]):                 # `./ls` o una ruta: no es el programa que parece
        return None
    if exe in _READERS or (len(rest) == 1 and rest[0] in ("--version", "-version")):
        return "solo lee"
    if exe == "git":
        return "solo lee" if cli_runner.decide(command, cwd=cwd)[0] == "allow" else None
    if any(a.split("=")[0] in _FIXERS or a in _FORMATTERS for a in rest):
        return None
    return "comprobación del proyecto" if classify(command, from_user=False)[0] is not None else None
