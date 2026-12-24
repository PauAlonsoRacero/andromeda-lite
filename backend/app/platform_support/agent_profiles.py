"""Perfiles, validación y caché del catálogo de subagentes."""
from __future__ import annotations

import copy
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from app.platform_support.paths import bundle_config


RAIZ = bundle_config().parent
AGENTS_DIR = RAIZ / "config" / "agents"
WRITE_TOOLS = frozenset({"write_file", "edit_file", "apply_patch", "append_file", "mkdir"})   # HAR-A07: solo dentro de la copia
MAX_ITER_SUPERVISED = 40
LEVELS = {"fast": "low", "balanced": "mid", "strong": "high"}


# MAS-01: roles. `lead` coordina y NO puede ejecutarse como hijo; el resto son hijos con autoridad reducida (solo lectura).
ROLES = ("lead", "worker", "reviewer", "verifier", "reader")
CHILD_ROLES = frozenset(ROLES) - {"lead"}
_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,47}$")


@dataclass
class AgentSpec:
    name: str
    description: str
    model_level: str = "fast"            # solo orientativo: en Lite TODOS los agentes comparten el LLM activo (AUD-007)
    tools: list[str] = field(default_factory=list)
    max_iter: int = 4
    max_output_tokens: int = 400
    prompt: str = ""
    role: str = "worker"
    writes: bool = False                 # HAR-A07: escribe en una COPIA aislada del proyecto (solo Andromeda Code); vuelve como propuesta
    source: str = "builtin"              # CC-05: builtin | project | user | plugin (de dónde viene el perfil; no concede nada)
    supervised: bool = False             # 23-dic: trabaja en la carpeta real con el motor de permisos y la aprobación de la tarea (solo integrados)
    scope: str = ""                      # "code" = solo lo reparte el orquestador de Andromeda Code
    disallowed: list[str] = field(default_factory=list)   # CC-05: herramientas vetadas (ya restadas de `tools`; se conservan para mostrarlas)


class SubagentError(Exception):
    pass


def validate_spec(spec: AgentSpec, known_tools=None) -> AgentSpec:
    """MAS-01: un perfil mal formado se rechaza (no se «arregla» en silencio). `known_tools` = nombres del registro del padre."""
    if not isinstance(spec.name, str) or not _NAME_RE.match(spec.name):
        raise SubagentError(f"nombre de agente no válido: «{str(spec.name)[:40]}»")
    if spec.role not in ROLES:
        raise SubagentError(f"{spec.name}: rol «{spec.role}» desconocido ({'|'.join(ROLES)})")
    if spec.model_level not in LEVELS:
        raise SubagentError(f"{spec.name}: model_level debe ser fast|balanced|strong")
    if not isinstance(spec.tools, list) or not all(isinstance(t, str) and t for t in spec.tools):
        raise SubagentError(f"{spec.name}: tools debe ser una lista de nombres")
    if spec.writes is not False and (spec.writes is not True or spec.role != "worker"):
        raise SubagentError(f"{spec.name}: «writes» solo vale true en un perfil con rol worker")
    if spec.supervised is not False and (spec.supervised is not True or spec.source != "builtin" or spec.writes):
        raise SubagentError(f"{spec.name}: «supervised» solo vale en los perfiles integrados")
    if "*" in spec.tools and not spec.supervised:
        raise SubagentError(f"{spec.name}: «*» solo vale en un perfil supervisado")
    if known_tools is not None and not spec.scope:                      # los de Code se recortan a lo que ofrezca la tarea
        condicionales = WRITE_TOOLS if spec.writes else frozenset()     # HAR-A07: apply_patch y compañía solo existen en Code
        desconocidas = sorted(set(spec.tools) - set(known_tools) - condicionales)
        if desconocidas:
            raise SubagentError(f"{spec.name}: herramientas desconocidas: {', '.join(desconocidas[:5])}")
    return spec


def known_tool_names(registry) -> set[str]:
    return {t.name for t in registry._tools.values()}


# PERF-ARCH: `available_profiles` (en cada turno del agente) y `permissions` volvían a leer y parsear todos los .md. Caché por la
# firma del directorio (nombre, mtime_ns, tamaño de cada .md): añadir, editar o borrar un perfil invalida. Solo sin `known_tools`
# (la validación contra un registro concreto no se guarda) y solo si no hubo error; se entrega una copia.
_LOAD_CACHE: dict[str, tuple[tuple, dict[str, AgentSpec]]] = {}


def load(directory: Path | None = None, known_tools=None) -> dict[str, AgentSpec]:
    base = directory or AGENTS_DIR
    files = sorted(base.glob("*.md"))
    if known_tools is None:
        try:
            firma = tuple((f.name, f.stat().st_mtime_ns, f.stat().st_size) for f in files)
        except OSError:
            firma = None
        hit = _LOAD_CACHE.get(str(base))
        if firma is not None and hit is not None and hit[0] == firma:
            return copy.deepcopy(hit[1])
        out = _load_files(files, None)
        if firma is not None:
            _LOAD_CACHE[str(base)] = (firma, copy.deepcopy(out))
        return out
    return _load_files(files, known_tools)


def _load_files(files: list[Path], known_tools) -> dict[str, AgentSpec]:
    out = {}
    for md in files:
        raw = md.read_text(encoding="utf-8")
        m = re.match(r"\A---\s*\n(.*?)\n---\s*\n?(.*)\Z", raw, re.S)
        if not m:
            continue
        try:
            fm = yaml.safe_load(m.group(1)) or {}
        except yaml.YAMLError as e:                                    # AUD-010: YAML roto = error controlado, no traza
            raise SubagentError(f"{md.name}: frontmatter YAML inválido") from e
        if not isinstance(fm, dict):                                   # AUD-010: lista/cadena no es una definición
            raise SubagentError(f"{md.name}: el frontmatter debe ser un mapa YAML")
        if fm.get("name") != md.stem or fm.get("model_level") not in LEVELS:
            raise SubagentError(f"{md.name}: name debe ser «{md.stem}» y model_level fast|balanced|strong")
        tools = fm.get("tools") or []
        if not isinstance(tools, list) or not all(isinstance(t, str) for t in tools):
            raise SubagentError(f"{md.name}: tools debe ser una lista de nombres")
        try:
            max_iter, max_out = int(fm.get("max_iter") or 4), int(fm.get("max_output_tokens") or 400)
        except (TypeError, ValueError) as e:
            raise SubagentError(f"{md.name}: max_iter/max_output_tokens deben ser enteros") from e
        out[md.stem] = validate_spec(AgentSpec(md.stem, str(fm.get("description") or ""), fm["model_level"], list(dict.fromkeys(tools)),
                                               max(1, min(max_iter, MAX_ITER_SUPERVISED if fm.get("supervised") is True else 12)), max(50, min(max_out, 2000)), m.group(2).strip(),
                                               str(fm.get("role") or "worker"), fm.get("writes", False),
                                               supervised=fm.get("supervised", False), scope=str(fm.get("scope") or "")), known_tools)
    return out
