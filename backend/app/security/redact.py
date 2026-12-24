"""share/redact.py — detector de secretos y datos personales ANTES de compartir un chat (maestro 1.2 §11.3.D).

Marca (no borra en silencio): quien comparte ve cada hallazgo y decide. Lo que se detecta:
claves de API conocidas, bloques de clave privada, JWT, `password=`/`token=`, correos y rutas con el nombre de usuario del sistema.
No es exhaustivo: una lista vacía no garantiza que no haya nada sensible.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

_RULES: list[tuple[str, re.Pattern]] = [
    ("clave_api", re.compile(r"\bsk-[A-Za-z0-9_\-]{16,}|\bgh[pousr]_[A-Za-z0-9]{20,}|\bAKIA[0-9A-Z]{16}\b|\bxox[baprs]-[A-Za-z0-9-]{10,}|\bAIza[0-9A-Za-z_\-]{30,}")),
    ("clave_privada", re.compile(r"-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}")),
    ("credencial", re.compile(r"(?i)\b(password|passwd|contraseña|secret|api[_-]?key|token|authorization)\b\s*[:=]\s*[\"']?[^\s\"']{6,}")),
    ("bearer", re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._\-]{16,}")),
    ("correo", re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b")),
    ("ruta_usuario", re.compile(r"(?:/home/|/Users/|[A-Za-z]:\\Users\\)[^/\\\s\"']+")),
]
_HOME = re.compile(r"(?:/home/|/Users/)([^/\s\"']+)|([A-Za-z]:\\Users\\)([^\\\s\"']+)")


@dataclass
class Finding:
    kind: str
    where: str                   # «mensaje 3», «manifest»…
    preview: str                 # enmascarado: nunca el valor completo
    start: int
    end: int

    def as_dict(self) -> dict:
        return self.__dict__.copy()


def _mask(v: str) -> str:
    return (v[:4] + "…" + v[-2:]) if len(v) > 10 else v[:2] + "…"


def find(text: str, where: str = "") -> list[Finding]:
    out: list[Finding] = []
    taken: list[tuple[int, int]] = []
    for kind, rx in _RULES:
        for m in rx.finditer(text or ""):
            if any(a < m.end() and m.start() < b for a, b in taken):          # ya cubierto por una regla anterior (más específica)
                continue
            taken.append((m.start(), m.end()))
            out.append(Finding(kind, where, _mask(m.group(0)), m.start(), m.end()))
    return sorted(out, key=lambda f: f.start)


def rewrite_paths(text: str) -> str:
    """`/home/pau/proyecto/a.py` → `~/proyecto/a.py`; `C:\\Users\\pau\\x` → `~\\x`. Deja el resto de la ruta."""
    t = re.sub(r"(?:/home/|/Users/)[^/\s\"']+", "~", text or "")
    return re.sub(r"[A-Za-z]:\\Users\\[^\\\s\"']+", "~", t)


def mask_all(text: str) -> str:
    """Sustituye cada hallazgo por «[oculto:tipo]». Es lo que se aplica cuando el usuario elige redactar en lugar de enviar tal cual."""
    fs = find(text)
    for f in sorted(fs, key=lambda f: -f.start):
        text = text[:f.start] + f"[oculto:{f.kind}]" + text[f.end:]
    return text


# Solo secretos: correos y rutas de usuario NO se tocan (destruirían datos útiles para la tarea).
_SECRET_KINDS = {"clave_api", "clave_privada", "jwt", "credencial", "bearer"}


def redact_secrets(text: str) -> tuple[str, int]:
    """(texto con secretos → «[oculto:tipo]», nº de ocultados). Falla en seguro: si el redactor falla, no se guarda el original."""
    from app.security.credentials import scrub                 # P71: el valor exacto, aunque no tenga forma de clave
    text = scrub(text)
    fs = [f for f in find(text) if f.kind in _SECRET_KINDS]
    for f in sorted(fs, key=lambda f: -f.start):
        text = text[:f.start] + f"[oculto:{f.kind}]" + text[f.end:]
    return text, len(fs)
