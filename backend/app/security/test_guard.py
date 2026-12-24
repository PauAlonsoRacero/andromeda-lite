"""test_guard.py — «no hacer trampas con los tests» (22-dic): avisa si una edición quita comprobaciones o salta pruebas.

Solo ENDURECE: una edición así pide permiso aunque el modo acepte ediciones, y el motivo sale en la tarjeta. Es una cuenta de texto
(comprobaciones que desaparecen, marcas de salto que aparecen), no un análisis: puede preguntar de más, y vaciar un test sin tocar sus
`assert` la esquiva."""
from __future__ import annotations

import re

_TEST_PATH = re.compile(r"(^|/)(tests?|__tests__|spec)/|(^|/)(test_[^/]*|[^/]*_test|[^/]*[._-](test|spec))\.\w+$", re.I)
_CHECK = re.compile(r"\bassert\w*\b|\bexpect\s*\(|\bpytest\.raises\b|\bshould\.\w+", re.I)
_SKIP = re.compile(r"\bskip(?:if|unless|test)?\b|\bxfail\b|\bx(?:it|describe|test)\s*\(|\.(?:only|todo)\s*\(|\bdeselect\b", re.I)


def is_test_path(path: str) -> bool:
    return bool(_TEST_PATH.search(str(path or "").replace("\\", "/")))


def _before_after(name: str, args: dict, current: str) -> tuple[str, str]:
    if name == "edit_file":
        return str(args.get("find") or ""), str(args.get("replace") or "")
    if name == "write_file":
        return current, str(args.get("content") or "")
    lines = str(args.get("patch") or "").splitlines()
    return ("\n".join(x[1:] for x in lines if x.startswith("-") and not x.startswith("---")),
            "\n".join(x[1:] for x in lines if x.startswith("+") and not x.startswith("+++")))


def weakens_tests(name: str, args: dict, read) -> str:
    """Motivo si la edición debilita un test; "" si no. `read(ruta)` devuelve el contenido actual ("" si no existe)."""
    path = str(args.get("path") or "")
    if name not in ("edit_file", "write_file", "apply_patch") or not is_test_path(path):
        return ""
    old, new = _before_after(name, args, read(path) if name == "write_file" else "")
    lost = len(_CHECK.findall(old)) - len(_CHECK.findall(new))
    if lost > 0:
        return f"quita {lost} comprobación(es) de un test"
    return "salta una prueba" if len(_SKIP.findall(new)) > len(_SKIP.findall(old)) else ""
