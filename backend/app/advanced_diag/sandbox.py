"""ADV-DIAG · Ejecuta el código que escribe un modelo en la batería «Código».

Solo se llega aquí si el código pasó code_is_safe() (lista PERMITIDA de módulos, sin getattr/__builtins__/eval/open). Además: el aislamiento
de Lite si existe (Seatbelt en macOS, bwrap en Linux: sin red y solo lectura), intérprete del sistema en modo aislado (-I -S), entorno vacío,
carpeta temporal, 5 s de tiempo y, en macOS/Linux, límites de CPU y memoria. Sin Python en el sistema
(la app empaquetada no trae intérprete propio para esto), la prueba se marca «no evaluable» en vez de fallar.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile


def find_python() -> str | None:
    if not getattr(sys, "frozen", False):
        return sys.executable
    try:
        from app.platform_support import paths
        for c in ("python3", "python"):
            p = paths.path_search(c)
            if p:
                return p
    except Exception:  # noqa: BLE001
        pass
    return shutil.which("python3") or shutil.which("python")


def _limits() -> None:  # pragma: no cover — se ejecuta en el hijo
    import resource
    resource.setrlimit(resource.RLIMIT_CPU, (5, 5))
    try:
        resource.setrlimit(resource.RLIMIT_AS, (512 * 1024 * 1024, 512 * 1024 * 1024))
    except (ValueError, OSError):
        pass


class NoPython(Exception):
    pass


def run_python(code: str, timeout: float = 5.0) -> tuple[bool, str]:
    py = find_python()
    if not py:
        raise NoPython("no hay Python en el sistema")
    with tempfile.TemporaryDirectory(prefix="adv-code-") as d:
        f = os.path.join(d, "t.py")
        with open(f, "w", encoding="utf-8") as fh:
            fh.write(code)
        argv = [py, "-I", "-S", f]
        try:                                              # 13-dic (auditoría): además, el aislamiento de Lite (sin red, sin escribir fuera)
            from pathlib import Path

            from app.execution import sandbox as _asb
            if _asb.detect().available and _asb.policy() != "off":
                argv = _asb.wrap_argv(argv, Path(d), network=False, read_only=True)
        except Exception:  # noqa: BLE001 — sin aislamiento disponible quedan los límites de abajo y la lista permitida
            pass
        try:
            p = subprocess.run(argv, cwd=d, env={"PATH": "/usr/bin:/bin", "PYTHONIOENCODING": "utf-8"}, capture_output=True, text=True,  # noqa: S603
                               timeout=timeout, preexec_fn=_limits if os.name == "posix" else None)  # noqa: PLW1509
        except subprocess.TimeoutExpired:
            return False, "superó 5 s"
        if p.returncode == 0 and p.stdout.strip().endswith("OK"):
            return True, "pasa las pruebas"
        err = (p.stderr.strip().splitlines() or ["sin salida"])[-1]
        return False, err[:160]
