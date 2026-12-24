"""skills/lint.py — linter de skills (P42). Más estricto que la validación de carga (spec.py): la carga acepta lo que
funciona; el linter exige lo que funciona BIEN con modelos locales.

Errores: name (≤ 64, [a-z0-9-], = carpeta, sin XML, sin «anthropic»/«claude»), description (no vacía, ≤ 1024, sin XML),
referencias rotas o anidadas más de un nivel, rutas absolutas o que salen de la carpeta.
Avisos: description que no está en tercera persona («Yo…», «Puedes…», «I can…», «You can…») o que no dice CUÁNDO
usarla; cuerpo > 500 líneas o > 1.200 tokens estimados (error > 1.500 en skills integradas, `strict`); scripts sin
mención en el cuerpo.
NEW-111: presupuesto duro del nivel 2 (cuerpo que entra al activarse): > 5.000 tokens estimados es ERROR siempre, también en skills
del usuario y de terceros (regla «presupuesto»). Los recursos de nivel 3 (references/, scripts/, assets/) no cuentan: no entran al
índice ni al activarse. `schema_validate` usa `skills-ref validate` (validador de referencia de agentskills.io) SOLO si ya está
instalado; si no, lo dice y no se instala nada.
Con `plantilla=True` (solo las skills integradas, ECO-01): secciones de plantilla y licencia obligatorias; los paquetes
de terceros y las skills del usuario no están sujetos a ella.
Cada hallazgo lleva línea (del SKILL.md) cuando se puede.

1.2 («SkillForge»): si la skill declara el nivel 1 ampliado (`non_triggers`, `required_tools` o `permissions`), o con
`forge=True`, se exige el estándar híbrido completo (`_lint_forge`): disparadores y no disparadores, SKILL.md de ≤ 300 líneas, pasos
numerados, tabla «Recuperación de errores», references/ plano, scripts que compilan y se anuncian con su orden exacta, evals/cases.json
válido y las comprobaciones de seguridad de OWASP Agentic Skills Top 10 que se pueden hacer leyendo (secretos, instrucciones ocultas,
exfiltración, ejecución remota, permisos comodín). Leer no demuestra que una skill sea inocua: por eso los scripts siguen aislados.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from app.skills import spec

_XML = re.compile(r"<[^>]+>")
_MARCA = re.compile(r"anthropic|claude", re.I)
_PRIMERA = re.compile(r"^\s*(yo\b|puedes\b|i can\b|you can\b|i will\b|te ayudo\b|i help\b)", re.I)
_CUANDO = re.compile(r"\b(cuando|úsala|usala|use when|when\b|si (el|la) usuari|para (cuando|si)|al (pedir|preguntar))", re.I)
_REF = re.compile(r"\]\(([^)#\s]+)\)|(?<![\w/])((?:references|scripts|assets)/[\w./-]+)")
BODY_LINES, BODY_TOKENS_WARN, BODY_TOKENS_MAX = 500, 1200, 1500
BODY_TOKENS_HARD = spec.BODY_TOKENS_WARN        # NEW-111: 5.000 tokens (estándar); por encima, la skill no pasa el lint
# ECO-01: plantilla de las skills integradas (descripción = qué y cuándo; el cuerpo = procedimiento + estas tres secciones)
PLANTILLA = ("Cuándo no usarla", "Formato de salida", "Verificación")


# 1.2
FORGE_LINES, FORGE_ERROR_ROWS = 300, 2
RECUPERACION = "Recuperación de errores"
_PASO = re.compile(r"(?m)^\s{0,3}\d+\.\s+\S")


@dataclass
class Finding:
    level: str          # error | aviso
    rule: str
    message: str
    line: int | None = None

    def __str__(self) -> str:
        return f"{self.level.upper():5} {self.rule:12} " + (f"L{self.line}: " if self.line else "") + self.message


def _linea(raw: str, needle: str) -> int | None:
    for i, ln in enumerate(raw.splitlines(), 1):
        if needle in ln:
            return i
    return None


def _tabla_recuperacion(body: str) -> int | None:
    """Filas de datos de la tabla «## Recuperación de errores» (None = no hay sección). Tres columnas: fallo, diagnóstico, arreglo."""
    m = re.search(rf"(?ms)^##\s+{RECUPERACION}\s*$(.*?)(?=^##\s|\Z)", body)
    if not m:
        return None
    filas = [[c.strip() for c in ln.strip().strip("|").split("|")] for ln in m.group(1).splitlines() if ln.strip().startswith("|")]
    datos = [f for f in filas[1:] if not all(re.fullmatch(r":?-+:?", c) for c in f)]
    return sum(1 for f in datos if len(f) == 3 and all(f))


def _lint_scripts(folder: Path, files: list[str], body: str) -> list[Finding]:
    import ast
    out = []
    for rel in (f for f in files if spec.is_script(f)):
        if not rel.startswith("scripts/") or rel.count("/") != 1:
            out.append(Finding("error", "scripts", f"«{rel}»: los ejecutables van sueltos en scripts/"))
            continue
        if Path(rel).suffix.lower() not in (".py", ".sh"):
            out.append(Finding("error", "scripts", f"«{rel}»: solo .py y .sh se pueden ejecutar en los tres sistemas o avisar de que no"))
        if rel not in body:
            out.append(Finding("error", "scripts", f"«{rel}» no aparece en ningún paso: el modelo no sabrá cómo llamarlo"))
        if rel.endswith(".py"):
            try:
                ast.parse((folder / rel).read_text(encoding="utf-8"))
            except (SyntaxError, ValueError, OSError) as exc:
                out.append(Finding("error", "scripts", f"«{rel}» no compila: {exc}"))
    return out


def _lint_seguridad(folder: Path, files: list[str]) -> list[Finding]:
    """OWASP Agentic Skills: lo comprobable sin ejecutar. Reutiliza el escáner de instalación y el detector de credenciales."""
    from app.skills import integrity, secscan
    datos, textos = {}, {}
    for rel in files:
        try:
            datos[rel] = (folder / rel).read_bytes()
            textos[rel] = datos[rel].decode("utf-8")
        except (OSError, UnicodeDecodeError):
            continue
    out = [Finding("error", "seguridad", f"{h['file']}: parece una credencial") for h in integrity.secret_findings(textos)]
    for f in secscan.scan_files(datos).findings:
        if f.severity in ("alta", "media"):
            out.append(Finding("error" if f.severity == "alta" else "aviso", "seguridad", f"{f.file}: {f.message} ({f.rule})",
                               f.line or None))
    return out


def _lint_forge(folder: Path, sk: dict, raw: str) -> list[Finding]:
    from app.skills import ablate
    out: list[Finding] = []
    body = sk["body"]
    err = lambda rule, msg, line=None: out.append(Finding("error", rule, msg, line))           # noqa: E731
    if not sk["triggers"]:
        err("triggers", "faltan `triggers`: frases reales con las que se pide")
    if not sk["non_triggers"]:
        err("non_triggers", "faltan `non_triggers`: frases parecidas que NO deben activarla")
    from app.skills.loader import _non_trigger_hit, _stems, _STOPWORDS
    from app.rag.bm25 import _normalize
    from types import SimpleNamespace
    for frase in sk["non_triggers"]:
        raices = _stems(w for w in _normalize(frase) if w not in _STOPWORDS)
        if not _non_trigger_hit(SimpleNamespace(non_triggers=[frase]), raices):
            err("non_triggers", f"«{frase}» no descarta nada: necesita al menos dos palabras con contenido")
    if not sk["required_tools"]:
        err("required_tools", "falta `required_tools`: herramientas de Andromeda que usa el procedimiento")
    else:
        from app.skills.drafts import known_tool_names
        conocidas = known_tool_names()
        for t in sk["required_tools"]:
            if conocidas and t not in conocidas:
                err("required_tools", f"«{t}» no es una herramienta de Andromeda", _linea(raw, t))
    files = [f for f in spec.list_files(folder) if "__pycache__" not in f and not f.endswith(".DS_Store")]
    scripts = [f for f in files if spec.is_script(f)]
    if sk["permissions"] is None:
        err("permissions", "faltan `permissions` (read, write, network, commands)")
    elif scripts and sk["permissions"]["network"]:
        err("permissions", "los scripts de una skill corren siempre sin red: `network` debe ser []", _linea(raw, "network:"))
    n = raw.count("\n") + 1
    if n > FORGE_LINES:
        err("cuerpo", f"SKILL.md tiene {n} líneas (máx. {FORGE_LINES}); mueve detalle a references/")
    if len(_PASO.findall(body)) < 2:
        err("pasos", "el procedimiento va en pasos numerados y comprobables")
    filas = _tabla_recuperacion(body)
    if filas is None or filas < FORGE_ERROR_ROWS:
        err("recuperacion", f"falta «## {RECUPERACION}» con una tabla fallo | diagnóstico | arreglo de al menos {FORGE_ERROR_ROWS} filas")
    for f in files:
        if f.startswith("references/") and f.count("/") > 1:
            err("referencias", f"«{f}»: references/ es plano, sin subcarpetas")
        elif f.startswith("references/") and f not in body:
            err("referencias", f"«{f}» no se menciona en SKILL.md: nadie lo leerá")
        elif f.startswith("references/") and f.endswith(".md") and re.search(r"(?<![\w/])references/[\w.-]+", (folder / f).read_text(encoding="utf-8", errors="replace")):
            err("referencias", f"«{f}» remite a otra referencia: un solo salto desde SKILL.md")
    try:
        ablate.load_cases(folder)
    except ValueError as exc:
        err("evals", str(exc))
    if re.search(r"(?m)^\s*(andromeda-)?verified\s*:", raw.split("\n---", 1)[0]):
        err("verified", "el sello no se declara: lo concede `andromeda skill ablate`", _linea(raw, "verified"))
    return out + _lint_scripts(folder, files, body) + _lint_seguridad(folder, files)


def lint_folder(folder: Path | str, *, strict: bool = False, plantilla: bool = False, forge: bool = False) -> list[Finding]:
    folder = Path(folder)
    md = folder / "SKILL.md"
    if not md.is_file():
        return [Finding("error", "estructura", "falta SKILL.md")]
    raw = md.read_text(encoding="utf-8", errors="replace")
    pr = spec.parse_text(raw, folder.name)
    out = [Finding("error", e.field, e.message, _linea(raw, f"{e.field}:")) for e in pr.errors]
    if pr.skill is None:
        return out
    sk = pr.skill
    forge = forge or sk["forge"]
    name, desc, body = (sk["id"] if sk.get("legacy") else sk["name"]), sk["description"], sk["body"]
    ln_name, ln_desc = _linea(raw, "name:"), _linea(raw, "description:")
    if _XML.search(name) or _MARCA.search(name):
        out.append(Finding("error", "name", "sin etiquetas XML ni «anthropic»/«claude» en el nombre", ln_name))
    if sk.get("legacy"):
        out.append(Finding("aviso", "formato", "formato antiguo: ejecuta scripts/migrate_skills.py", ln_name))
    if _XML.search(desc):
        out.append(Finding("error", "description", "sin etiquetas XML", ln_desc))
    if _PRIMERA.search(desc):
        out.append(Finding("aviso", "description", "escríbela en tercera persona (qué hace la skill), no «Yo…»/«Puedes…»", ln_desc))
    if not _CUANDO.search(desc):
        out.append(Finding("aviso", "description", "di también CUÁNDO usarla («cuando…», «úsala si…», «use when…»)", ln_desc))
    from app.skills import depth                    # 15-dic: con niveles, cuenta la variante que más pesa (nunca entran juntas)
    lineas, tok = body.count("\n") + 1, spec.est_tokens(depth.largest(body))
    off = raw.count("\n", 0, raw.find(body[:40])) if body else 0
    if lineas > BODY_LINES:
        out.append(Finding("error" if strict else "aviso", "cuerpo", f"{lineas} líneas (máx. {BODY_LINES}); mueve detalle a references/"))
    if tok > BODY_TOKENS_HARD:
        out.append(Finding("error", "presupuesto", f"cuerpo ≈{tok} tokens (máx. {BODY_TOKENS_HARD}): mueve detalle a references/"))
    elif tok > BODY_TOKENS_MAX and strict:
        out.append(Finding("error", "cuerpo", f"≈{tok} tokens (máx. {BODY_TOKENS_MAX} en skills integradas)"))
    elif tok > BODY_TOKENS_WARN:
        out.append(Finding("aviso", "cuerpo", f"≈{tok} tokens (recomendado ≤ {BODY_TOKENS_WARN} para modelos locales)"))
    if plantilla:
        for sec in PLANTILLA:
            if not re.search(rf"^#{{2,3}}\s+{sec}\b", body, re.M):
                out.append(Finding("error", "plantilla", f"falta la sección «## {sec}» (plantilla de skills integradas, ECO-01)"))
        if not sk.get("license"):
            out.append(Finding("error", "license", "las skills integradas declaran su licencia (license: MIT u otra permisiva)", _linea(raw, "name:")))
    for i, ln in enumerate(body.splitlines(), 1):
        for m in _REF.finditer(ln):
            ref = (m.group(1) or m.group(2) or "").strip()
            if not ref or re.match(r"^[a-z]+:", ref):          # URL o esquema: no es un archivo de la skill
                continue
            if ref.startswith("/") or re.match(r"^[A-Za-z]:[\\/]", ref) or ".." in Path(ref).parts:
                out.append(Finding("error", "referencias", f"«{ref}» debe ser relativa y dentro de la skill", off + i))
                continue
            partes = Path(ref).parts
            if len(partes) > 2:
                out.append(Finding("error", "referencias", f"«{ref}»: un solo nivel (references/archivo.md)", off + i))
            elif not (folder / ref).exists():
                out.append(Finding("error", "referencias", f"«{ref}» no existe", off + i))
    for s in [f for f in spec.list_files(folder) if spec.is_script(f)]:
        if Path(s).name not in body:
            if not forge:                                          # en el estándar completo es un error (_lint_scripts)
                out.append(Finding("aviso", "scripts", f"{s} no se menciona en el cuerpo: el modelo no sabrá cuándo usarlo"))
    if forge:
        out += _lint_forge(folder, sk, raw)
    return out


def schema_validate(folder: Path | str, *, timeout: float = 30.0) -> dict:
    """`skills-ref validate <carpeta>` si el validador de referencia YA está instalado (no se instala nada). Entorno mínimo (solo PATH),
    sin shell. {"available": False} si no está; {"available": True, "ok": bool, "output": str} si se ejecutó."""
    import os
    import shutil
    import subprocess
    exe = shutil.which("skills-ref")
    if not exe:
        return {"available": False, "ok": None, "output": "skills-ref no está instalado: solo se aplica la validación propia (spec.py)"}
    env = {"PATH": os.environ.get("PATH", "")}
    try:
        r = subprocess.run([exe, "validate", str(Path(folder))], capture_output=True, text=True, timeout=timeout, env=env,
                           check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"available": True, "ok": False, "output": f"no se pudo ejecutar skills-ref: {exc}"}
    return {"available": True, "ok": r.returncode == 0, "output": (r.stdout + r.stderr)[-4000:]}


def lint_all(root: Path | str, *, strict: bool = False, plantilla: bool = False, forge: bool = False) -> dict[str, list[Finding]]:
    root = Path(root)
    from app.skills.loader import CATEGORIES                 # NEW-110: carpetas de categoría (llm/) → se lintan sus skills como «llm/<id>»
    out = {}
    for d in sorted(root.iterdir()):
        if not d.is_dir() or d.name.startswith("."):
            continue
        if d.name in CATEGORIES and not (d / "SKILL.md").exists():
            out.update({f"{d.name}/{c.name}": lint_folder(c, strict=strict, plantilla=plantilla, forge=forge)
                        for c in sorted(d.iterdir()) if c.is_dir() and not c.name.startswith(".")})
            continue
        out[d.name] = lint_folder(d, strict=strict, plantilla=plantilla, forge=forge)
    return out


def has_errors(res: dict[str, list[Finding]] | list[Finding]) -> bool:
    items = res if isinstance(res, list) else [f for v in res.values() for f in v]
    return any(f.level == "error" for f in items)
