"""claims.py — verificador «dice que lo hizo, pero no lo hizo» (Fase 1.3, patrón Hermes).

Los modelos pequeños a veces afirman haber guardado una memoria o creado un archivo sin llamar a la herramienta. Aquí se extraen
las AFIRMACIONES DE ACCIÓN de la respuesta final (patrones ES/EN, sin modelo) y se comparan con los eventos del turno.

Diseño CONSERVADOR: mejor omitir un aviso que dar uno falso. No cuentan como afirmación: futuro/intención («voy a guardar»), oferta
(«puedo guardar», «¿quieres que…?»), condicional («podría»), negación («no he guardado») ni preguntas. Una afirmación sobre un
archivo solo se contrasta si nombra una ruta; sin objeto concreto se compara con cualquier escritura del turno.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

# acción → herramientas del agente que la respaldan
TOOLS_FOR = {
    "memory": {"memory_write", "memory_edit", "memory_forget"},
    "create": {"write_file", "copy", "create_presentation"},
    "edit": {"edit_file", "apply_patch", "write_file"},
    "delete": {"delete", "move"},
    "move": {"move", "copy"},
}

_V = {  # verbos en pasado / perfecto → acción
    "memory": r"(?:he guardado|guard[eé]|he anotado|anot[eé]|he recordado|record[eé]|i(?:'ve| have) saved|i saved|i(?:'ve| have) stored|i stored|i(?:'ve| have) remembered|i remembered)",
    "create": r"(?:he creado|cre[eé]|he generado|gener[eé]|he escrito|escrib[ií]|he guardado|guard[eé]|i(?:'ve| have) created|i created|i(?:'ve| have) written|i wrote|i(?:'ve| have) generated|i generated|i(?:'ve| have) saved|i saved)",
    "edit": r"(?:he editado|edit[eé]|he modificado|modifiqu[eé]|he actualizado|actualic[eé]|he corregido|correg[ií]|he sustituido|sustitu[ií]|he reemplazado|reemplac[eé]|i(?:'ve| have) edited|i edited|i(?:'ve| have) updated|i updated|i(?:'ve| have) modified|i modified|i(?:'ve| have) fixed|i fixed|i(?:'ve| have) replaced|i replaced)",
    "delete": r"(?:he borrado|borr[eé]|he eliminado|elimin[eé]|i(?:'ve| have) deleted|i deleted|i(?:'ve| have) removed|i removed)",
    "move": r"(?:he movido|mov[ií]|he renombrado|renombr[eé]|i(?:'ve| have) moved|i moved|i(?:'ve| have) renamed|i renamed)",
}
_HEDGE = re.compile(r"\b(?:no he|no hice|no pude|no he podido|todav[ií]a no|a[uú]n no|i haven't|i have not|i didn't|i did not|i couldn't|"
                    r"podr[ií]a|puedo|quieres que|¿quieres|te lo|if you|would|could|can i|should i|voy a|va a|lo har[eé]|"
                    r"i can|i will|i'll|i'm going to|let me)\b", re.I)
_PATH = re.compile(r"(?:[`\"'«]|\b)((?:[\w.\-]+/)*[\w.\-]+\.[A-Za-z0-9]{1,6})(?:[`\"'»]|\b)")
_MEM = re.compile(r"\b(?:memoria|memory|preferenc|recuerdo|remember)", re.I)
_STOP_NAMES = {"e.g", "i.e", "etc"}


@dataclass
class Claim:
    kind: str                 # memory | create | edit | delete | move
    text: str                 # frase afirmada
    obj: str | None = None    # ruta citada, si la hay
    verified: bool | None = None


def _sentences(text: str) -> list[str]:
    text = re.sub(r"```.*?```", " ", text or "", flags=re.S)           # el código no es una afirmación
    return [s.strip() for s in re.split(r"(?<=[.!?\n])\s+|\n+", text) if s.strip()]


def extract_claims(text: str) -> list[Claim]:
    out: list[Claim] = []
    for s in _sentences(text):
        if _HEDGE.search(s) or s.endswith("?") or s.startswith("¿"):
            continue
        for kind, verbs in _V.items():
            m = re.search(rf"\b{verbs}\b", s, re.I)
            if not m:
                continue
            if any(a < m.start() < b for a, b in ((x.start(), x.end()) for x in re.finditer(r"`[^`]*`", s))):
                continue                                                  # el verbo va entre comillas de código: es un ejemplo
            path = next((p for p in _PATH.findall(s) if p.lower() not in _STOP_NAMES), None)
            if kind == "memory":
                if not _MEM.search(s):                                  # «guardé el archivo» no es memoria
                    continue
                path = None
            elif path is None and kind in ("create", "edit", "delete", "move"):
                # sin objeto concreto: solo se acepta si habla de un archivo/documento
                if not re.search(r"\b(?:archivo|fichero|file|documento|document|carpeta|folder|informe|report|presentaci[oó]n)\b", s, re.I):
                    continue
            if kind == "create" and m.group(0).lower().endswith(("guardado", "guardé", "guarde", "saved")) and _MEM.search(s):
                continue                                                 # «guardado en la memoria» ya es de la acción memory
            out.append(Claim(kind, s[:200], path))
            break
    return out


def _tool_events(events: list[dict]) -> list[dict]:
    return [e for e in events if e.get("type") == "tool" and e.get("ok") and not e.get("cached")]


def verify_claims(text: str, events: list[dict]) -> list[Claim]:
    """Devuelve las afirmaciones con `verified` True/False según los eventos del turno."""
    done = _tool_events(events)
    claims = extract_claims(text)
    for c in claims:
        cand = [e for e in done if e.get("name") in TOOLS_FOR[c.kind]]
        if c.obj:
            base = c.obj.split("/")[-1].lower()
            cand = [e for e in cand if base in " ".join(str(v) for v in (e.get("args") or {}).values()).lower()]
        c.verified = bool(cand)
    return claims


def unverified(text: str, events: list[dict]) -> list[Claim]:
    return [c for c in verify_claims(text, events) if c.verified is False]


def retry_instruction(c: Claim) -> str:
    """Mensaje acotado para «Hacerlo ahora»: fuerza la herramienta, sin reabrir la conversación entera."""
    obj = f" «{c.obj}»" if c.obj else ""
    return (f"Dijiste que habías hecho esto: «{c.text}». No consta ninguna llamada a herramienta. "
            f"Hazlo ahora llamando a la herramienta adecuada{obj}; si no puedes, dilo claramente.")
