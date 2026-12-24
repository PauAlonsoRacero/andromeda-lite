"""agent/subagent_files.py — CC-05: subagentes definidos como archivos Markdown del PROYECTO (`.andromeda/agents/*.md`) o del USUARIO
(`<datos>/agents/*.md`), con validación estricta.

Formato (frontmatter YAML + cuerpo = prompt de sistema):
  name (= nombre del archivo), description, tools (lista blanca), disallowedTools, model (inherit|fast|balanced|strong),
  maxTurns (1–12; alias max_iter), max_output_tokens, role (worker|reviewer|verifier|reader), isolation (none|copy), permissionMode (solo plan).

Reglas (G-12: ningún texto concede permisos):
  · Clave desconocida, `hooks`, `skills` o `permissionMode` ≠ plan → el archivo se RECHAZA entero (no se «arregla» ni se carga a medias).
  · `model`: en Lite hay UNA generación local activa; solo se admite inherit o un nivel (fast|balanced|strong), nunca un modelo arbitrario.
  · Las herramientas efectivas siguen siendo `lista ∩ herramientas del padre ∩ solo lectura no externas` (`subagents.allowed_tools`);
    `isolation: copy` (rol worker) es lo único que añade escritura, y solo en una copia aislada dentro de Andromeda Code.
  · Los perfiles del PROYECTO solo se ofrecen si la carpeta es de confianza; nunca sustituyen a uno integrado y el del proyecto gana al del usuario.
  · Enlaces simbólicos, archivos > 16 KiB y más de 30 por carpeta se rechazan.
"""
from __future__ import annotations

import re
from pathlib import Path

import yaml

from app.harness import project_agents
from app.harness import subagents as sa

MAX_BYTES = 16 * 1024
MAX_FILES = 30
MAX_TURNS = 12
ALLOWED_KEYS = frozenset({"name", "description", "tools", "disallowedTools", "model", "maxTurns", "max_iter", "max_output_tokens",
                          "role", "isolation", "permissionMode"})
UNSUPPORTED = {"hooks": "los hooks no se pueden definir en un subagente (los gestiona el motor de hooks del usuario)",
               "skills": "las skills precargadas en subagentes no están soportadas"}
RESERVED = frozenset({"lector"})                       # interno: lo lanza el propio bucle
CHILD_ROLES = ("worker", "reviewer", "verifier", "reader")


class AgentFileError(ValueError):
    pass


def _names(v, key: str) -> list[str]:
    if v is None:
        return []
    if isinstance(v, str):
        v = [x.strip() for x in v.split(",") if x.strip()]
    if not isinstance(v, list) or not all(isinstance(x, str) and re.fullmatch(r"[A-Za-z0-9_.:-]{1,64}", x) for x in v):
        raise AgentFileError(f"{key} debe ser una lista de nombres de herramienta")
    return list(dict.fromkeys(v))


def parse_file(path: Path, *, source: str, known_tools=None) -> "sa.AgentSpec":
    p = Path(path)
    if p.is_symlink():
        raise AgentFileError("los enlaces simbólicos no se admiten")
    try:
        if p.stat().st_size > MAX_BYTES:
            raise AgentFileError(f"supera {MAX_BYTES // 1024} KiB")
        raw = p.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise AgentFileError("no se puede leer como UTF-8") from exc
    m = re.match(r"\A---\s*\n(.*?)\n---\s*\n?(.*)\Z", raw, re.S)
    if not m:
        raise AgentFileError("falta el frontmatter (--- … ---)")
    try:
        fm = yaml.safe_load(m.group(1)) or {}
    except yaml.YAMLError as exc:
        raise AgentFileError("frontmatter YAML inválido") from exc
    if not isinstance(fm, dict):
        raise AgentFileError("el frontmatter debe ser un mapa YAML")
    for k in fm:
        if k in UNSUPPORTED:
            raise AgentFileError(f"«{k}»: {UNSUPPORTED[k]}")
        if k not in ALLOWED_KEYS:
            raise AgentFileError(f"clave desconocida «{str(k)[:40]}»")
    name = fm.get("name")
    if name != p.stem:
        raise AgentFileError(f"name debe ser «{p.stem}»")
    if name in RESERVED:
        raise AgentFileError("nombre reservado")
    prompt = m.group(2).strip()
    if not prompt:
        raise AgentFileError("el cuerpo (prompt) está vacío")
    if "permissionMode" in fm and str(fm["permissionMode"]).strip().lower() not in ("plan", "read-only", "readonly"):
        raise AgentFileError("permissionMode solo puede ser plan: un archivo no concede permisos")
    model = str(fm.get("model") or "inherit").strip().lower()
    if model not in ("inherit", *sa.LEVELS):
        raise AgentFileError("model: en Andromeda solo hay una generación local activa; usa inherit, fast, balanced o strong")
    role = str(fm.get("role") or "reviewer")
    if role not in CHILD_ROLES:
        raise AgentFileError(f"role debe ser {'|'.join(CHILD_ROLES)}")
    iso = str(fm.get("isolation") or "none").strip().lower()
    if iso not in ("none", "copy"):
        raise AgentFileError("isolation debe ser none o copy")
    if iso == "copy" and role != "worker":
        raise AgentFileError("isolation: copy solo con role: worker")
    tools = _names(fm.get("tools"), "tools")
    vetadas = set(_names(fm.get("disallowedTools"), "disallowedTools"))
    turns = fm.get("maxTurns", fm.get("max_iter", 4))
    try:
        turns = int(turns)
        out_tok = int(fm.get("max_output_tokens") or 400)
    except (TypeError, ValueError) as exc:
        raise AgentFileError("maxTurns y max_output_tokens deben ser enteros") from exc
    if isinstance(fm.get("maxTurns", 0), bool) or not 1 <= turns <= MAX_TURNS:
        raise AgentFileError(f"maxTurns debe estar entre 1 y {MAX_TURNS}")
    if not 50 <= out_tok <= 2000:
        raise AgentFileError("max_output_tokens debe estar entre 50 y 2000")
    if not tools:
        raise AgentFileError("tools no puede estar vacío (lista blanca explícita)")
    spec = sa.AgentSpec(name, str(fm.get("description") or "")[:300], "fast" if model == "inherit" else model,
                        [t for t in tools if t not in vetadas], turns, out_tok, prompt, role, iso == "copy",
                        source=source, disallowed=sorted(vetadas))
    if not spec.tools:
        raise AgentFileError("disallowedTools deja el agente sin herramientas")
    try:
        return sa.validate_spec(spec, known_tools)
    except sa.SubagentError as exc:
        raise AgentFileError(str(exc)) from exc


def _scan(directory: Path, source: str, known_tools) -> tuple[dict, list]:
    out, errors = {}, []
    if not directory.is_dir() or directory.is_symlink():
        return out, errors
    files = sorted(directory.glob("*.md"))
    for f in files[:MAX_FILES]:
        try:
            out[f.stem] = parse_file(f, source=source, known_tools=known_tools)
        except AgentFileError as exc:
            errors.append({"file": f.name, "source": source, "error": str(exc)})
    if len(files) > MAX_FILES:
        errors.append({"file": "", "source": source, "error": f"más de {MAX_FILES} archivos: se ignoran los sobrantes"})
    return out, errors


def discover(root: Path | None, data_dir: Path | None, *, trusted: bool, builtin: dict | None = None, known_tools=None) -> dict:
    """{profiles: {nombre: AgentSpec}, errors: [...], pending: [...], skipped_untrusted: bool}. Orden de prioridad: integrados > proyecto > usuario."""
    builtin = builtin or {}
    profiles: dict = {}
    errors: list = []
    pending: list = []
    skipped = False
    capas = []
    if root is not None:
        d = Path(root) / ".andromeda" / "agents"
        if trusted:
            capas.append((d, "project"))
        elif d.is_dir():
            skipped = True                                   # contenido del repositorio sin confianza: no se ofrece
    if data_dir is not None:
        capas.append((Path(data_dir) / "agents", "user"))
    for d, src in capas:
        specs, errs = _scan(d, src, known_tools)
        errors += errs
        if src == "project":                                 # lo que pide más que leer espera el visto bueno de la persona
            specs, waiting, warns = project_agents.gate(Path(root), data_dir, specs)
            pending += waiting
            errors += warns
        for n, s in specs.items():
            if n in builtin or n in profiles:
                errors.append({"file": f"{n}.md", "source": src, "error": "el nombre ya lo usa otro perfil de mayor prioridad: se ignora"})
                continue
            profiles[n] = s
    return {"profiles": profiles, "errors": errors, "pending": pending, "skipped_untrusted": skipped}


def describe(spec, registry=None, parent_only: set[str] | None = None) -> dict:
    """Vista para la interfaz: lo declarado y lo EFECTIVO (con el registro del padre, si se da)."""
    d = {"name": spec.name, "description": spec.description, "source": spec.source, "role": spec.role, "tools": list(spec.tools),
         "disallowed": list(spec.disallowed), "max_turns": spec.max_iter, "isolation": "copy" if spec.writes else "none"}
    if registry is not None:
        d["effective_tools"] = sorted(sa.allowed_tools(spec, registry, parent_only))
        d["dropped_tools"] = sorted(set(spec.tools) - set(d["effective_tools"]))
    return d
