"""providers/sensitivity.py — clasificador de sensibilidad S1/S2/S3 ANTES de que nada salga a un proveedor remoto (NEW-29).

Niveles:
  · S1 «seguro»: puede salir tal cual.
  · S2 «sensible»: sale desensibilizado (las entidades se sustituyen antes de enviar; ver `gate.py` y NEW-30).
  · S3 «privado»: solo procesamiento local. En el historial que recibe el proveedor remoto, el mensaje se cambia por
    `PRIVATE_MARKER`; si lo privado es el último mensaje, la llamada remota se rechaza (nunca hay fallback remoto implícito).

Primero reglas deterministas (credenciales y claves, rutas de credenciales, documentos de identidad, cuentas, nóminas,
correos, direcciones, teléfonos, nombres con indicio explícito). Solo lo AMBIGUO (palabras como «confidencial» sin un dato
concreto) se consulta a un juez LOCAL (`gate.py`); sin juez, lo ambiguo se trata como privado.

Reutiliza las reglas de `share/redact.py` (secretos y datos personales al compartir) y la lista única de rutas sensibles
(`core/sensitive_paths.py`). El registro de decisiones guarda nivel, tipos y recuentos, NUNCA el contenido.
Es una defensa parcial: un dato sin forma reconocible (un nombre sin indicio, un secreto inventado) puede pasar.
"""
from __future__ import annotations

import logging
import re
import threading
import time
from collections import deque
from dataclasses import dataclass, field

from app.security import redact

logger = logging.getLogger("andromeda.privacy")

PRIVATE_MARKER = "[contenido privado omitido: se procesa solo en este equipo]"
NAMES = {1: "S1", 2: "S2", 3: "S3"}

# ── reglas deterministas ───────────────────────────────────────────────────────────────────────────────────────────
_S3_REDACT = {"clave_api", "clave_privada", "jwt", "credencial", "bearer"}           # de share/redact.py
_S2_REDACT = {"correo", "ruta_usuario"}


def _sensitive_path_rx() -> re.Pattern:
    from app.security.sensitive_paths import SENSITIVE_HOME
    alts = "|".join(sorted((re.escape(p).replace("/", r"[/\\]") for p in SENSITIVE_HOME), key=len, reverse=True))
    base = r"(?:~|\$HOME|%USERPROFILE%|/home/[^/\s\"']+|/Users/[^/\s\"']+|[A-Za-z]:\\Users\\[^\\\s\"']+)[/\\]"
    return re.compile(base + rf"(?:{alts})(?![\w-])")


_DNI_LETRAS = "TRWAGMYFPDXBNJZSQVHLCKE"


def _dni_ok(m: re.Match) -> bool:
    s = m.group(0).upper()
    num = s[:-1].replace("X", "0").replace("Y", "1").replace("Z", "2")
    return num.isdigit() and _DNI_LETRAS[int(num) % 23] == s[-1]


def _luhn_ok(m: re.Match) -> bool:
    d = [int(c) for c in m.group(0) if c.isdigit()]
    if not 13 <= len(d) <= 19 or len(set(d)) == 1:
        return False
    tot = 0
    for i, x in enumerate(reversed(d)):
        if i % 2:
            x = x * 2 - 9 if x > 4 else x * 2
        tot += x
    return tot % 10 == 0


def _iban_ok(s: str) -> bool:
    s = s.upper()
    r = s[4:] + s[:4]
    try:
        return int("".join(str(int(c, 36)) for c in r)) % 97 == 1
    except ValueError:
        return False


_MONEY = r"(?:\d[\d.,]*\s?(?:€|eur|euros|\$|usd|£|chf)|(?:€|\$|£)\s?\d)"
_PAYROLL = r"(?:n[óo]mina|n[òo]mina|payslip|pay\s?slip|payroll|fiche de paie|bulletin de (?:salaire|paie)|gehaltsabrechnung|lohnabrechnung|工资单|工资条)"

# (tipo, nivel, regex, validador opcional, grupo a ocultar)
_RULES: list[tuple[str, int, re.Pattern, object, int]] = [
    ("clave_ssh", 3, re.compile(r"b3BlbnNzaC1rZXktdjE|PuTTY-User-Key-File-\d"), None, 0),
    ("ruta_credenciales", 3, _sensitive_path_rx(), None, 0),
    ("ruta_credenciales", 3, re.compile(r"\bid_(?:rsa|dsa|ecdsa|ed25519)\b(?!\.pub)|/etc/(?:shadow|sudoers)\b"), None, 0),
    ("documento_identidad", 3, re.compile(r"\b(?:\d{8}|[XYZxyz]\d{7})[A-Za-z]\b"), _dni_ok, 0),
    ("documento_identidad", 3, re.compile(r"\b\d{3}-\d{2}-\d{4}\b"), None, 0),                       # SSN (EE. UU.)
    ("tarjeta", 3, re.compile(r"(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)"), _luhn_ok, 0),
    ("nomina", 3, re.compile(rf"(?is){_PAYROLL}.{{0,400}}?(?:{_MONEY}|\birpf\b|seguridad social|l[ií]quido a percibir|salario (?:bruto|neto)|gross pay|net pay|brutto|netto)"), None, 0),
    ("nomina", 3, re.compile(rf"(?is)(?:salario (?:bruto|base|neto)|l[ií]quido a percibir|gross pay|net pay).{{0,200}}?{_MONEY}"), None, 0),
    ("telefono", 2, re.compile(r"(?i:\b(?:tel[ée]fono|tel\.?|tlf\.?|m[óo]vil|phone|mobile|t[ée]l[ée]phone|handy|tel[èe]fon)\b[:\s]*)(\+?\d[\d\s().-]{7,16}\d)"), None, 1),
    ("telefono", 2, re.compile(r"(?<![\w+])\+\d{1,3}[\s.-]?\d{2,4}(?:[\s.-]?\d{2,4}){2,4}(?!\d)"), None, 0),
    ("direccion", 2, re.compile(
        r"(?i:\b(?:calle|c/|avda\.?|avenida|av\.|plaza|pza\.?|paseo|p[ºo]\.?|carrer|carretera|ronda|camino|rue|boulevard|bd\.?|"
        r"street|road|avenue|lane|stra(?:ss|ß)e|str\.|platz|via|viale|rua)\s+)"
        r"[A-Za-zÀ-ÿ][\w.'À-ÿ -]{0,40}?,?\s*(?:n[ºo°.]\s*)?\d{1,4}[A-Za-z]?\b(?:[,\s]+\d{4,5}(?:\s+[A-ZÀ-Þ][\wÀ-ÿ-]+)?)?"), None, 0),
    ("direccion", 2, re.compile(r"\b\d{1,5}[A-Z]?\s+(?:[A-Z][a-z]+\s){1,3}(?:Street|St\.|Road|Rd\.|Avenue|Ave\.|Lane|Ln\.|Boulevard|Blvd\.|Drive|Dr\.)"), None, 0),
    ("nombre", 2, re.compile(r"(?i:\b(?:me llamo|mi nombre es|my name is|je m'appelle|ich hei(?:ß|ss)e|em dic|sr\.|sra\.|srta\.|don|doña|mr\.|mrs\.|ms\.|herr|frau|mme\.?|m\.)\s+)"
                             r"([A-ZÀ-Þ][a-zà-ÿ]+(?:\s+[A-ZÀ-Þ][a-zà-ÿ]+){0,2})"), None, 1),
]
# Reglas que se aplican al texto SIN espacios (contenido partido con saltos de línea o en varios mensajes)
_COMPACT: list[tuple[str, re.Pattern]] = [
    ("clave_privada", re.compile(r"-----BEGIN(?:[A-Z]+)?PRIVATEKEY-----")),
    ("clave_ssh", re.compile(r"b3BlbnNzaC1rZXktdjE")),
]
_IBAN_START = re.compile(r"[A-Z]{2}\d{2}")
# Indicios sin dato concreto: van al juez local
_AMBIGUOUS = re.compile(r"(?i)\b(?:confidencial|confidential|vertraulich|confidentiel|no (?:lo )?compartas|do not share|"
                        r"secreto profesional|historia(?:l)? cl[ií]nic[oa]|medical record|informe m[ée]dico|"
                        r"datos bancarios|bank details|n[óo]mina|payslip)\b|机密|保密")


@dataclass
class Finding:
    kind: str
    level: int
    start: int
    end: int


@dataclass
class Verdict:
    level: int = 1
    kinds: dict = field(default_factory=dict)
    ambiguous: bool = False
    findings: list = field(default_factory=list)

    @property
    def name(self) -> str:
        return NAMES[self.level]


def _compact(text: str) -> tuple[str, list[int]]:
    idx = [i for i, c in enumerate(text) if not c.isspace()]
    return "".join(text[i] for i in idx), idx


_CRED_VAL = re.compile(r"[:=][ \t]*([\"']?)([^\s\"']{6,})")


def _looks_secret(frag: str) -> bool:
    """`token = data.get(` o `token:\n  acumulado` son código, no credenciales: el valor debe parecer un secreto."""
    m = _CRED_VAL.search(frag)
    if not m:
        return False
    quoted, v = bool(m.group(1)), m.group(2)
    if any(c in v for c in "([{"):
        return False
    if quoted:
        return True
    return not (re.fullmatch(r"[A-Za-z_][\w.]*", v) and not any(c.isdigit() for c in v))


def _scan(text: str) -> list[Finding]:
    out: list[Finding] = []
    for f in redact.find(text):
        if f.kind == "credencial" and not _looks_secret(text[f.start:f.end]):
            continue
        if f.kind in _S3_REDACT:
            out.append(Finding(f.kind, 3, f.start, f.end))
        elif f.kind in _S2_REDACT:
            out.append(Finding(f.kind, 2, f.start, f.end))
    for kind, lvl, rx, ok, grp in _RULES:
        for m in rx.finditer(text):
            if ok is None or ok(m):
                out.append(Finding(kind, lvl, m.start(grp), m.end(grp)))
    comp, idx = _compact(text)
    if comp != text:
        for kind, rx in _COMPACT:
            for m in rx.finditer(comp):
                out.append(Finding(kind, 3, idx[m.start()], idx[m.end() - 1] + 1))
    for m in _IBAN_START.finditer(comp):
        for n in range(34, 14, -1):
            cand = comp[m.start():m.start() + n]
            if len(cand) == n and cand[4:].isalnum() and cand[4:].upper() == cand[4:] and _iban_ok(cand):
                out.append(Finding("cuenta_bancaria", 3, idx[m.start()], idx[m.start() + n - 1] + 1))
                break
    return out


def classify(text: str) -> Verdict:
    """Clasificación determinista de un texto. `ambiguous` = hay indicios sin dato concreto (para el juez local)."""
    text = text or ""
    fs = _scan(text)
    v = Verdict(findings=fs)
    for f in fs:
        v.level = max(v.level, f.level)
        v.kinds[f.kind] = v.kinds.get(f.kind, 0) + 1
    v.ambiguous = v.level < 3 and bool(_AMBIGUOUS.search(text))
    return v


def spans_to_hide(v: Verdict) -> list[tuple[int, int, str]]:
    """Tramos S2 sin solapes (el primero y más largo gana), ordenados por posición."""
    out: list[tuple[int, int, str]] = []
    for f in sorted((f for f in v.findings if f.level == 2), key=lambda f: (f.start, -(f.end - f.start))):
        if f.end <= f.start or any(a < f.end and f.start < b for a, b, _ in out):
            continue
        out.append((f.start, f.end, f.kind))
    return out


def cross_fragments(texts: list[str]) -> set[int]:
    """Índices de los textos que forman un dato PRIVADO solo al unirlos (contenido fragmentado entre mensajes)."""
    if len(texts) < 2:
        return set()
    joined, starts, pos = "", [], 0
    for t in texts:
        starts.append(pos)
        joined += t
        pos += len(t)
    hit: set[int] = set()
    for f in _scan(joined):
        if f.level < 3:
            continue
        fin = f.end
        if f.kind == "clave_privada" and "-----END" not in joined[f.start:f.end]:      # sin cierre: cuenta la cabecera, no el mensaje siguiente
            fin = joined.find("-----", f.start + 10) + 5
        tocados = {i for i, s in enumerate(starts) if s < fin and f.start < s + len(texts[i])}
        if len(tocados) > 1:
            hit |= tocados
    return hit


# ── registro de decisiones (sin contenido) ─────────────────────────────────────────────────────────────────────────
_LOG: deque = deque(maxlen=300)
_LOCK = threading.Lock()


def record(*, provider: str, op: str, level: int, kinds: dict, action: str, messages: int, judge: bool = False) -> dict:
    d = {"ts": round(time.time(), 3), "provider": provider, "op": op, "level": NAMES[level],
         "kinds": {str(k): int(n) for k, n in kinds.items()}, "action": action, "messages": int(messages), "judge": bool(judge)}
    with _LOCK:
        _LOG.append(d)
    logger.info("frontera remota %s/%s: %s %s -> %s", provider, op, d["level"], d["kinds"] or "-", action)
    return d


def decisions(limit: int = 100) -> list[dict]:
    with _LOCK:
        return [dict(x) for x in list(_LOG)[-limit:][::-1]]


def clear_decisions() -> None:
    with _LOCK:
        _LOG.clear()
