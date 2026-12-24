"""skills/compat.py — ECO-07: qué hace Andromeda con cada componente de un plugin (formato Claude) y qué NO puede hacer.

Soportado: skills y comandos (ya se cargan). Mapeado, pendiente de aprobación: agentes → perfiles de subagente (solo con las
herramientas de LECTURA equivalentes; Bash, Write, Edit, red… se descartan y se listan), estilos de salida → estilos de respuesta
(`plug-<plugin>-<nombre>`). Apagado: hooks (nunca se ejecutan), servidores MCP (siguen el flujo de importados, aprobados por huella)
y scripts. No portable: LSP, monitores, ajustes y demás: se declaran en el informe.
Preparar escribe archivos PENDIENTES en `<datos>/plugin_compat/<plugin>/`; no activan nada. Solo `approve` (agentes y estilos)
los hace efectivos. Los hooks NO se pueden aprobar en esta versión."""
from __future__ import annotations

import json
import re
from pathlib import Path

import yaml

from app.platform_support.fastyaml import safe_load as _fast_safe_load

from app.platform_support.fsutil import atomic_write_text
from app.skills import spec as sspec

TOOL_MAP = {"Read": "read_file", "Grep": "search_files", "Glob": "find_files", "LS": "list_dir"}
MODEL_LEVEL = {"haiku": "fast", "sonnet": "balanced", "opus": "strong"}
_NAME = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
_FRONT = re.compile(r"\A﻿?---[ \t]*\r?\n(.*?)\r?\n---[ \t]*\r?\n?(.*)\Z", re.S)
NO_PORTABLES = (".lsp.json", "monitors", "settings.json", "bin", "themes", ".claude-plugin/marketplace.json")
MAX_STYLE = 600
MAX_STYLES_PER_PLUGIN = 20            # estilos que se listan por plugin (el resto se ignora)
MAX_STYLES_APPROVED = 20              # estilos aprobados en total: cada uno es texto que acaba en el prompt de sistema
MAX_STYLE_LABEL = 60
SALIDA = ('\nSalida: SOLO JSON {"summary": "hechos en <= 12 líneas", "citations": ["ruta:línea o ruta"]}.\n'
          "No hagas: escribir, mover, borrar, ejecutar comandos ni salir a la red.\n")


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(text).lower()).strip("-")[:48] or "x"


def _split(raw: str) -> tuple[dict, str]:
    m = _FRONT.match(raw)
    if not m:
        return {}, raw
    try:
        fm = _fast_safe_load(m.group(1))
    except yaml.YAMLError:
        fm = {}
    return (fm if isinstance(fm, dict) else {}), m.group(2)


def agent_to_spec(stem: str, raw: str) -> tuple[dict, list[str]]:
    """Agente de Claude → perfil de subagente de Andromeda (solo lectura). Devuelve (perfil, herramientas descartadas)."""
    fm, body = _split(raw)
    tools = fm.get("tools") or []
    claude = [t.strip() for t in (tools.split(",") if isinstance(tools, str) else [str(x) for x in tools]) if t.strip()]
    mapped = [TOOL_MAP[t] for t in claude if t in TOOL_MAP]
    dropped = [t for t in claude if t not in TOOL_MAP]
    name = _slug(fm.get("name") or stem)
    prompt = " ".join(str(body).split())[:2000] if "\n" not in str(body).strip() else str(body).strip()[:3000]
    return ({"name": name, "description": " ".join(str(fm.get("description") or name).split())[:300],
             "model_level": MODEL_LEVEL.get(str(fm.get("model") or "").lower(), "fast"), "tools": mapped, "max_iter": 4,
             "max_output_tokens": 500, "prompt": prompt + SALIDA}, dropped)


def _spec_md(s: dict) -> str:
    head = yaml.safe_dump({k: s[k] for k in ("name", "description", "model_level", "tools", "max_iter", "max_output_tokens")},
                          allow_unicode=True, sort_keys=False, default_flow_style=None)
    return f"---\n{head}---\n{s['prompt']}"


def _read(p: Path) -> str:
    try:
        return p.read_text(encoding="utf-8", errors="replace")[:200_000] if p.is_file() and not p.is_symlink() else ""
    except OSError:
        return ""


def _hooks(d: Path) -> dict:
    for f in (d / "hooks" / "hooks.json", d / "_desactivados" / "hooks.json"):
        try:
            h = json.loads(_read(f) or "{}")
        except ValueError:
            continue
        h = h.get("hooks", h) if isinstance(h, dict) else {}
        if isinstance(h, dict) and h:
            return h
    return {}


def _style_of(d: Path, pid: str, md: Path) -> tuple[str, str, str]:
    fm, body = _split(_read(md))
    sid = f"plug-{_slug(pid)}-{_slug(fm.get('name') or md.stem)}"[:80]
    return sid, str(fm.get("name") or md.stem), " ".join(body.split())[:MAX_STYLE]


def _state(data: Path) -> dict:
    try:
        d = json.loads((Path(data) / "plugin_compat_state.json").read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def report(plugin_dir: Path, plugin_id: str | None = None, data_dir: Path | None = None) -> dict:
    d = Path(plugin_dir)
    try:
        pid = plugin_id or json.loads(_read(d / ".claude-plugin" / "plugin.json") or "{}").get("name") or d.name
    except ValueError:
        pid = plugin_id or d.name
    ap = (_state(data_dir).get(pid) if data_dir else None) or {}
    comps: list[dict] = []

    def add(kind, name, support, target="", reason="", **kw):
        comps.append({"kind": kind, "name": name, "support": support, "target": target, "reason": reason, **kw})

    sk = d / "skills"
    for f in sorted(p for p in sk.iterdir() if p.is_dir()) if sk.is_dir() else []:
        if (f / "SKILL.md").is_file():
            add("skill", f.name, "supported", "skill")
            for x in sorted(f.rglob("*")):
                rel = x.relative_to(f).as_posix()
                if x.is_file() and not x.is_symlink() and sspec.is_script(rel):
                    add("script", f"{f.name}/{rel}", "disabled", "", "los scripts de plugins no se ejecutan sin aprobación expresa de la skill")
    cm = d / "commands"
    for f in sorted(cm.glob("*.md")) if cm.is_dir() else []:
        add("command", f.stem, "supported", "comando /nombre (se carga como skill)")
    ag = d / "agents"
    for f in sorted(ag.glob("*.md")) if ag.is_dir() else []:
        s, dropped = agent_to_spec(f.stem, _read(f))
        add("agent", s["name"], "mapped", "perfil de subagente", "solo lectura: " + (", ".join(s["tools"]) or "sin herramientas"),
            tools=s["tools"], dropped=dropped, approved=s["name"] in (ap.get("agent") or []))
    for ev in sorted(_hooks(d)):
        add("hook", ev, "disabled", "gancho apagado", "los hooks de plugins no se ejecutan en Andromeda: se guardan sin activar")
    st = d / "output-styles"
    for f in sorted(st.glob("*.md")) if st.is_dir() else []:
        sid, label, _txt = _style_of(d, pid, f)
        add("style", label.lower() if label.lower() == f.stem.lower() else f.stem, "mapped", "estilo de salida", sid, style_id=sid,
            approved=sid in (ap.get("style") or []))
    try:
        mcp = json.loads(_read(d / ".mcp.json") or "{}")
    except ValueError:
        mcp = {}
    for n in sorted(mcp.get("mcpServers", mcp) if isinstance(mcp, dict) else {}):
        add("mcp", n, "disabled", "servidor MCP importado", "entra apagado y se aprueba por huella del comando")
    for n in NO_PORTABLES:
        if (d / n).exists():
            add("other", n, "not_portable", "", "Andromeda no tiene equivalente: no se usa")
    counts = {k: sum(1 for c in comps if c["support"] == k) for k in ("supported", "mapped", "disabled", "not_portable")}
    return {"plugin_id": pid, "components": comps, "counts": counts, "activates_nothing": True,
            "note": "Mapeado = existe equivalente, pero solo funciona tras aprobarlo. Apagado y no portable no se pueden activar desde aquí."}


def _base(data: Path, pid: str) -> Path:
    return Path(data) / "plugin_compat" / _slug(pid)


def stage(plugin_dir: Path, plugin_id: str, data_dir: Path) -> dict:
    """Escribe los equivalentes PENDIENTES (agentes, estilos) y los hooks apagados. No activa nada."""
    d, base = Path(plugin_dir), _base(data_dir, plugin_id)
    out: dict[str, list[str]] = {"agents": [], "styles": [], "hooks": []}
    ag = d / "agents"
    for f in sorted(ag.glob("*.md")) if ag.is_dir() else []:
        s, _drop = agent_to_spec(f.stem, _read(f))
        if _NAME.match(s["name"]):
            (base / "agents").mkdir(parents=True, exist_ok=True)
            atomic_write_text(base / "agents" / f"{s['name']}.md", _spec_md(s))
            out["agents"].append(s["name"])
    st = d / "output-styles"
    for f in sorted(st.glob("*.md")) if st.is_dir() else []:
        sid, label, text = _style_of(d, plugin_id, f)
        if text:
            (base / "styles").mkdir(parents=True, exist_ok=True)
            atomic_write_text(base / "styles" / f"{sid}.json", json.dumps({"id": sid, "label": label, "directive": text}, ensure_ascii=False))
            out["styles"].append(sid)
    h = _hooks(d)
    if h:
        base.mkdir(parents=True, exist_ok=True)
        atomic_write_text(base / "hooks.disabled.json", json.dumps(h, ensure_ascii=False, indent=1))
        out["hooks"] = sorted(h)
    return {"staged": out, "activates_nothing": True}


def _set(plugin_id: str, kind: str, name: str, data: Path, on: bool) -> dict:
    if kind == "style" and on and sum(len(v.get("style") or []) for v in _state(data).values()) >= MAX_STYLES_APPROVED \
            and name not in ((_state(data).get(plugin_id) or {}).get("style") or []):
        return {"ok": False, "error": f"máximo {MAX_STYLES_APPROVED} estilos aprobados: quita alguno antes"}
    if kind == "hook":
        return {"ok": False, "error": "los hooks no se pueden activar en esta versión"}
    if kind not in ("agent", "style") or not _NAME.match(str(name)):
        return {"ok": False, "error": "componente no válido"}
    base = _base(data, plugin_id)
    f = base / ("agents" if kind == "agent" else "styles") / (f"{name}.md" if kind == "agent" else f"{name}.json")
    if on and not f.is_file():
        return {"ok": False, "error": "primero hay que preparar el componente"}
    st = _state(data)
    cur = set((st.get(plugin_id) or {}).get(kind) or [])
    (cur.add if on else cur.discard)(name)
    st.setdefault(plugin_id, {})[kind] = sorted(cur)
    atomic_write_text(Path(data) / "plugin_compat_state.json", json.dumps(st, ensure_ascii=False, indent=1))
    return {"ok": True}


def approve(plugin_id: str, kind: str, name: str, data_dir: Path) -> dict:
    return _set(plugin_id, kind, name, Path(data_dir), True)


def revoke(plugin_id: str, kind: str, name: str, data_dir: Path) -> dict:
    return _set(plugin_id, kind, name, Path(data_dir), False)


def approved_agents(data_dir: Path) -> dict:
    """{nombre: AgentSpec} de los perfiles APROBADOS. Los integrados de config/agents no se sustituyen."""
    from app.platform_support import agent_profiles as subagents
    out: dict = {}
    for pid, ap in _state(data_dir).items():
        names = set(ap.get("agent") or [])
        if not names:
            continue
        try:
            specs = subagents.load(_base(data_dir, pid) / "agents")
        except subagents.SubagentError:
            continue
        out.update({n: s for n, s in specs.items() if n in names})
    return out


def list_styles(plugins: list[tuple[str, str, Path]], data_dir: Path) -> list[dict]:
    """Estilos de salida de los plugins instalados, para el selector de la interfaz. `plugins` = [(id, nombre, carpeta)].
    Solo los APROBADOS son elegibles (`approved`); el resto se ofrece para aprobar. Tamaños acotados (nunca el texto completo)."""
    aprobados = {sid for ap in _state(data_dir).values() for sid in ap.get("style") or []}
    out: list[dict] = []
    for pid, pname, d in plugins:
        st = Path(d) / "output-styles"
        for f in (sorted(st.glob("*.md")) if st.is_dir() else [])[:MAX_STYLES_PER_PLUGIN]:
            sid, label, text = _style_of(Path(d), pid, f)
            if text:
                out.append({"id": sid, "label": " ".join(label.split())[:MAX_STYLE_LABEL] or f.stem, "plugin": pid, "plugin_name": pname,
                            "name": sid, "approved": sid in aprobados, "chars": len(text), "preview": text[:160]})
    return out


def approved_styles(data_dir: Path) -> dict:
    out: dict = {}
    for pid, ap in _state(data_dir).items():
        for sid in ap.get("style") or []:
            try:
                j = json.loads((_base(data_dir, pid) / "styles" / f"{sid}.json").read_text(encoding="utf-8"))
                out[sid] = f"Response style (from plugin {pid}): {str(j['directive'])[:MAX_STYLE]}"
            except (OSError, ValueError, KeyError):
                continue
    return out
