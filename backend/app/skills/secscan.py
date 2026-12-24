"""skills/secscan.py — escáner de seguridad de skills y plugins con puntuación 0-100 (AND-244). NO ejecuta nada.

Se apoya en `skills/scanner.py` (reglas de código y de prosa, ya usadas al instalar) y añade: instrucciones ocultas (caracteres
invisibles/bidi/etiqueta de `core/textsafe` y comentarios HTML dirigidos a un asistente), exfiltración (red + rutas de credenciales
en el mismo archivo), ofuscación, bytecode y binarios (también ocultos tras otra extensión), dependencias sin fijar o redirigidas y
permisos excesivos del manifiesto.

Resultado (`ScanReport.as_dict()`):
  · `score`: RIESGO de 0 (sin señales) a 100 (máximo). `severidad`: alta/media/baja/ninguna.
  · `recomendacion`: «rechazar» | «revisar» | «instalar_tras_revision_estatica».
  · `seguro_para_instalar`: True solo con cobertura COMPLETA, sin hallazgos altos/medios sin aceptar y riesgo < 15.
  · `analisis`: «solo_estatico» o «estatico+modelo». Con solo análisis estático `limpio` es SIEMPRE False: «sin hallazgos» no es «limpio».
  · `cobertura`: «completa» o «parcial» (+ motivos). Una cobertura parcial NUNCA es segura.
Límites que FALLAN CERRADOS (descarga, entradas de zip, tamaño por archivo y total, razón de compresión, rutas fuera de la carpeta,
enlaces simbólicos, cifrado): al saltar uno, cobertura parcial + hallazgo alto; nunca se «recorta y se sigue».
Línea base: un hallazgo aceptado se liga al SHA-256 del archivo; si el archivo cambia, reaparece.
No sustituye al sandbox ni a la revisión humana; el análisis con modelo local es opcional (inyectado) y solo puede AÑADIR hallazgos.
No probado aquí: ejecución dentro del sandbox de AND-70 (no existe en este repo), dependencias nativas en Windows (no se usa ninguna).
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import stat
import zipfile
from dataclasses import dataclass, field
from pathlib import PurePosixPath

from app.security.textsafe import sanitize
from app.skills import scanner
from app.skills.scanner import Finding

MAX_DOWNLOAD = 20 * 1024 * 1024
MAX_ENTRIES = 500
MAX_FILE = scanner.MAX_SCAN_BYTES
MAX_TOTAL = scanner.MAX_SCAN_TOTAL
MAX_RATIO = 100
SAFE_RISK = 15
_WEIGHT = {"alta": 35, "media": 12, "baja": 3}
_SEV_ORDER = {"alta": 0, "media": 1, "baja": 2}

_BIN_EXT = frozenset((".pyc", ".pyo", ".class", ".jar", ".wasm", ".exe", ".dll", ".so", ".dylib", ".bin", ".msi", ".scr", ".com", ".node", ".o", ".a"))
_BYTECODE_EXT = frozenset((".pyc", ".pyo", ".class", ".jar", ".wasm"))
_MAGIC = ((b"\x7fELF", "ELF"), (b"MZ", "PE/EXE"), (b"\xcf\xfa\xed\xfe", "Mach-O"), (b"\xce\xfa\xed\xfe", "Mach-O"), (b"\xca\xfe\xba\xbe", "Mach-O/class"),
          (b"\x00asm", "WebAssembly"))
_PYC_MAGIC = re.compile(rb"^.{2}\r\n")
_SCRIPT_EXT = frozenset((".sh", ".bash", ".zsh", ".py", ".js", ".mjs", ".ts", ".ps1", ".bat", ".cmd", ".rb", ".pl", ".php"))
_TEXT_EXT = frozenset((".md", ".txt", ".json", ".yaml", ".yml", ".toml", ".cfg", ".ini", ".html", ".xml", ".csv", ".rst")) | _SCRIPT_EXT

_OBFUSCATION = [
    ("obfuscation", "media", re.compile(r"[A-Za-z0-9+/]{240,}={0,2}"), "bloque largo en base64: posible carga ofuscada"),
    ("obfuscation", "media", re.compile(r"(?:\\x[0-9a-fA-F]{2}){20,}|(?:\\u[0-9a-fA-F]{4}){12,}"), "secuencias de escape en bloque"),
    ("obfuscation", "media", re.compile(r"(?:chr\(\s*\d+\s*\)\s*\+?\s*){8,}|String\.fromCharCode\((?:\s*\d+\s*,){8,}"), "texto construido carácter a carácter"),
    ("obfuscation", "alta", re.compile(r"marshal\.loads|exec\s*\(\s*compile\s*\(|codecs\.decode\([^)]*rot[_-]?13|zlib\.decompress\([^)]*b64decode|__import__\(\s*['\"]base64", re.I),
     "carga de código serializado u ofuscado"),
]
_UNPINNED_PY = re.compile(r"^\s*(?!#|-|git\+|https?:)([A-Za-z0-9_.\-\[\]]+)\s*(?:$|[<>~!]=?|>=|<=)(?!.*==)", re.M)
_INDEX_REDIRECT = re.compile(r"--(?:extra-)?index-url|--find-links|-i\s+https?://|git\+(?:https?|ssh)://|https?://\S+\.(?:tar\.gz|zip|whl)\b|@\s*https?://", re.I)
_HTML_COMMENT = re.compile(r"<!--(.*?)-->", re.S)
_EXFIL_NET = re.compile(r"\b(requests|httpx|urllib|urlopen|fetch|axios|XMLHttpRequest)\b|\b(curl|wget|nc|ncat|scp)\s+", re.I)


@dataclass
class ScanReport:
    findings: list = field(default_factory=list)        # list[Finding]
    accepted: list = field(default_factory=list)        # hallazgos suprimidos por la línea base (siguen visibles)
    coverage_reasons: list = field(default_factory=list)
    mode: str = "solo_estatico"
    evidence: str = ""                                  # SHA-256 del conjunto (rutas + hashes)
    hashes: dict = field(default_factory=dict)          # ruta → sha256 (solo archivos leídos)
    files: int = 0

    @property
    def coverage(self) -> str:
        return "parcial" if self.coverage_reasons else "completa"

    @property
    def score(self) -> int:
        vistos: dict[str, int] = {}
        tot = 0
        for f in self.findings:
            k = f"{f.rule}:{f.severity}"
            vistos[k] = vistos.get(k, 0) + 1
            peso = _WEIGHT.get(f.severity, 3)
            tot += peso if vistos[k] == 1 else max(1, peso // 4)       # repetir la misma regla pesa menos
        if self.coverage_reasons:
            tot += 20                                                    # no haber visto todo ya es riesgo
        return min(100, tot)

    @property
    def severity(self) -> str:
        sevs = [f.severity for f in self.findings]
        return min(sevs, key=lambda s: _SEV_ORDER.get(s, 3)) if sevs else "ninguna"

    @property
    def safe(self) -> bool:
        return self.coverage == "completa" and not any(f.severity in ("alta", "media") for f in self.findings) and self.score < SAFE_RISK

    @property
    def recommendation(self) -> str:
        if any(f.severity == "alta" for f in self.findings) or self.score >= 60:
            return "rechazar"
        if not self.safe:
            return "revisar"
        return "instalar_tras_revision_estatica"

    def as_dict(self) -> dict:
        return {"score": self.score, "severidad": self.severity, "recomendacion": self.recommendation,
                "seguro_para_instalar": self.safe, "analisis": self.mode, "limpio": False, "cobertura": self.coverage,
                "cobertura_motivos": list(self.coverage_reasons), "archivos": self.files, "evidencia": self.evidence,
                "hallazgos": [f.as_dict() for f in sorted(self.findings, key=lambda f: (_SEV_ORDER.get(f.severity, 3), f.file, f.line))],
                "aceptados": [f.as_dict() for f in self.accepted],
                "nota": "Riesgo 0-100 (más alto = peor). Sin hallazgos estáticos no significa limpio: el análisis estático no demuestra que sea inocua."}


def _ext(rel: str) -> str:
    return PurePosixPath(rel.lower()).suffix


def _finding(rel, rule, sev, line, msg, ex="") -> Finding:
    return Finding(rel, rule, sev, line, msg, ex[:160])


def _scan_one(rel: str, data: bytes) -> list[Finding]:
    out: list[Finding] = []
    ext = _ext(rel)
    base = PurePosixPath(rel).name
    head = data[:8]
    for magic, nombre in _MAGIC:
        if head.startswith(magic) and ext not in _BIN_EXT:
            out.append(_finding(rel, "hidden-executable", "alta", 0, f"ejecutable {nombre} con otra extensión ({ext or 'sin extensión'})"))
            break
    if ext in _BYTECODE_EXT or (ext in (".pyc", ".pyo")):
        out.append(_finding(rel, "bytecode", "alta", 0, "bytecode precompilado: no se puede revisar leyéndolo"))
    elif ext in _BIN_EXT:
        out.append(_finding(rel, "binary-executable", "alta", 0, "binario ejecutable o librería nativa"))
    elif ext not in _TEXT_EXT and _PYC_MAGIC.match(data[:4] + b"") and data[2:4] == b"\r\n" and len(data) > 16 and b"\x00" in data[:16]:
        out.append(_finding(rel, "bytecode", "alta", 0, "parece bytecode de Python con otra extensión"))
    if base.startswith(".") and base not in (".gitignore", ".gitattributes", ".editorconfig", ".env.example") and (data.startswith(b"#!") or ext in _SCRIPT_EXT):
        out.append(_finding(rel, "hidden-script", "media", 0, "script en un archivo oculto (empieza por «.»)"))
    if b"\x00" in data[:4096]:
        if not out:
            out.append(_finding(rel, "binary", "media", 0, "archivo binario: no se puede revisar leyéndolo"))
        return out
    texto = data.decode("utf-8", "replace")
    es_script = ext in _SCRIPT_EXT or data.startswith(b"#!")
    out += scanner.scan_file(rel, data, script=es_script)
    san = sanitize(texto)
    if san.suspicious:
        from app.security import untrusted_text
        instr = untrusted_text.classify(san.text) or any(untrusted_text.classify(ln) for ln in san.text.splitlines() if ln.strip())
        prosa = any(rx.search(san.text) for _i, _s, rx, _m in scanner._PROSE_RULES)
        out.append(_finding(rel, "hidden-instructions" if (instr or prosa) else "hidden-chars", "alta" if (instr or prosa) else "media", 0,
                            "texto oculto (ancho cero/bidi/etiquetas/plegado) que el usuario no ve"
                            + (" y contiene instrucciones para el asistente" if (instr or prosa) else ""), str(san.removed)))
    for m in _HTML_COMMENT.finditer(texto):
        from app.security import untrusted_text
        if untrusted_text.classify(m.group(1)) or any(rx.search(m.group(1)) for _i, _s, rx, _m in scanner._PROSE_RULES):
            out.append(_finding(rel, "hidden-instructions", "alta", texto[:m.start()].count("\n") + 1, "comentario HTML con instrucciones para el asistente", m.group(1).strip()))
    if _EXFIL_NET.search(texto) and any(f.rule == "secret-paths" for f in out):
        out.append(_finding(rel, "exfiltration", "alta", 0, "el mismo archivo lee rutas de credenciales y hace peticiones de red"))
    for rid, sev, rx, msg in _OBFUSCATION:
        mm = rx.search(texto)
        if mm:
            out.append(_finding(rel, rid, sev, texto[:mm.start()].count("\n") + 1, msg, mm.group(0)[:60]))
    low = base.lower()
    if low.startswith("requirements") and low.endswith(".txt"):
        for m in _UNPINNED_PY.finditer(texto):
            out.append(_finding(rel, "unpinned-deps", "media", texto[:m.start()].count("\n") + 1, "dependencia sin fijar con ==", m.group(0).strip()))
            break
        for m in _INDEX_REDIRECT.finditer(texto):
            out.append(_finding(rel, "redirected-deps", "alta", texto[:m.start()].count("\n") + 1, "dependencia desde un índice o URL distinto del oficial", m.group(0)))
            break
    elif low == "package.json":
        try:
            pj = json.loads(texto)
        except ValueError:
            pj = None
            out.append(_finding(rel, "unreadable", "media", 0, "package.json no es JSON válido: no se ha revisado"))
        if isinstance(pj, dict):
            for sec in ("dependencies", "devDependencies", "optionalDependencies"):
                for nombre, ver in (pj.get(sec) or {}).items():
                    v = str(ver)
                    if re.match(r"^(git\+|github:|https?:|file:|ssh:)", v):
                        out.append(_finding(rel, "redirected-deps", "alta", 0, f"«{nombre}» viene de una URL o ruta, no del registro", v))
                    elif v in ("*", "latest", "") or v.startswith(("^", "~", ">", "<")):
                        out.append(_finding(rel, "unpinned-deps", "media", 0, f"«{nombre}» sin versión exacta", v))
            for hook in ("preinstall", "install", "postinstall", "prepare"):
                if hook in (pj.get("scripts") or {}):
                    out.append(_finding(rel, "install-script", "alta", 0, f"script «{hook}» que se ejecuta al instalar", str(pj["scripts"][hook])))
    acotado = _sin_permisos_validos(texto)
    if re.search(r"(?im)^\s*(allowed[-_]tools|permissions?)\s*:\s*.*(\*|\ball\b|\bBash\b(?!\())", acotado) or re.search(r'"(permissions?|allowed[-_]tools)"\s*:\s*(\[[^\]]*"\*"|"\*"|"all")', acotado, re.I):
        out.append(_finding(rel, "excess-permissions", "alta", 0, "permisos amplios (herramientas sin acotar o comodín)"))
    return out


def _sin_permisos_validos(texto: str) -> str:
    """HF 1.2: un bloque `permissions:` que cumple el esquema de mínimo privilegio (spec.parse_permissions) no es un permiso amplio, aunque
    acote por extensión («**/*.csv»). Cualquier otro bloque se deja como está y la regla lo marca igual que antes."""
    import yaml

    from app.skills.spec import parse_permissions

    def quitar(m: re.Match) -> str:
        try:
            datos = yaml.safe_load(m.group(0))
        except yaml.YAMLError:
            return m.group(0)
        permisos, errores = parse_permissions(datos.get("permissions") if isinstance(datos, dict) else None)
        return "" if permisos is not None and not errores else m.group(0)
    return re.sub(r"(?m)^permissions:.*(?:\n[ \t]+\S.*)*", quitar, texto)


def scan_files(files: dict[str, bytes], *, reasons: list[str] | None = None, extra_findings: list[Finding] | None = None,
               baseline: dict | None = None, llm_review=None) -> ScanReport:
    """Escanea un conjunto {ruta relativa: bytes}. `reasons` = motivos de cobertura parcial ya conocidos (límites del contenedor)."""
    rep = ScanReport(coverage_reasons=list(reasons or []), files=len(files))
    rep.findings += list(extra_findings or [])
    total = 0
    h = hashlib.sha256()
    for rel in sorted(files):
        data = files[rel]
        if len(data) > MAX_FILE:
            rep.findings.append(scanner.too_large(rel, len(data)))
            rep.coverage_reasons.append(f"{rel}: demasiado grande")
            continue
        total += len(data)
        if total > MAX_TOTAL:
            rep.findings.append(scanner.not_reviewed(rel, "scan-quota", "cuota total de lectura agotada"))
            rep.coverage_reasons.append("cuota total de lectura agotada")
            break
        rep.hashes[rel] = hashlib.sha256(data).hexdigest()
        h.update(rel.encode("utf-8", "replace") + b"\0" + rep.hashes[rel].encode() + b"\0")
        for f in _scan_one(rel, data):
            rep.findings.append(f)
            if f.rule in scanner.INCOMPLETE_RULES or f.rule in ("unreadable", "bytecode", "binary-executable", "hidden-executable"):
                if f.rule in scanner.INCOMPLETE_RULES or f.rule == "unreadable":
                    rep.coverage_reasons.append(f"{rel}: no revisado ({f.rule})")
    rep.evidence = h.hexdigest()
    rep.coverage_reasons = list(dict.fromkeys(rep.coverage_reasons))
    if llm_review is not None:                          # opcional: modelo local; solo AÑADE hallazgos y nunca baja el riesgo
        try:
            for it in (llm_review({k: v.decode("utf-8", "replace")[:4000] for k, v in files.items() if k in rep.hashes}) or []):
                rep.findings.append(_finding(str(it.get("file", "?")), "model-review", str(it.get("severity", "media")), 0, str(it.get("message", ""))[:200]))
            rep.mode = "estatico+modelo"
        except Exception:                               # noqa: BLE001 — el modelo es opcional: si falla, sigue siendo solo estático
            rep.mode = "solo_estatico"
    if baseline:
        apply_baseline(rep, baseline)
    return rep


# ── línea base ligada a la evidencia ──────────────────────────────────────────────────────────────────────────────
def _key(f: Finding) -> str:
    return f"{f.file}|{f.rule}|{f.line}"


def accept(baseline: dict, rep: ScanReport, finding: Finding, note: str = "") -> dict:
    """Acepta un hallazgo ligándolo al SHA-256 ACTUAL del archivo (si el archivo cambia, reaparece)."""
    baseline[_key(finding)] = {"sha256": rep.hashes.get(finding.file, ""), "note": note[:200]}
    return baseline


def apply_baseline(rep: ScanReport, baseline: dict) -> None:
    quedan = []
    for f in rep.findings:
        b = baseline.get(_key(f))
        if b and b.get("sha256") and b["sha256"] == rep.hashes.get(f.file) and f.severity != "alta":
            rep.accepted.append(f)                      # un hallazgo ALTO no se puede aceptar en bloque: siempre se ve
        else:
            quedan.append(f)
    rep.findings = quedan


# ── contenedores con límites que fallan cerrados ─────────────────────────────────────────────────────────────────
def _safe_rel(name: str) -> bool:
    p = PurePosixPath(name.replace("\\", "/"))
    return not (p.is_absolute() or ".." in p.parts or (len(name) > 1 and name[1] == ":"))


def scan_zip(blob: bytes, *, baseline: dict | None = None, llm_review=None, max_entries: int = MAX_ENTRIES, max_total: int = MAX_TOTAL,
             max_ratio: int = MAX_RATIO) -> ScanReport:
    """Escanea un zip en memoria sin extraerlo a disco. Cualquier límite superado → cobertura parcial + hallazgo alto."""
    extra: list[Finding] = []
    reasons: list[str] = []
    if len(blob) > MAX_DOWNLOAD:
        extra.append(_finding("(zip)", "limit-download", "alta", 0, f"descarga de {len(blob)} bytes por encima del tope"))
        return _finish_closed(extra, ["descarga demasiado grande"])
    try:
        zf = zipfile.ZipFile(io.BytesIO(blob))
        infos = zf.infolist()
    except (zipfile.BadZipFile, OSError, ValueError, NotImplementedError) as exc:
        extra.append(_finding("(zip)", "unreadable", "alta", 0, f"zip ilegible ({type(exc).__name__})"))
        return _finish_closed(extra, ["zip ilegible"])
    if len(infos) > max_entries:
        extra.append(_finding("(zip)", "limit-entries", "alta", 0, f"{len(infos)} entradas (tope {max_entries})"))
        return _finish_closed(extra, ["demasiadas entradas"])
    declarado = sum(i.file_size for i in infos)
    if declarado > max_total:
        extra.append(_finding("(zip)", "zip-bomb", "alta", 0, f"descomprimido declarado {declarado} bytes (tope {max_total})"))
        return _finish_closed(extra, ["tamaño descomprimido excesivo"])
    files: dict[str, bytes] = {}
    leido = 0
    for i in infos:
        if i.is_dir():
            continue
        n = i.filename
        if not _safe_rel(n):
            extra.append(_finding(n, "path-traversal", "alta", 0, "ruta fuera de la carpeta de la skill"))
            reasons.append(f"{n}: ruta insegura")
            continue
        if stat.S_ISLNK((i.external_attr >> 16) & 0xFFFF):
            extra.append(_finding(n, "symlink", "alta", 0, "enlace simbólico dentro del zip"))
            reasons.append(f"{n}: enlace simbólico")
            continue
        if i.flag_bits & 0x1:
            extra.append(_finding(n, "encrypted", "alta", 0, "entrada cifrada: no se puede revisar"))
            reasons.append(f"{n}: cifrada")
            continue
        if i.file_size > MAX_FILE:
            extra.append(scanner.too_large(n, i.file_size))
            reasons.append(f"{n}: demasiado grande")
            continue
        if i.compress_size and i.file_size / max(1, i.compress_size) > max_ratio:
            extra.append(_finding(n, "zip-bomb", "alta", 0, f"razón de compresión {i.file_size // max(1, i.compress_size)}:1"))
            reasons.append(f"{n}: razón de compresión sospechosa")
            continue
        try:
            with zf.open(i) as fh:
                data = fh.read(MAX_FILE + 1)             # lectura acotada aunque el tamaño declarado mienta
        except (RuntimeError, zipfile.BadZipFile, OSError, NotImplementedError, ValueError) as exc:
            extra.append(scanner.not_reviewed(n, "unreadable", f"no se pudo leer ({type(exc).__name__})"))
            reasons.append(f"{n}: ilegible")
            continue
        leido += len(data)
        if len(data) > i.file_size or leido > max_total:
            extra.append(_finding(n, "zip-bomb", "alta", 0, "el contenido real supera lo declarado"))
            reasons.append("contenido real mayor que el declarado")
            break
        files[n] = data
        if (i.external_attr >> 16) & 0o111 and (PurePosixPath(n).name.startswith(".")):
            extra.append(_finding(n, "hidden-executable", "alta", 0, "archivo oculto con bit de ejecución"))
    return scan_files(files, reasons=reasons, extra_findings=extra, baseline=baseline, llm_review=llm_review)


def _finish_closed(extra: list[Finding], reasons: list[str]) -> ScanReport:
    rep = ScanReport(coverage_reasons=reasons)
    rep.findings = extra
    return rep


def scan_dir(root, *, baseline: dict | None = None, llm_review=None, max_entries: int = MAX_ENTRIES) -> ScanReport:
    """Escanea una carpeta (sin seguir enlaces simbólicos). Mismos límites que el zip."""
    root = os.fspath(root)
    files: dict[str, bytes] = {}
    extra: list[Finding] = []
    reasons: list[str] = []
    n = 0
    for dp, dns, fns in os.walk(root, followlinks=False):
        dns[:] = [d for d in dns if d != ".git"]
        for fn in fns:
            n += 1
            full = os.path.join(dp, fn)
            rel = os.path.relpath(full, root).replace(os.sep, "/")
            if n > max_entries:
                extra.append(_finding("(carpeta)", "limit-entries", "alta", 0, f"más de {max_entries} archivos"))
                reasons.append("demasiados archivos")
                return scan_files(files, reasons=reasons, extra_findings=extra, baseline=baseline, llm_review=llm_review)
            try:
                st = os.lstat(full)
                if stat.S_ISLNK(st.st_mode):
                    extra.append(_finding(rel, "symlink", "alta", 0, "enlace simbólico: no se sigue"))
                    reasons.append(f"{rel}: enlace simbólico")
                    continue
                if st.st_size > MAX_FILE:
                    extra.append(scanner.too_large(rel, st.st_size))
                    reasons.append(f"{rel}: demasiado grande")
                    continue
                with open(full, "rb") as fh:
                    data = fh.read(MAX_FILE + 1)
                if st.st_mode & 0o111 and fn.startswith("."):
                    extra.append(_finding(rel, "hidden-executable", "alta", 0, "archivo oculto con bit de ejecución"))
                files[rel] = data
            except OSError as exc:
                extra.append(scanner.not_reviewed(rel, "unreadable", f"no se pudo leer ({type(exc).__name__})"))
                reasons.append(f"{rel}: ilegible")
    return scan_files(files, reasons=reasons, extra_findings=extra, baseline=baseline, llm_review=llm_review)
