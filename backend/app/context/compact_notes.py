"""compact_notes.py — CC-07: «Al compactar, conserva…».

Una línea de las instrucciones vigentes (ANDROMEDA.md/AGENTS.md, instrucciones del proyecto o del usuario) que empiece por
«Al compactar, conserva …» (o su equivalente en catalán/inglés/alemán/francés/chino) se copia LITERAL al bloque de resumen en cada
compactación. Así sobrevive a N compactaciones sin depender de que el resumidor la mencione.

· Acotado: MAX_NOTES líneas, NOTE_CHARS por línea y TOTAL_CHARS en total; lo que no cabe se cuenta (`dropped`) y se informa, no se pierde en silencio.
· Es contexto, no permiso: pasa por el mismo recorte de credenciales y nunca amplía lo que el agente puede hacer.
"""
from __future__ import annotations

import re

MAX_NOTES = 6
NOTE_CHARS = 300
TOTAL_CHARS = 1200
NOTES_HEADER = "Conservar al compactar (de las instrucciones, literal):"
_VERBS = r"(?:conserva(?:r)?|preserva(?:r)?|mant[eé]n|keep|preserve|retain|conserve|garde|conservez|beh[aä]lt|erhalte|保留)"
_LEAD = r"(?:al\s+compactar|quan\s+compactis|when\s+compacting|when\s+summari[sz]ing|bei\s+der\s+kompaktierung|lors\s+du\s+compactage|压缩时)"
NOTE_RE = re.compile(rf"^\s*(?:[-*>]\s*)*(?:\*\*)?{_LEAD}\s*[,:;]?\s*(?:\*\*)?\s*({_VERBS}\b.*)$", re.I)


def extract_notes(texts: list[str]) -> tuple[list[str], int]:
    """(notas literales, cuántas se descartaron por tope). Deduplicadas, en orden de aparición."""
    notas: list[str] = []
    dropped = 0
    total = 0
    for t in texts:
        for ln in str(t or "").splitlines():
            m = NOTE_RE.match(ln)
            if not m:
                continue
            nota = " ".join(m.group(1).split())
            if not nota or nota in notas:
                continue
            nota = nota[:NOTE_CHARS]
            if len(notas) >= MAX_NOTES or total + len(nota) > TOTAL_CHARS:
                dropped += 1
                continue
            notas.append(nota)
            total += len(nota)
    return notas, dropped


def render(notas: list[str]) -> str:
    return f"{NOTES_HEADER}\n" + "\n".join(f"- {n}" for n in notas) if notas else ""


def parse(section: str) -> list[str]:
    return [ln[2:].strip() for ln in section.splitlines()[1:] if ln.startswith("- ") and ln[2:].strip()]
