"""
skills/spec.py — parser y validador del estándar abierto Agent Skills (agentskills.io, §4.7).

Una skill es una carpeta con `SKILL.md` (frontmatter YAML + cuerpo) y, opcionales,
`scripts/`, `references/` y `assets/`. Este módulo NO ejecuta nada: sólo lee y valida.

Reglas (de la especificación):
  name           obligatorio, 1–64, minúsculas/números/guiones, sin guion al principio/fin ni `--`,
                 igual al nombre de la carpeta.
  description    obligatorio, 1–1024: qué hace y cuándo usarla.
  license        opcional · compatibility ≤ 500 · metadata: mapa texto→texto
  allowed-tools  opcional, cadena separada por espacios (experimental). Sólo se MUESTRA.

Nivel 1 ampliado (1.2, «SkillForge»), de primer nivel y opcional:
  triggers       lista de frases que deben activarla (equivale a metadata.andromeda-triggers)
  non_triggers   lista de frases que NO deben activarla: si una frase aparece entera en el mensaje, el router la descarta
  required_tools lista de herramientas de Andromeda que el procedimiento necesita
  permissions    {read, write, network, commands}: lo que sus scripts pueden tocar. Sin comodines (ver `parse_permissions`)
Con cualquiera de los tres últimos, `skill["forge"]` es True y el linter exige el estándar completo.

  scope          dónde vale: `global` (por defecto) o un entorno, `env:docs | env:slides | env:sheets | env:canva | env:board | env:data | env:code`.
                 Un entorno solo ve las globales y las suyas; el chat, solo las globales (`router.route(scope=…)`)

Compatibilidad con el formato antiguo de Andromeda (se mantiene en la 1.2): `triggers` y
`specialists` de primer nivel, y `name` como nombre «para mostrar» («Code Review»). Se cargan, pero con
aviso; los campos propios nuevos viven en `metadata.andromeda-triggers` / `metadata.andromeda-specialists`.
"""
from __future__ import annotations

import errno
import hashlib
import io
import os
import re
import shutil
import tempfile
import unicodedata
import zipfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

import yaml

from app.platform_support.fastyaml import safe_load as _fast_safe_load

NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_LEGACY_NAME = re.compile(r"^[^\W_]+(?: [^\W_]+)*$")          # «Code Review», «Greeter»: palabras sueltas, sin guiones
_FRONT = re.compile(r"\A﻿?---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n(.*))?\Z", re.S)

MAX_NAME, MAX_DESC, MAX_COMPAT = 64, 1024, 500
BODY_LINES_WARN, BODY_TOKENS_WARN = 500, 5000
KNOWN = {"name", "description", "license", "compatibility", "metadata", "allowed-tools"}
# NEW-62: claves de Claude Code que se TRADUCEN a metadata estándar (no se ignoran): quién invoca y dónde se ejecuta.
CLAUDE_KEYS = {"disable-model-invocation", "user-invocable", "context"}
LEGACY_KEYS = {"triggers", "specialists"}
FORGE_KEYS = {"non_triggers", "required_tools", "permissions"}        # 1.2: nivel 1 ampliado

SCOPES = ("global", "env:docs", "env:slides", "env:sheets", "env:canva", "env:board", "env:data", "env:code")

# límites de importación (zip)
ZIP_MAX_FILES, ZIP_MAX_TOTAL, ZIP_MAX_FILE, ZIP_MAX_RATIO = 300, 20 * 1024 * 1024, 5 * 1024 * 1024, 200


PERMISSION_KEYS = ("read", "write", "network", "commands")
_SHELLS = frozenset({"sh", "bash", "zsh", "dash", "fish", "cmd", "powershell", "pwsh", "sudo", "su", "doas", "env", "xargs", "eval"})
_PERM_CMD = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,63}$")


def _path_problem(p: str) -> str | None:
    """Motivo por el que un patrón de ruta no vale como permiso mínimo, o None."""
    q = p.replace("\\", "/").strip()
    if not q:
        return "ruta vacía"
    if q.startswith(("/", "~", "$", "%")) or re.match(r"^[A-Za-z]:", q):
        return f"«{p}» debe ser relativa al proyecto (nada de rutas absolutas ni de la carpeta personal)"
    partes = q.split("/")
    if ".." in partes:
        return f"«{p}» no puede salir del proyecto"
    if not re.sub(r"[*?./\[\]]", "", q):
        return f"«{p}» es un comodín total: concreta la carpeta o la extensión"
    return None


def parse_permissions(raw) -> tuple[dict | None, list[str]]:
    """`permissions` de una skill o de un plugin → ({read, write, network, commands}, errores). None = no declarado.
    Mínimo privilegio: rutas relativas y acotadas, hosts concretos («*.dominio» como mucho) y programas por su nombre."""
    if raw is None:
        return None, []
    if not isinstance(raw, dict):
        return None, ["debe ser un mapa con read, write, network y commands"]
    err = [f"clave desconocida «{k}»" for k in raw if k not in PERMISSION_KEYS]
    out: dict[str, list] = {k: [] for k in PERMISSION_KEYS}
    for k in PERMISSION_KEYS:
        v = raw.get(k)
        if v is None:
            continue
        if not isinstance(v, list) or any(not isinstance(x, str) or not x.strip() for x in v):
            err.append(f"«{k}» debe ser una lista de textos ([] = nada)")
            continue
        for x in (y.strip() for y in v):
            if k in ("read", "write"):
                why = _path_problem(x)
            elif k == "commands":
                why = (f"«{x}» no es el nombre de un programa concreto" if not _PERM_CMD.match(x)
                       else f"«{x}» permitiría ejecutar cualquier cosa" if x.lower().removesuffix(".exe") in _SHELLS else None)
            else:
                from app.skills.policy import parse_network
                why = "; ".join(parse_network(x)[1]) or None
            if why:
                err.append(f"{k}: {why}")
            else:
                out[k].append(x)
    return out, err


def path_allowed(patterns: list[str], rel: str) -> bool:
    """¿La ruta relativa `rel` cae en alguno de los patrones? `carpeta/` o `carpeta/**` = todo lo de dentro; «*» no cruza carpetas."""
    rel = rel.replace("\\", "/")
    if rel.startswith("./"):
        rel = rel[2:]
    for p in patterns:
        q = p.replace("\\", "/")
        if q.startswith("./"):
            q = q[2:]
        if q.endswith("/"):
            q += "**"
        rx = "".join("(?:.*/)?" if t == "**/" else ".*" if t == "**" else "[^/]*" if t == "*" else "[^/]" if t == "?" else re.escape(t)
                     for t in re.split(r"(\*\*/|\*\*|\*|\?)", q))
        if re.fullmatch(rx, rel):
            return True
    return False


def _phrases(v, campo: str, r: "ParseResult", file: str) -> list[str]:
    if v is None:
        return []
    if not isinstance(v, list) or any(not isinstance(x, str) or not x.strip() for x in v):
        r.errors.append(Issue(campo, "debe ser una lista de textos", file))
        return []
    return [" ".join(x.split()) for x in v]


def est_tokens(text: str) -> int:
    """Estimación barata (≈ 4 caracteres por token). No es una medida: sirve para presupuestar."""
    return (len(text) + 3) // 4


@dataclass
class Issue:
    field: str
    message: str
    file: str = "SKILL.md"

    def __str__(self) -> str:
        return f"{self.file}: [{self.field}] {self.message}"


@dataclass
class ParseResult:
    skill: dict | None = None
    errors: list[Issue] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors and self.skill is not None


def slugify(text: str) -> str:
    return re.sub(r"-{2,}", "-", re.sub(r"[^a-z0-9]+", "-", (text or "").strip().lower())).strip("-")[:MAX_NAME]


def parse_text(raw: str, folder: str, file: str = "SKILL.md") -> ParseResult:
    r = ParseResult()
    m = _FRONT.match(raw or "")
    if not m:
        r.errors.append(Issue("frontmatter", "falta el bloque YAML entre «---» al principio del archivo", file))
        return r
    try:
        fm = _fast_safe_load(m.group(1))
    except yaml.YAMLError as exc:
        msg = str(exc).splitlines()[0] if str(exc) else "YAML inválido"
        mark = getattr(exc, "problem_mark", None)
        r.errors.append(Issue("frontmatter", f"YAML inválido (línea {mark.line + 2 if mark else '?'}): {msg}", file))
        return r
    if not isinstance(fm, dict):
        r.errors.append(Issue("frontmatter", "el frontmatter debe ser un mapa «clave: valor»", file))
        return r
    body = (m.group(2) or "").strip()

    name = fm.get("name")
    display = None
    if not isinstance(name, str) or not name.strip():
        r.errors.append(Issue("name", "obligatorio (texto de 1 a 64 caracteres)", file))
    else:
        name = name.strip()
        if len(name) > MAX_NAME:
            r.errors.append(Issue("name", f"máximo {MAX_NAME} caracteres (tiene {len(name)})", file))
        elif NAME_RE.match(name):
            if name != folder:
                r.errors.append(Issue("name", f"«{name}» debe ser igual al nombre de la carpeta «{folder}»", file))
        elif "metadata" not in fm and _LEGACY_NAME.match(name) and NAME_RE.match(folder):
            display = name                                         # formato antiguo: nombre para mostrar
            r.warnings.append(f"formato antiguo: «{name}» es un nombre para mostrar; el estándar pide name: {folder}")
        else:
            r.errors.append(Issue("name", f"«{name}» no es válido: minúsculas, números y guiones; sin guion al principio/fin "
                                          "ni «--»", file))

    desc = fm.get("description")
    if not isinstance(desc, str) or not desc.strip():
        r.errors.append(Issue("description", "obligatoria: qué hace la skill y cuándo usarla", file))
        desc = ""
    else:
        desc = " ".join(desc.split())                              # plegado de líneas; el texto NO se recorta (F44)
        if len(desc) > MAX_DESC:
            r.errors.append(Issue("description", f"máximo {MAX_DESC} caracteres (tiene {len(desc)})", file))

    lic = fm.get("license")
    if lic is not None and not isinstance(lic, str):
        r.errors.append(Issue("license", "debe ser texto", file))
    comp = fm.get("compatibility")
    if comp is not None:
        if not isinstance(comp, str):
            r.errors.append(Issue("compatibility", "debe ser texto", file))
        elif len(comp) > MAX_COMPAT:
            r.errors.append(Issue("compatibility", f"máximo {MAX_COMPAT} caracteres (tiene {len(comp)})", file))

    meta = fm.get("metadata", {})
    if meta is None:
        meta = {}
    if not isinstance(meta, dict) or any(not isinstance(k, str) or not isinstance(v, (str, int, float, bool)) for k, v in meta.items()):
        r.errors.append(Issue("metadata", "debe ser un mapa de texto a texto", file))
        meta = {}
    meta = {str(k): str(v) for k, v in meta.items()}
    # NEW-62: «disable-model-invocation: true» → solo el usuario; «user-invocable: false» → solo el modelo; «context: fork» →
    # se ejecuta en un subagente. Lo declarado en metadata manda; estas claves solo lo rellenan si falta.
    if "andromeda-invocation" not in meta:
        if fm.get("disable-model-invocation") is True:
            meta["andromeda-invocation"] = "user"
        elif fm.get("user-invocable") is False:
            meta["andromeda-invocation"] = "model"
    if "andromeda-context" not in meta and str(fm.get("context") or "").strip().lower() == "fork":
        meta["andromeda-context"] = "subagent"

    at = fm.get("allowed-tools", "")
    if isinstance(at, list) and all(isinstance(x, str) for x in at):
        at = " ".join(at)
        r.warnings.append("allowed-tools debería ser una cadena separada por espacios, no una lista")
    if at is None:
        at = ""
    if not isinstance(at, str):
        r.errors.append(Issue("allowed-tools", "debe ser una cadena separada por espacios", file))
        at = ""

    triggers = meta.get("andromeda-triggers", "")
    specialists = meta.get("andromeda-specialists", "")
    forge = bool(FORGE_KEYS & set(fm))
    non_triggers = _phrases(fm.get("non_triggers"), "non_triggers", r, file)
    required_tools = _phrases(fm.get("required_tools"), "required_tools", r, file)
    permissions, perm_err = parse_permissions(fm.get("permissions"))
    for e in perm_err:
        r.errors.append(Issue("permissions", e, file))
    if forge:
        _phrases(fm.get("triggers"), "triggers", r, file)          # en el nivel 1 ampliado es una lista, no una cadena
    scope = str(fm.get("scope") or "global").strip().lower()
    if scope not in SCOPES:
        r.errors.append(Issue("scope", f"«{scope}» no existe; valores: " + ", ".join(SCOPES), file))
    legacy_used = [k for k in LEGACY_KEYS if k in fm and not (forge and k == "triggers")]
    if "triggers" in fm and not triggers:
        t = fm["triggers"]
        triggers = " ".join(map(str, t)) if isinstance(t, list) else str(t or "")
    if "specialists" in fm and not specialists:
        s = fm["specialists"]
        specialists = ",".join(map(str, s)) if isinstance(s, list) else str(s or "")
    if legacy_used:
        r.warnings.append("campos antiguos de primer nivel (" + ", ".join(sorted(legacy_used)) +
                          "): pásalos a metadata.andromeda-triggers / metadata.andromeda-specialists")
    desconocidos = sorted(set(fm) - KNOWN - LEGACY_KEYS - CLAUDE_KEYS - FORGE_KEYS - {"scope"})
    if desconocidos:
        r.warnings.append("campos desconocidos ignorados: " + ", ".join(map(str, desconocidos)))

    if body.count("\n") + 1 > BODY_LINES_WARN and body:
        r.warnings.append(f"el cuerpo supera las {BODY_LINES_WARN} líneas recomendadas; mueve detalle a references/")
    if est_tokens(body) > BODY_TOKENS_WARN:
        r.warnings.append(f"el cuerpo supera ≈{BODY_TOKENS_WARN} tokens recomendados")

    if meta.get("andromeda-network"):                       # NEW-41: una declaración de red mal formada no se carga a medias
        from app.skills.policy import parse_network
        for e in parse_network(meta["andromeda-network"])[1]:
            r.errors.append(Issue("metadata.andromeda-network", e, file))

    if r.errors:
        return r
    spec_list = [x.strip() for x in re.split(r"[,\n]", str(specialists).strip("[]")) if x.strip()]
    r.skill = {"id": folder, "name": display or name, "description": desc, "license": lic or "", "compatibility": comp or "",
               "metadata": meta, "allowed_tools": at.split(), "triggers": str(triggers).strip(), "specialists": spec_list,
               "body": body, "legacy": bool(display or legacy_used), "forge": forge, "non_triggers": non_triggers,
               "required_tools": required_tools, "permissions": permissions, "scope": scope}
    return r


def parse_skill_file(path: Path | str) -> ParseResult:
    p = Path(path)
    try:
        with open(p, "rb") as fh:                                  # N4-010: nunca más de ZIP_MAX_FILE bytes
            blob = fh.read(ZIP_MAX_FILE + 1)
        if len(blob) > ZIP_MAX_FILE:
            return ParseResult(errors=[Issue("archivo", f"demasiado grande (> {ZIP_MAX_FILE} bytes)", p.name)])
        raw = blob.decode("utf-8").replace("\r\n", "\n")     # los cortes por párrafos y secciones buscan «\n»
    except (OSError, UnicodeDecodeError) as exc:
        return ParseResult(errors=[Issue("archivo", f"no se pudo leer: {exc}", p.name)])
    return parse_text(raw, p.parent.name, p.name)


SCRIPT_DIRS = ("scripts",)
SCRIPT_EXT = {".sh", ".bash", ".ps1", ".bat", ".cmd", ".py", ".js", ".rb", ".pl", ".exe"}


def list_files(folder: Path, limit: int | None = None) -> list[str]:
    """Archivos regulares (sin enlaces) en orden. Con `limit` el recorrido se corta al llegar a ese número (N4-010)."""
    out = []
    if limit is None:
        for p in sorted(folder.rglob("*")):
            if p.is_file() and not p.is_symlink():
                out.append(p.relative_to(folder).as_posix())
        return out
    for dirpath, dirs, names in os.walk(folder):                  # no sigue enlaces a carpetas
        dirs.sort()
        for n in sorted(names):
            p = Path(dirpath) / n
            if p.is_file() and not p.is_symlink():
                out.append(p.relative_to(folder).as_posix())
                if len(out) >= limit:
                    return out
    return out


def _scannable(rel: str) -> bool:
    return rel == "SKILL.md" or rel.lower().endswith((".md", ".txt")) or is_script(rel)


def is_script(rel: str) -> bool:
    parts = PurePosixPath(rel).parts
    return (len(parts) > 1 and parts[0] in SCRIPT_DIRS) or PurePosixPath(rel).suffix.lower() in SCRIPT_EXT


def validate_folder(folder: Path | str) -> dict:
    """`skills validate <carpeta>`: errores, avisos y archivos de una carpeta de skill.
    `ok`/`format_valid` dicen solo que el FORMATO es válido; `scan.scan_status` dice si el escaneo fue completo (N4-010)."""
    f = Path(folder)
    if not (f / "SKILL.md").is_file():
        return {"ok": False, "format_valid": False, "errors": [str(Issue("archivo", "no existe SKILL.md en la carpeta"))],
                "warnings": [], "files": []}
    r = parse_skill_file(f / "SKILL.md")
    files = list_files(f, limit=ZIP_MAX_FILES + 1)
    warnings = list(r.warnings)
    from app.skills import scanner
    found = []
    sin_escanear: list[str] = []
    if len(files) > ZIP_MAX_FILES:                                # recorrido acotado: el resto no se enumera ni se lee
        files = files[:ZIP_MAX_FILES]
        warnings.append(f"hay más de {ZIP_MAX_FILES} archivos: solo se han inventariado y revisado los primeros")
        found.append(scanner.not_reviewed("(resto de la carpeta)", "scan-quota", f"más de {ZIP_MAX_FILES} archivos"))
    leido = 0
    for rel in files:
        if not _scannable(rel):
            sin_escanear.append(rel)
            continue
        try:
            tam = (f / rel).stat().st_size
        except OSError:
            tam = 0
        if leido + min(tam, scanner.MAX_SCAN_BYTES) > scanner.MAX_SCAN_TOTAL:
            found.append(scanner.not_reviewed(rel, "scan-quota", "cuota total de lectura agotada"))
            continue
        leido += min(tam, scanner.MAX_SCAN_BYTES)
        if tam > scanner.MAX_SCAN_BYTES:                              # grande: ni se abre
            found.append(scanner.too_large(rel, tam))
            continue
        try:
            with open(f / rel, "rb") as fh:
                blob = fh.read(scanner.MAX_SCAN_BYTES + 1)
        except OSError as exc:
            found.append(scanner.not_reviewed(rel, "unreadable", f"no se pudo leer ({type(exc).__name__})"))
            continue
        found += scanner.scan_file(rel, blob, script=is_script(rel))
    return {"ok": r.ok, "format_valid": r.ok, "errors": [str(e) for e in r.errors], "warnings": warnings, "files": files,
            "scripts": [x for x in files if is_script(x)], "name": (r.skill or {}).get("id", f.name),
            "scan": scanner.summarize(found, sin_escanear)}


# ── zip ─────────────────────────────────────────────────────────────────────
AVISO_FUENTES = ("Una skill puede contener scripts e instrucciones que te inducen a enviar datos fuera. "
                 "Instálala sólo si confías en quien la escribió; los scripts NO se ejecutan salvo que los actives tú.")


def _bad(msg: str) -> dict:
    return {"ok": False, "format_valid": False, "errors": [msg], "warnings": [], "files": [], "scripts": [], "name": "",
            "warning": AVISO_FUENTES}


def _canon(n: str) -> str:
    """Clave canónica de una ruta del zip: separadores, Unicode y mayúsculas no distinguen dos entradas (N4-008)."""
    return unicodedata.normalize("NFC", n.replace("\\", "/")).casefold()


def _hash_entry(z: zipfile.ZipFile, i: zipfile.ZipInfo) -> tuple[str, bytes | None]:
    """sha256 de la entrada, leída por trozos y sin pasar nunca del tamaño declarado. Devuelve también los bytes si caben
    en el tope del escáner (para escanearlos sin una segunda lectura); si no, None."""
    h = hashlib.sha256()
    n = 0
    chunks: list[bytes] | None = [] if i.file_size <= _scanner_cap() else None
    with z.open(i) as fh:
        while chunk := fh.read(65536):
            n += len(chunk)
            if n > i.file_size or n > ZIP_MAX_FILE:
                raise ValueError(f"el contenido real de {i.filename} supera el tamaño declarado")
            h.update(chunk)
            if chunks is not None:
                chunks.append(chunk)
    if n != i.file_size:
        raise ValueError(f"el contenido real de {i.filename} no coincide con el tamaño declarado")
    return h.hexdigest(), (b"".join(chunks) if chunks is not None else None)


def _scanner_cap() -> int:
    from app.skills import scanner
    return scanner.MAX_SCAN_BYTES


def inspect_zip(data: bytes) -> dict:
    """Valida un .zip de skill SIN extraerlo al disco. Devuelve vista previa (archivos, scripts, errores, hashes).
    `ok`/`format_valid` = formato válido; `scan.scan_status` = si el escaneo cubrió todo el inventario (N4-010)."""
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        return _bad("el archivo no es un .zip válido")
    infos = [i for i in z.infolist() if not i.is_dir()]
    if not infos:
        return _bad("el .zip está vacío")
    if len(infos) > ZIP_MAX_FILES:
        return _bad(f"demasiados archivos ({len(infos)} > {ZIP_MAX_FILES})")
    total = 0
    names = []
    vistos: set[str] = set()
    for i in infos:
        n = i.filename.replace("\\", "/")
        if n.startswith("/") or ".." in n.split("/") or re.match(r"^[A-Za-z]:", n):
            return _bad(f"ruta peligrosa en el .zip: {i.filename}")
        if {"", ".", ".."} & set(n.split("/")) or any(ord(c) < 32 for c in n):
            return _bad(f"ruta no canónica en el .zip: {i.filename!r}")
        if (i.external_attr >> 16) & 0o170000 == 0o120000:
            return _bad(f"enlace simbólico no permitido: {i.filename}")
        if i.file_size > ZIP_MAX_FILE:
            return _bad(f"archivo demasiado grande: {i.filename}")
        if i.compress_size and i.file_size / max(i.compress_size, 1) > ZIP_MAX_RATIO and i.file_size > 1_000_000:
            return _bad(f"relación de compresión sospechosa: {i.filename}")
        k = _canon(n)
        if k in vistos:                                           # mismo archivo dos veces (o solo difiere en mayúsculas/Unicode/«\\»)
            return _bad(f"entrada duplicada en el .zip: {i.filename}")
        vistos.add(k)
        total += i.file_size
        names.append((n, i))
    padres = {"/".join(k.split("/")[:j]) for k in vistos for j in range(1, len(k.split("/")))}
    if padres & vistos:
        return _bad("el .zip tiene un archivo y una carpeta con el mismo nombre")
    if total > ZIP_MAX_TOTAL:
        return _bad("el contenido descomprimido es demasiado grande")
    roots = {PurePosixPath(n).parts[0] for n, _ in names if len(PurePosixPath(n).parts) > 1}
    if "SKILL.md" in [n for n, _ in names]:
        return _bad("el .zip debe contener UNA carpeta con el SKILL.md dentro (nombre-de-la-skill/SKILL.md)")
    if len(roots) != 1 or any(len(PurePosixPath(n).parts) < 2 for n, _ in names):
        return _bad("el .zip debe contener una sola carpeta de skill")
    root = next(iter(roots))
    skill_md = next((i for n, i in names if n == f"{root}/SKILL.md"), None)
    if skill_md is None:
        return _bad(f"falta {root}/SKILL.md")
    files = [n[len(root) + 1:] for n, _ in names]
    scripts = [f for f in files if is_script(f)]
    warning = AVISO_FUENTES
    from app.skills import scanner
    found = []
    sin_escanear: list[str] = []
    hashes: dict[str, str] = {}
    leido = 0
    contenido_md = b""
    try:
        for n, i in names:
            rel = n[len(root) + 1:]
            digest, blob = _hash_entry(z, i)
            hashes[rel] = digest
            if rel == "SKILL.md":
                contenido_md = blob if blob is not None else z.read(i)
            if not _scannable(rel):
                sin_escanear.append(rel)
            elif blob is None:                                    # N4-010: grande → no se escanea ni se retiene entero
                found.append(scanner.too_large(rel, i.file_size))
            elif leido + len(blob) > scanner.MAX_SCAN_TOTAL:
                found.append(scanner.not_reviewed(rel, "scan-quota", "cuota total de lectura agotada"))
            else:
                leido += len(blob)
                found += scanner.scan_file(rel, blob, script=is_script(rel))
    except (zipfile.BadZipFile, ValueError, RuntimeError, NotImplementedError, EOFError) as exc:
        return _bad(f"el .zip está dañado o no es coherente: {str(exc)[:160]}")
    r = parse_text(contenido_md.decode("utf-8", "replace"), root)
    return {"ok": r.ok, "format_valid": r.ok, "errors": [str(e) for e in r.errors], "warnings": r.warnings, "files": files,
            "scripts": scripts, "name": root, "warning": warning, "total_bytes": total, "hashes": hashes,
            "scan": scanner.summarize(found, sin_escanear), "description": (r.skill or {}).get("description", "")}


def extract_zip(data: bytes, dest_parent: Path) -> Path:
    """Extrae un zip YA inspeccionado a dest_parent/<nombre>. Lanza ValueError si no es válido o ya existe.
    N4-009: staging ÚNICO por llamada (mkdtemp) y publicación sin sobrescribir; solo se borra lo propio.
    N4-008: lo escrito debe tener exactamente el inventario y los hashes de la vista previa."""
    info = inspect_zip(data)
    if not info["ok"]:
        raise ValueError("; ".join(info["errors"]))
    dest_parent = Path(dest_parent)
    dest_parent.mkdir(parents=True, exist_ok=True)
    nombre = info["name"]
    dest = dest_parent / nombre
    if dest.exists():
        raise ValueError(f"ya existe una skill llamada «{nombre}»; bórrala o renómbrala antes")
    z = zipfile.ZipFile(io.BytesIO(data))
    tmp = Path(tempfile.mkdtemp(prefix=".incoming-", dir=dest_parent))
    propio = tmp.resolve()
    try:
        escrito: dict[str, str] = {}
        for i in z.infolist():
            if i.is_dir():
                continue
            rel = i.filename.replace("\\", "/")
            target = (tmp / rel).resolve()
            if not target.is_relative_to(propio):
                raise ValueError("ruta fuera de la carpeta")
            target.parent.mkdir(parents=True, exist_ok=True)
            h = hashlib.sha256()
            n = 0
            with z.open(i) as src, open(target, "xb") as out:     # «x»: nunca sobrescribe lo ya escrito en este staging
                while chunk := src.read(65536):
                    n += len(chunk)
                    if n > i.file_size:
                        raise ValueError(f"el contenido real de {i.filename} supera el tamaño declarado")
                    h.update(chunk)
                    out.write(chunk)
            escrito[rel[len(nombre) + 1:]] = h.hexdigest()
        if escrito != info["hashes"]:
            raise ValueError("el contenido extraído no coincide con la vista previa")
        try:
            os.rename(tmp / nombre, dest)                         # atómico y NO sobrescribe una carpeta con contenido
        except OSError as exc:
            if isinstance(exc, FileExistsError) or exc.errno in (errno.EEXIST, errno.ENOTEMPTY, errno.ENOTDIR, errno.EISDIR) \
                    or dest.exists():
                raise ValueError(f"ya existe una skill llamada «{nombre}»; bórrala o renómbrala antes") from exc
            raise
    finally:
        if tmp.parent.resolve() == dest_parent.resolve() and tmp.name.startswith(".incoming-"):
            shutil.rmtree(tmp, ignore_errors=True)
    return dest


def build_zip(folder: Path) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for rel in list_files(folder):
            z.write(folder / rel, f"{folder.name}/{rel}")
    return buf.getvalue()
