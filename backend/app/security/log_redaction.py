"""Redacción de rutas personales y secretos en informes y errores."""

import os
import re
from pathlib import Path

from app.security.secret_patterns import hide

# Más amplio que la lista común: en un registro es preferible tapar de más.
_SUELTOS = [
    (re.compile(r"(?i)\bBearer\s+(?!\[oculto)[A-Za-z0-9._\-]+"), "[oculto]"),
    (re.compile(r"(?i)(authorization|x-andromeda-token|api[_-]?key|token|password|secret)(\s*[:=]\s*)(?!\[oculto)\S+"), r"\1\2[oculto]"),
]


def sanitize(text: str, home: str | None = None) -> str:
    from app.security.credentials import scrub                 # P71
    out = scrub(str(text))
    for h in {home or str(Path.home()), os.path.expanduser("~")}:
        if h and len(h) > 1:
            out = out.replace(h, "~")
    out = hide(out)
    for rx, rep in _SUELTOS:
        out = rx.sub(rep, out)
    return out
