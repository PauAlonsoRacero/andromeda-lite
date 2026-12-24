"""hunks.py — bloques («hunks») de cambio de un archivo de texto y reconstrucción EXACTA a partir de ellos (CODE-06, revisión por bloque).

Trabaja siempre con BYTES partidos solo por b"\\n" (nunca `splitlines()`, que también corta en \\r, \\x0b, U+2028…): así CRLF, el último renglón
sin salto de línea y cualquier codificación se conservan al byte. Un bloque es un tramo de cambio entre dos tramos iguales
(`difflib.SequenceMatcher.get_opcodes`): los bloques no se solapan nunca. La reconstrucción parte siempre de las dos versiones del turno
(antes y después) y del conjunto de bloques rechazados, no de parchear el archivo actual: por eso es exacta e independiente del orden en que
se rechacen los bloques (`render(…, ∅) == después`, `render(…, todos) == antes`).
"""
from __future__ import annotations

import difflib
import hashlib
from dataclasses import dataclass

MAX_LINES = 20_000          # más renglones que esto en cualquiera de las dos versiones → solo revisión por archivo
MAX_HUNKS = 200             # más bloques que esto → solo revisión por archivo
MAX_SHOW_LINES = 60         # renglones de un bloque que se envían a la interfaz (el bloque se acepta/rechaza entero aunque se recorte la vista)
CONTEXT = 2                 # renglones de contexto que se muestran alrededor (solo presentación; no forman parte del bloque)


def is_binary(data: bytes) -> bool:
    return b"\0" in data[:8192]


def split_lines(data: bytes) -> list[bytes]:
    """Renglones con su terminador (solo \\n; un \\r previo se queda en el renglón). El último puede no tener salto de línea."""
    out, i = [], 0
    while i < len(data):
        j = data.find(b"\n", i)
        if j < 0:
            out.append(data[i:])
            break
        out.append(data[i:j + 1])
        i = j + 1
    return out


@dataclass(frozen=True)
class Hunk:
    index: int
    i1: int            # [i1, i2) renglones de «antes»
    i2: int
    j1: int            # [j1, j2) renglones de «después»
    j2: int
    id: str


def _hid(index: int, i1: int, i2: int, j1: int, j2: int, a: list[bytes], b: list[bytes]) -> str:
    h = hashlib.sha256(f"{i1}:{i2}:{j1}:{j2}".encode() + b"\0" + b"".join(a[i1:i2]) + b"\0" + b"".join(b[j1:j2])).hexdigest()[:10]
    return f"{index}-{h}"


def compute(before: bytes, after: bytes) -> list[Hunk] | None:
    """Bloques entre `before` y `after`; None si no se puede revisar por bloques (binario, demasiado grande o demasiados bloques)."""
    if is_binary(before) or is_binary(after):
        return None
    a, b = split_lines(before), split_lines(after)
    if len(a) > MAX_LINES or len(b) > MAX_LINES:
        return None
    ops = [o for o in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes() if o[0] != "equal"]
    if len(ops) > MAX_HUNKS:
        return None
    return [Hunk(n, i1, i2, j1, j2, _hid(n, i1, i2, j1, j2, a, b)) for n, (_t, i1, i2, j1, j2) in enumerate(ops)]


def render(before: bytes, after: bytes, hunks: list[Hunk], rejected: set[int]) -> bytes:
    """El archivo con los bloques `rejected` vueltos a su estado de «antes» y el resto como en «después»."""
    a, b = split_lines(before), split_lines(after)
    out: list[bytes] = []
    pos = 0                                   # posición en «después»
    for h in hunks:
        out.extend(b[pos:h.j1])               # tramo igual (idéntico en antes y después)
        out.extend(a[h.i1:h.i2] if h.index in rejected else b[h.j1:h.j2])
        pos = h.j2
    out.extend(b[pos:])
    return b"".join(out)


def _txt(lines: list[bytes]) -> list[str]:
    from app.platform_support.text_encoding import decode_lossy           # 30-nov: líneas Windows-1252/Latin-1 legibles (solo vista)
    return [decode_lossy(x).rstrip("\n") for x in lines]


def describe(before: bytes, after: bytes, hunks: list[Hunk]) -> list[dict]:
    """Para la interfaz: cabecera tipo `@@ -a,b +c,d @@`, renglones quitados/añadidos (recortados) y algo de contexto."""
    a, b = split_lines(before), split_lines(after)
    out = []
    for h in hunks:
        rem, add = _txt(a[h.i1:h.i2]), _txt(b[h.j1:h.j2])
        lines = [{"kind": "ctx", "text": x} for x in _txt(b[max(0, h.j1 - CONTEXT):h.j1])]
        lines += [{"kind": "del", "text": x} for x in rem] + [{"kind": "add", "text": x} for x in add]
        lines += [{"kind": "ctx", "text": x} for x in _txt(b[h.j2:h.j2 + CONTEXT])]
        recortado = len(lines) > MAX_SHOW_LINES
        no_nl = (bool(a[h.i1:h.i2]) and not a[h.i2 - 1].endswith(b"\n")) or (bool(b[h.j1:h.j2]) and not b[h.j2 - 1].endswith(b"\n"))
        out.append({"id": h.id, "index": h.index,
                    "header": f"@@ -{h.i1 + 1},{h.i2 - h.i1} +{h.j1 + 1},{h.j2 - h.j1} @@",
                    "removed": h.i2 - h.i1, "added": h.j2 - h.j1, "no_newline_at_eof": no_nl,
                    "lines": lines[:MAX_SHOW_LINES], "truncated": recortado})
    return out
