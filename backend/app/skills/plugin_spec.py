"""skills/plugin_spec.py — ECO-03: esquema y validador de plugins (`plugin.yaml` de Andromeda y `.claude-plugin/plugin.json`).

NO ejecuta nada: lee y valida. Reglas de `plugin.yaml` (documentadas en docs/guia-plugins-y-skills.md):
  id               obligatorio, minúsculas/números/guiones, igual al nombre de la carpeta
  name, description  recomendados (aviso si faltan; description ≤ 1024)
  category, version  opcionales; version con forma X.Y.Z (aviso si no)
  modes            subconjunto de [chat, code]
  connectors, cli  listas de ids (texto)
  default_enabled  booleano
  runtimes         NUEVO, opcional: python | node | shell | none — qué hace falta para los scripts de sus skills
  license, origin  NUEVOS, opcionales: licencia (SPDX) y origen (URL https o «local»)
  requires         NUEVO, opcional: {tools: [...], connectors: [...]} que deben existir para que el plugin sirva
1.2 — `strict: true` (los plugins propios de Andromeda lo llevan). Exige, y si no el plugin NO se carga (`strict_problems`):
  permissions      {read, write, network, commands} de mínimo privilegio (sin comodines totales ni shells) y EXACTOS (`verify_permissions`):
                   network = hosts de sus conectores remotos; commands = programas de sus perfiles `cli`; read/write = lo que declaran los
                   scripts de sus skills. Ni de menos ni de más.
  requires.tools   herramientas reales de Andromeda
  smoke_test       pruebas de que funciona de verdad: {document: docx|xlsx|pptx} o {activates: <skill>, prompt: «…»} (app/plugin_smoke.py)
  ninguna clave desconocida, y al menos una skill, un conector o un perfil CLI (un plugin vacío no se admite)
  retired          true = retirado del catálogo: no se ofrece, pero sigue funcionando para quien ya lo tenía activo
Sin `strict`, las claves desconocidas se avisan, no se rechazan (compatibilidad con plugins existentes y futuros).
Cada skill se valida con `spec.parse_skill_file` (errores) y `lint.lint_folder` (avisos).
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import yaml

from app.platform_support.fastyaml import safe_load as _fast_safe_load

from app.skills import lint, spec

KNOWN = {"id", "name", "description", "category", "version", "modes", "connectors", "cli", "default_enabled",
         "runtimes", "license", "origin", "requires", "strict", "permissions", "smoke_test", "retired"}
DOCUMENTS = ("docx", "xlsx", "pptx")
RUNTIMES = ("python", "node", "shell", "none")
MODES = ("chat", "code")
_SEMVER = re.compile(r"^\d+\.\d+\.\d+([-+][\w.]+)?$")
_ID = spec.NAME_RE


def _skill_report(folder: Path) -> dict:
    r = spec.parse_skill_file(folder / "SKILL.md")
    avisos = list(r.warnings)
    if r.ok:
        avisos += [str(f) for f in lint.lint_folder(folder) if f.level == "aviso"]
    return {"ok": r.ok, "errors": [str(e) for e in r.errors], "warnings": avisos}


def _smoke_problems(v, skills: list[str]) -> list[str]:
    if not isinstance(v, list) or not v:
        return ["[smoke_test] es obligatorio: una lista con al menos una prueba"]
    out = []
    for i, x in enumerate(v, 1):
        if isinstance(x, dict) and set(x) == {"document"} and x["document"] in DOCUMENTS:
            continue
        if isinstance(x, dict) and set(x) == {"activates", "prompt"} and isinstance(x["prompt"], str) and x["prompt"].strip():
            if x["activates"] not in skills:
                out.append(f"[smoke_test] prueba {i}: la skill «{x['activates']}» no está en el plugin")
            continue
        out.append(f"[smoke_test] prueba {i} no válida: usa {{document: docx}} o {{activates: <skill>, prompt: «…»}}")
    return out


def strict_problems(d: Path, data: dict) -> list[str]:
    """Lo que impide cargar un plugin `strict` (estructura; sin leer sus skills: se llama al construir el catálogo)."""
    out = [f"clave desconocida «{k}»" for k in sorted(map(str, set(data) - KNOWN))]
    sk = Path(d) / "skills"
    skills = sorted(p.name for p in sk.iterdir() if (p / "SKILL.md").is_file()) if sk.is_dir() else []
    if not (skills or data.get("connectors") or data.get("cli")):
        out.append("está vacío: ni skills, ni conectores, ni perfiles CLI")
    permisos, errores = spec.parse_permissions(data.get("permissions"))
    out += [f"[permissions] {e}" for e in errores]
    if permisos is None and not errores:
        out.append("[permissions] es obligatorio (read, write, network, commands)")
    rq = data.get("requires")
    tools = rq.get("tools") if isinstance(rq, dict) else None
    if not isinstance(tools, list) or not tools or any(not isinstance(x, str) for x in tools):
        out.append("[requires.tools] es obligatorio: las herramientas que usan sus skills")
    if data.get("retired") is not None and not isinstance(data["retired"], bool):
        out.append("[retired] debe ser true o false")
    return out + _smoke_problems(data.get("smoke_test"), skills)


def _connector_hosts(cfg: dict) -> set[str]:
    from urllib.parse import urlsplit
    partes = [cfg.get("url"), *(cfg.get("command") if isinstance(cfg.get("command"), list) else [])]
    return {h for x in partes if isinstance(x, str) and x.startswith(("https://", "http://")) and (h := urlsplit(x).hostname)}


def verify_permissions(d: Path, data: dict, config_dir: Path | None = None) -> list[str]:
    """Compara lo declarado con lo que el plugin necesita DE VERDAD. Falta o sobra = problema."""
    d = Path(d)
    config = Path(config_dir) if config_dir else d.parent.parent
    permisos, _ = spec.parse_permissions(data.get("permissions"))
    if permisos is None:
        return []                                                       # ya lo dice strict_problems
    out: list[str] = []
    real: dict[str, set[str]] = {k: set() for k in spec.PERMISSION_KEYS}
    try:
        servers = (_fast_safe_load((config / "mcp_servers.yaml").read_text(encoding="utf-8")) or {}).get("servers") or {}
    except (OSError, yaml.YAMLError):
        servers = {}
    for c in data.get("connectors") or []:
        if not isinstance(servers.get(c), dict):
            out.append(f"[connectors] «{c}» no está en el catálogo de conectores")
        else:
            real["network"] |= _connector_hosts(servers[c])
    for c in data.get("cli") or []:
        try:
            real["commands"].add(str((_fast_safe_load((config / "cli_profiles" / f"{c}.yaml").read_text(encoding="utf-8")) or {})["binary"]))
        except (OSError, KeyError, yaml.YAMLError):
            out.append(f"[cli] «{c}» no tiene perfil en config/cli_profiles")
    if (d / "skills").is_dir():
        for md in sorted((d / "skills").glob("*/SKILL.md")):
            s = spec.parse_skill_file(md).skill or {}
            for k, v in (s.get("permissions") or {}).items():
                real[k] |= set(v)
    for k, necesario in real.items():
        if (falta := sorted(necesario - set(permisos[k]))):
            out.append(f"[permissions.{k}] falta declarar: {', '.join(falta)}")
        if (sobra := sorted(set(permisos[k]) - necesario)):
            out.append(f"[permissions.{k}] pide de más: {', '.join(sobra)}")
    from app.skills.drafts import known_tool_names
    rq = data.get("requires")
    conocidas = known_tool_names()
    out += [f"[requires.tools] «{t}» no es una herramienta de Andromeda" for t in (rq.get("tools") or [] if isinstance(rq, dict) else [])
            if t not in conocidas]
    return out


def _validate_andromeda(d: Path, data, err: list[str], warn: list[str], skills: dict) -> None:
    f = "plugin.yaml"
    if not isinstance(data, dict):
        err.append(f"{f}: debe ser un mapa «clave: valor» (id, name, description…); ahora es {type(data).__name__}.")
        return
    pid = data.get("id")
    if not isinstance(pid, str) or not pid.strip():
        err.append(f"{f}: [id] es obligatorio (texto en minúsculas con guiones, igual al nombre de la carpeta «{d.name}»).")
    elif not _ID.match(pid):
        err.append(f"{f}: [id] «{pid}» no es válido: usa minúsculas, números y guiones, sin espacios ni «--».")
    elif pid != d.name:
        err.append(f"{f}: [id] «{pid}» debe coincidir con el nombre de la carpeta «{d.name}» (renombra una de las dos).")
    for k in ("name", "description"):
        if not isinstance(data.get(k), str) or not str(data.get(k)).strip():
            warn.append(f"{f}: [{k}] falta; sin él la ficha del plugin sale vacía.")
    if isinstance(data.get("description"), str) and len(data["description"]) > spec.MAX_DESC:
        err.append(f"{f}: [description] tiene {len(data['description'])} caracteres; el máximo es {spec.MAX_DESC}.")
    v = data.get("version")
    if v is not None and not _SEMVER.match(str(v)):
        warn.append(f"{f}: [version] «{v}» no tiene la forma X.Y.Z (p. ej. 1.0.0).")
    m = data.get("modes")
    if m is not None and (not isinstance(m, list) or any(x not in MODES for x in m)):
        err.append(f"{f}: [modes] debe ser una lista con valores de {list(MODES)}; has puesto {m!r}.")
    for k in ("connectors", "cli"):
        x = data.get(k)
        if x is not None and (not isinstance(x, list) or any(not isinstance(i, str) or not i.strip() for i in x)):
            err.append(f"{f}: [{k}] debe ser una lista de ids de texto (p. ej. [git]); has puesto {x!r}.")
    de = data.get("default_enabled")
    if de is not None and not isinstance(de, bool):
        err.append(f"{f}: [default_enabled] debe ser true o false; has puesto {de!r}.")
    rt = data.get("runtimes")
    if rt is not None and (not isinstance(rt, list) or any(x not in RUNTIMES for x in rt)):
        err.append(f"{f}: [runtimes] debe ser una lista con valores de {list(RUNTIMES)}; has puesto {rt!r}.")
    for k in ("license", "origin"):
        if data.get(k) is not None and not isinstance(data[k], str):
            err.append(f"{f}: [{k}] debe ser texto.")
    o = data.get("origin")
    if isinstance(o, str) and o not in ("local",) and not o.startswith("https://"):
        warn.append(f"{f}: [origin] debería ser una URL https o «local».")
    rq = data.get("requires")
    if rq is not None and not (isinstance(rq, dict) and all(isinstance(v2, list) for v2 in rq.values())):
        err.append(f"{f}: [requires] debe ser un mapa de listas, p. ej. {{tools: [read_file], connectors: [github]}}.")
    st = data.get("strict")
    if st is not None and not isinstance(st, bool):
        err.append(f"{f}: [strict] debe ser true o false; has puesto {st!r}.")
    if st is True:
        err += [f"{f}: {x}" for x in strict_problems(d, data) + verify_permissions(d, data)]
    extra = sorted(set(data) - KNOWN)
    if extra and st is not True:
        warn.append(f"{f}: claves desconocidas ignoradas: {', '.join(map(str, extra))}.")
    sk = d / "skills"
    scripts = False
    if sk.is_dir():
        for sub in sorted(p for p in sk.iterdir() if p.is_dir() and not p.name.startswith(".")):
            if not (sub / "SKILL.md").is_file():
                err.append(f"skills/{sub.name}: falta SKILL.md (cada skill es una carpeta con un SKILL.md dentro).")
                skills[sub.name] = {"ok": False, "errors": ["falta SKILL.md"], "warnings": []}
                continue
            rep = _skill_report(sub)
            skills[sub.name] = rep
            err += [f"skills/{sub.name}: {e}" for e in rep["errors"]]
            scripts = scripts or any(spec.is_script(x) for x in spec.list_files(sub))
    if scripts and not data.get("runtimes"):
        warn.append(f"{f}: [runtimes] sin declarar pero hay scripts en las skills; indica cuáles hacen falta (python, node, shell).")


def _validate_claude(d: Path, err: list[str], warn: list[str], skills: dict) -> None:
    f = ".claude-plugin/plugin.json"
    try:
        data = json.loads((d / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        err.append(f"{f}: no es un JSON válido ({str(exc).splitlines()[0]}).")
        return
    if not isinstance(data, dict):
        err.append(f"{f}: debe ser un objeto JSON con «name», «version» y «description».")
        return
    if not isinstance(data.get("name"), str) or not data["name"].strip():
        err.append(f"{f}: [name] es obligatorio (el id del plugin).")
    for k in ("version", "description"):
        if not data.get(k):
            warn.append(f"{f}: [{k}] falta.")
    kw = data.get("keywords")
    if kw is not None and not isinstance(kw, list):
        warn.append(f"{f}: [keywords] debería ser una lista.")
    sk = d / "skills"
    if sk.is_dir():
        for sub in sorted(p for p in sk.iterdir() if p.is_dir() and (p / "SKILL.md").is_file()):
            rep = _skill_report(sub)
            skills[sub.name] = rep
            warn += [f"skills/{sub.name}: {e}" for e in rep["errors"]]            # de terceros: se cargan con normalización; solo aviso


def validate_plugin(folder: Path | str) -> dict:
    """Devuelve {ok, format, errors, warnings, skills:{id:{ok,errors,warnings}}}. `format` = andromeda | claude | None."""
    d = Path(folder)
    err: list[str] = []
    warn: list[str] = []
    skills: dict[str, dict] = {}
    if not d.is_dir():
        return {"ok": False, "format": None, "errors": [f"{d}: no es una carpeta."], "warnings": [], "skills": {}}
    if (d / "plugin.yaml").is_file():
        fmt = "andromeda"
        try:
            data = _fast_safe_load((d / "plugin.yaml").read_text(encoding="utf-8"))
        except yaml.YAMLError as exc:
            err.append(f"plugin.yaml: YAML inválido ({str(exc).splitlines()[0]}).")
        else:
            _validate_andromeda(d, data, err, warn, skills)
    elif (d / ".claude-plugin" / "plugin.json").is_file():
        fmt = "claude"
        _validate_claude(d, err, warn, skills)
    else:
        return {"ok": False, "format": None, "skills": {},
                "errors": ["plugin.yaml: no existe ni plugin.yaml (formato Andromeda) ni .claude-plugin/plugin.json (formato Claude) en la carpeta."],
                "warnings": []}
    return {"ok": not err, "format": fmt, "errors": err, "warnings": warn, "skills": skills}
