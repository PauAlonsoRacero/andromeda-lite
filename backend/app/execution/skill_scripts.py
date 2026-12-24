"""execution/skill_scripts.py — ejecutar un script de `scripts/` de una skill (1.2). Un solo camino para el agente y para las evaluaciones.

El script corre sobre una COPIA de la skill en una carpeta temporal que se borra al terminar: no puede tocar la skill instalada ni el
proyecto. Solo ve lo que se le da en `inputs/` (copias). Con `offline=True` va sin red, y si el equipo no puede aislarla no se ejecuta.
"""
from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

MAX_INPUTS, MAX_INPUT_BYTES = 10, 20 * 1024 * 1024
TIMEOUT_S = 60.0


def interpreter(rel: str) -> list[str]:
    """Intérprete por extensión y sistema. En Windows no suele existir `python3`: se prueba `python` y el lanzador `py`."""
    ext = Path(rel).suffix.lower()
    if ext == ".sh":
        return ["sh"]
    if ext != ".py":
        raise ValueError(f"tipo de script no admitido: {ext or 'sin extensión'} (solo .py y .sh)")
    if os.name == "nt":
        for exe, extra in (("python", []), ("py", ["-3"])):
            if shutil.which(exe):
                return [exe, *extra]
    return ["python3"]


def isolation_available(cwd: Path) -> bool:
    from app.execution import sandbox
    info = sandbox.detect()
    return sandbox.wrap_argv(["x"], Path(cwd), info) != ["x"] and bool(getattr(info, "network_blocked", False))


async def run(folder: Path, rel: str, args: list[str], files: dict[str, bytes] | None = None, *, offline: bool,
              timeout: float = TIMEOUT_S) -> tuple[int | None, str, bool]:
    """(código, salida, expiró). `files`: {nombre: contenido} que aparecen en inputs/."""
    from app.execution import commands
    inter = interpreter(rel)
    folder = Path(folder)
    with tempfile.TemporaryDirectory(prefix="skill-") as tmp:
        copia = Path(tmp) / folder.name
        # SA3-01: los enlaces NO se copian (ni su destino): con symlinks=False el secreto enlazado acababa dentro de la copia legible
        shutil.copytree(folder, copia, symlinks=True,
                        ignore=lambda d, names: [n for n in names if n == "__pycache__" or os.path.islink(os.path.join(d, n))])
        if files:
            (copia / "inputs").mkdir(exist_ok=True)
            for n, b in files.items():
                (copia / "inputs" / Path(n).name).write_bytes(b)
        return await commands.run_argv([*inter, rel, *args], copia, timeout=timeout, skill_net=offline)


def check_output(folder: Path, rel: str, args: list[str], files: dict[str, bytes]) -> tuple[int | None, str]:
    """(código, salida) para las evaluaciones (skills/ablate.py). Sin red si el equipo puede aislarla; si no puede, solo se ejecutan
    skills del producto."""
    import asyncio

    from app.skills import verified
    aislada = isolation_available(folder)
    if not aislada and verified.CONFIG.resolve() not in Path(folder).resolve().parents:
        raise RuntimeError("este equipo no puede aislar el script de una skill ajena: no se ejecuta")
    from app.execution.tools import ToolError
    try:
        code, out, expiro = asyncio.run(run(folder, rel, args, files, offline=aislada))
    except ToolError as exc:                                  # aislamiento ausente o parcial: se dice, no se da por suspendido
        raise RuntimeError(f"no se puede ejecutar el script de comprobación: {exc}") from exc
    return (None if expiro else code), out
