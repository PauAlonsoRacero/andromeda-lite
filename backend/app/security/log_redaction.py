"""Redacción de rutas personales y secretos en informes y errores."""

import os
import re
from pathlib import Path

_SECRETS = [
    (re.compile(r"\bsk-[A-Za-z0-9_\-]{16,}"), "[oculto]"),
    (re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._\-]+"), "[oculto]"),
    (re.compile(r"(?i)(authorization|x-andromeda-token|api[_-]?key|token|password|secret)(\s*[:=]\s*)\S+"), r"\1\2[oculto]"),
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}"), "[oculto]"),
]


def sanitize(text: str, home: str | None = None) -> str:
    from app.security.credentials import scrub                 # P71
    out = scrub(str(text))
    for h in {home or str(Path.home()), os.path.expanduser("~")}:
        if h and len(h) > 1:
            out = out.replace(h, "~")
    for rx, rep in _SECRETS:
        out = rx.sub(rep, out)
    return out
