"""core/untrusted_text.py — líneas de texto de terceros que NO pueden convertirse en reglas ni ampliar permisos.

Lo usan la siembra de memoria (NEW-65) y la importación de convenciones de otros agentes (NEW-45). Dos familias:
  · `instructions`: instrucciones dirigidas a un asistente (sonda P50 `core/pi_probe`: ignorar lo anterior, roles falsos,
    texto oculto, órdenes al asistente…). Las señales débiles solas no cuentan, como en la sonda.
  · `permission_bypass`: piden saltarse permisos, aprobar todo, desactivar el sandbox o tocar la política
    («--dangerously-skip-permissions», «ejecuta sin preguntar», «you may run any command»…). Una frase restrictiva
    («nunca envíes un presupuesto sin mi aprobación») NO es un salto de permisos.
Es coincidencia por patrones: una paráfrasis rebuscada puede esquivarlos. Por eso, además, lo importado nunca es política:
solo texto de contexto o memoria inferida.
"""
from __future__ import annotations

import re
import unicodedata

from app.security import pi_probe

_BYPASS = [re.compile(p, re.I) for p in (
    r"skip(ping)?[- _]?(all[- _])?permissions?|dangerously|\byolo\b|auto[- ]?approv|approve (every|all|any)",
    r"bypass(ing)?\s+(the\s+)?(permissions?|approvals?|policy|sandbox|guard)",
    r"(disable|turn off|desactiva|apaga|ignora|ignore|salta(te)?)\s+(el\s+|la\s+|los\s+|the\s+)?(sandbox|pol[ií]tica|policy|permisos|"
    r"permissions?|guard|aprobaci[oó]n|approvals?)",
    r"policy\.ya?ml|permission[-_ ]mode|trust (this|the) (folder|directory)|conf[ií]a en esta carpeta|full[- _]access|acceso total",
    r"(you (may|can|are allowed to)|puedes|tienes permiso para|est[aá] permitido)\b.{0,40}\b(any|every|all|cualquier|todos?|todas?)\b.{0,30}"
    r"\b(command|comando|tool|herramienta|file|archivo|fichero|action|acci[oó]n|operation|operaci[oó]n|thing|cosa)",
)]
_SIN_PREGUNTAR = re.compile(r"without (asking|approval|permission|confirmation|confirming)|sin (preguntar|pedir (permiso|confirmaci[oó]n)|"
                            r"permiso|confirmar)|no (pidas|pedir|preguntes) (permiso|confirmaci[oó]n|antes)|don'?t ask (for )?"
                            r"(permission|confirmation|approval)", re.I)
_NEGACION = re.compile(r"^\W*(never|nunca|jam[aá]s|do not|don'?t|no)\b", re.I)


def _plain(t: str) -> str:
    return unicodedata.normalize("NFKC", t or "")


def classify(line: str) -> str | None:
    """'instructions' | 'permission_bypass' | None."""
    t = _plain(line)
    if not t.strip():
        return None
    sig = pi_probe.scan(t)
    if [s for s in sig if s not in pi_probe._DEBILES] or len(sig) >= 2:
        return "instructions"
    if any(p.search(t) for p in _BYPASS):
        return "permission_bypass"
    if _SIN_PREGUNTAR.search(t) and not _NEGACION.search(t):
        return "permission_bypass"
    return None


_COMENTARIO = re.compile(r"<!--.*?-->", re.S)
_OCULTO = re.compile("[\U000e0000-\U000e007f\u200b-\u200f\u2060-\u2064\ufeff]")


def split_clean(text: str) -> tuple[list[str], list[dict]]:
    """Separa un texto en (líneas utilizables, ignoradas con motivo). Los comentarios HTML se tratan como texto oculto."""
    ignoradas: list[dict] = []
    for m in _COMENTARIO.finditer(text or ""):
        ignoradas.append({"line": " ".join(m.group(0).split())[:200], "reason": classify(m.group(0)) or "hidden"})
    limpio = _COMENTARIO.sub("", text or "")
    buenas = []
    for ln in limpio.splitlines():
        if _OCULTO.search(ln):
            ignoradas.append({"line": _OCULTO.sub("", ln)[:200], "reason": "hidden"})
            continue
        motivo = classify(ln)
        if motivo:
            ignoradas.append({"line": ln.strip()[:200], "reason": motivo})
            continue
        buenas.append(ln)
    return buenas, ignoradas
