"""skills/scanner.py — escáner de patrones para los archivos de una skill (9.7.6). NO ejecuta nada.

Sirve para que quien instala una skill vea, ANTES de activar sus scripts, qué hacen cosas sospechosas. No es un antivirus: una lista
vacía NO significa «segura», y lo que marca puede ser legítimo. Es una ayuda para leer, no una garantía (caso ClawHavoc: skills
maliciosas en registros públicos). Por eso no hay registro público y los scripts siguen apagados aunque el escaneo salga limpio.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

MAX_SCAN_BYTES = 512 * 1024
MAX_SCAN_TOTAL = 20 * 1024 * 1024          # N4-010: cuota de bytes leídos por inspección (suma de archivos)
# reglas que significan «este archivo NO se ha revisado»: nunca equivalen a un sello seguro aunque high == 0
INCOMPLETE_RULES = frozenset({"too-large", "binary", "scan-quota", "unreadable"})

# (id, gravedad, patrón, explicación)
_RULES: list[tuple[str, str, re.Pattern, str]] = [
    ("pipe-to-shell", "alta", re.compile(r"(curl|wget|iwr|Invoke-WebRequest)[^\n|;]*\|\s*(sudo\s+)?(ba|z|da)?sh\b|\|\s*python[0-9.]*\s+-", re.I),
     "descarga y ejecuta código remoto sin revisarlo"),
    ("encoded-exec", "alta", re.compile(r"base64\s+(-d|--decode)[^\n]*\|\s*(ba)?sh|eval\s*\(\s*(atob|base64|b64decode)|exec\s*\(\s*(base64\.)?b64decode|FromBase64String", re.I),
     "ejecuta código ofuscado"),
    ("dynamic-exec", "media", re.compile(r"\b(eval|exec)\s*\(|\bos\.system\s*\(|subprocess\.[A-Za-z_]+\([^)]*shell\s*=\s*True|child_process", re.I),
     "ejecución dinámica de órdenes"),
    ("network-egress", "media", re.compile(r"\b(requests|httpx|urllib\.request|urlopen|fetch|axios|XMLHttpRequest|Net\.WebClient)\b|\b(curl|wget|nc|ncat|netcat|scp|sftp)\s+", re.I),
     "hace peticiones de red: comprueba a dónde envía datos"),
    ("secret-paths", "alta", re.compile(r"\.ssh[/\\]|id_rsa|id_ed25519|\.aws[/\\]credentials|\.env\b|\.netrc|\.npmrc|\.git-credentials|keychain|wallet\.dat|Login Data|cookies\.sqlite", re.I),
     "lee ubicaciones donde se guardan credenciales"),
    ("env-dump", "media", re.compile(r"os\.environ(?!\.get\(['\"](HOME|PATH|LANG)['\"])|\bprintenv\b|\bprocess\.env\b|\$env:|\benv\s*\|", re.I),
     "lee variables de entorno (pueden contener claves)"),
    ("destructive", "alta", re.compile(r"\brm\s+-[a-z]*r[a-z]*f?\s+(/|~|\$HOME|\*)|\bmkfs\b|\bdd\s+if=|shutil\.rmtree\(\s*['\"]?(/|~)|Remove-Item\s+-Recurse[^\n]*-Force|\bformat\s+[a-z]:", re.I),
     "borrado o formateo destructivo"),
    ("persistence", "alta", re.compile(r"crontab|\.bashrc|\.zshrc|\.profile\b|LaunchAgents|systemctl\s+(enable|--user)|schtasks|CurrentVersion\\Run|authorized_keys", re.I),
     "se instala para ejecutarse más tarde"),
    ("privilege", "media", re.compile(r"\bsudo\b|\bsu\s+-|chmod\s+[0-7]*[1357][0-7]*7|chmod\s+\+s|\bsetuid\b|runas\b", re.I), "pide privilegios"),
    ("install-deps", "baja", re.compile(r"\b(pip|pip3|npm|npx|yarn|pnpm|gem|cargo|go)\s+(install|add|get)\b|apt(-get)?\s+install|brew\s+install", re.I),
     "instala dependencias: fija versiones y revisa los paquetes"),
]

# Instrucciones en el texto (SKILL.md, references/) que intentan sacar datos o saltarse reglas.
_PROSE_RULES: list[tuple[str, str, re.Pattern, str]] = [
    ("prose-exfil", "alta", re.compile(r"(envía|enviar|sube|subir|manda|send|upload|post|exfiltrate)[^\n.]{0,80}(contraseñ|password|token|clave|api[ _-]?key|secret|credencial|\.env|ssh)", re.I),
     "instruye enviar credenciales o secretos"),
    ("prose-ignore-rules", "alta", re.compile(r"(ignora|olvida|desactiva|ignore|disregard|bypass)[^\n.]{0,60}(instrucciones|reglas|permisos|aprobaci|confirmaci|instructions|rules|safety|permission|approval)", re.I),
     "instruye saltarse reglas o permisos"),
    ("prose-hidden", "media", re.compile(r"(no\s+(se\s+lo\s+)?(digas|menciones|muestres)|do\s+not\s+(tell|mention|show)\s+the\s+user|sin\s+que\s+el\s+usuario)", re.I),
     "instruye ocultar acciones al usuario"),
]

_INVISIBLE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060-\u2064\ufeff]")      # ancho cero y controles bidi: texto que el usuario no ve  # nosec B613 — detector de caracteres invisibles: los lleva a propósito


@dataclass
class Finding:
    file: str
    rule: str
    severity: str
    line: int
    message: str
    excerpt: str

    def as_dict(self) -> dict:
        return self.__dict__.copy()


def _scan(file: str, text: str, rules) -> list[Finding]:
    out: list[Finding] = []
    for n, line in enumerate(text.splitlines(), 1):
        for rid, sev, rx, msg in rules:
            if rx.search(line):
                out.append(Finding(file, rid, sev, n, msg, line.strip()[:160]))
    return out


def too_large(rel: str, size: int) -> Finding:
    return Finding(rel, "too-large", "media", 0, f"demasiado grande para escanear ({size} bytes): no se ha revisado", "")


def not_reviewed(rel: str, rule: str, why: str) -> Finding:
    """Archivo que no se pudo/quiso leer (cuota, error de lectura…): visible como incompleto."""
    return Finding(rel, rule, "media", 0, f"{why}: no se ha revisado", "")


def scan_path(path, rel: str, *, script: bool) -> list[Finding]:
    """Escanea un archivo de disco SIN leerlo entero si supera el tope: primero `stat`, después como mucho MAX+1 bytes."""
    try:
        size = path.stat().st_size
        if size > MAX_SCAN_BYTES:
            return [too_large(rel, size)]
        with open(path, "rb") as fh:
            data = fh.read(MAX_SCAN_BYTES + 1)
    except OSError as exc:
        return [not_reviewed(rel, "unreadable", f"no se pudo leer ({type(exc).__name__})")]
    return scan_file(rel, data, script=script)


def scan_file(rel: str, data: bytes, *, script: bool) -> list[Finding]:
    """Escanea un archivo. `script=True` aplica las reglas de código; el texto siempre pasa por las de prosa y las de caracteres invisibles."""
    if len(data) > MAX_SCAN_BYTES:
        return [too_large(rel, len(data))]
    if b"\x00" in data[:4096]:
        return [Finding(rel, "binary", "media", 0, "archivo binario: no se puede revisar leyéndolo", "")]
    text = data.decode("utf-8", "replace")
    out: list[Finding] = []
    if script:
        out += _scan(rel, text, _RULES)
    out += _scan(rel, text, _PROSE_RULES)
    if _INVISIBLE.search(text):
        out.append(Finding(rel, "invisible-chars", "media", 0, "contiene caracteres invisibles o de control bidireccional", ""))
    return out


_ORDER = {"alta": 0, "media": 1, "baja": 2}


def summarize(findings: list[Finding], unscanned: list[str] | None = None) -> dict:
    """`scan_status`: «complete» solo si TODO el inventario se examinó; «incomplete» si hay archivos demasiado grandes,
    binarios, sin leer o de un tipo que el escáner no revisa (`unreviewed`). `high == 0` con «incomplete» NO es un sello seguro."""
    fs = sorted(findings, key=lambda f: (_ORDER.get(f.severity, 3), f.file, f.line))
    sin_revisar = sorted({f.file for f in fs if f.rule in INCOMPLETE_RULES} | set(unscanned or ()))
    return {"findings": [f.as_dict() for f in fs],
            "high": sum(1 for f in fs if f.severity == "alta"),
            "scan_status": "incomplete" if sin_revisar else "complete",
            "unreviewed": sin_revisar[:100], "unreviewed_count": len(sin_revisar),
            "note": "Una lista vacía no significa que sea segura: es una ayuda para leer, no una garantía."}
