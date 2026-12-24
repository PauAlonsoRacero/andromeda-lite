"""core/import_preview.py — AD4 IN-05: importadores en DOS FASES (vista previa y aplicación). Solo LECTURA: no escribe, no activa nada.

La vista previa clasifica lo que trae una carpeta/ZIP de otra herramienta (reutiliza `importers.scan._collect`) en:
  · will_import      — se importa (skills/agentes/comandos/estilos/sesiones revisadas por el escáner);
  · stored_off       — se guarda APAGADO y nunca se ejecuta (scripts);
  · discarded        — NO se importa, con el motivo (cuarentena, formato, instrucciones de proyecto, claves de configuración ajenas…);
  · pending_approval — reglas de permisos, hooks y comandos de servidores MCP del origen. NUNCA se activan al importar: cada uno
                       queda PENDIENTE y exige su propia aprobación con el TEXTO LITERAL que se muestra (`literal`); la aprobación
                       la da la persona por la interfaz (no un modelo ni un texto del archivo importado). `approval_key` liga la
                       aprobación al texto exacto: si el literal cambia, la clave cambia y la aprobación anterior no vale.
Además: mapa explícito de equivalencias y pérdidas (`EQUIVALENCES`) y los componentes en el formato del contrato con `install_tx`
(`components`), sin aplicarlos. `to_plan` los pasa a `install_tx.plan` si ese módulo existe (inyectable en pruebas).
Todo lo recibido es no confiable (G-07): los comandos de terceros se muestran literales y nunca se ejecutan aquí."""
from __future__ import annotations

import hashlib
import json
import math
import tomllib
from pathlib import Path
from typing import Any, Callable

from app.importers import scan

LITERAL_MAX = 600
APPROVAL_BY = "ui_person"

# (concepto de origen, equivalente en Andromeda, qué se pierde)
EQUIVALENCES: tuple[dict, ...] = (
    {"source": "skills/<n>/SKILL.md", "andromeda": "skill de un plugin importado (apagado hasta que la persona lo active)",
     "loss": "scripts/ no se copian como ejecutables (se guardan apagados); lo que el escáner marque grave va a cuarentena y no se copia"},
    {"source": "agents/*.md", "andromeda": "agente del plugin importado",
     "loss": "`tools`/`model` del encabezado no conceden permisos ni eligen modelo: manda la política local"},
    {"source": "commands/*.md", "andromeda": "comando /nombre (solo se activa al invocarlo)", "loss": "ninguna conocida"},
    {"source": "output-styles/*.md", "andromeda": "estilo de salida", "loss": "ninguna conocida"},
    {"source": "settings.json → permissions (allow/ask/deny/defaultMode)", "andromeda": "ninguna: regla PENDIENTE de aprobación literal",
     "loss": "no se aplica ninguna regla; una importación no concede permisos"},
    {"source": "settings.json / hooks.json → hooks", "andromeda": "hook guardado apagado en _desactivados/hooks.json",
     "loss": "no se ejecuta nunca desde una importación; activarlo exige aprobación literal"},
    {"source": ".mcp.json / .cursor/mcp.json / .codex/config.toml → servidores stdio", "andromeda": "servidor MCP importado: desactivado y sin aprobar",
     "loss": "los valores de variables de entorno no se copian (solo los nombres); npx/uvx sin versión exacta no se pueden activar"},
    {"source": "servidores MCP remotos (url)", "andromeda": "ninguna", "loss": "no se importan"},
    {"source": "CLAUDE.md / AGENTS.md / GEMINI.md / .cursorrules / .cursor/rules", "andromeda": "ninguna (se muestran como descartadas)",
     "loss": "no se heredan solas: la persona copia a mano lo que quiera"},
    {"source": "Codex approval_policy / sandbox_mode", "andromeda": "ninguna: pendiente de aprobación literal", "loss": "no se heredan"},
    {"source": "projects/*/*.jsonl (sesiones)", "andromeda": "sesión importada de solo lectura", "loss": "sin permisos ni herramientas heredadas"},
    {"source": "settings.json → env, apiKeyHelper, statusLine, otras claves", "andromeda": "ninguna", "loss": "se descartan (ver `discarded`)"},
)

# claves de settings.json ajenas a permisos/hooks: motivo del descarte
_CLAVES_COMANDO = ("apiKeyHelper", "statusLine", "awsAuthRefresh", "awsCredentialExport", "otelHeadersHelper", "fileSuggestion")
_CLAVES_MOTIVO = {
    "env": "variables de entorno de la herramienta de origen: pueden contener secretos; no se copian (solo se listan los nombres)",
    "mcpServers": "servidores MCP dentro de settings.json: no se leen de ahí; si los quieres, ponlos en .mcp.json y vuelve a previsualizar",
    "enabledMcpjsonServers": "aprobaciones de MCP del origen: no se heredan",
    "enableAllProjectMcpServers": "aprobación global de MCP del origen: no se hereda",
    "enabledPlugins": "plugins del origen: se instalan por su propio flujo (marketplaces)",
    "extraKnownMarketplaces": "marketplaces del origen: se añaden por su propio flujo",
    "model": "modelo elegido en la herramienta de origen: no se hereda",
    "theme": "preferencia visual de la herramienta de origen",
}


def _est(text: str) -> int:
    return math.ceil(len(text or "") / 4)


def _key(kind: str, literal: str) -> str:
    return hashlib.sha256(f"{kind}\0{literal}".encode("utf-8")).hexdigest()[:16]


def _lit(s: Any) -> str:
    return str(s)[:LITERAL_MAX]


def _pend(kind: str, source: str, where: str, literal: str, **extra) -> dict:
    return {"id": f"pending:{kind}:{_key(kind, literal)}", "kind": kind, "source": source, "where": where, "literal": literal,
            "approval_key": _key(kind, literal), "state": "pending", "active": False,
            "requires": f"aprobación explícita de la persona en la interfaz con este texto literal ({APPROVAL_BY})", **extra}


def _load_json(p: Path) -> dict | None:
    data = scan._read(p)
    if data is None:
        return None
    try:
        d = json.loads(data.decode("utf-8", "replace"))
    except ValueError:
        return None
    return d if isinstance(d, dict) else None


# ── permisos: cada regla LITERAL (scan._permisos las trunca a 80 y solo informa) ─────────────────────────────────────────────
def _permission_rules(base: Path) -> tuple[list[dict], list[dict]]:
    pend: list[dict] = []
    desc: list[dict] = []
    vistos: set[Path] = set()
    cand = [(base / "settings.json", "claude"), (base / "settings.local.json", "claude"), (base / "cli.json", "cursor"),
            (base / ".cursor" / "cli.json", "cursor")]
    for f, src in cand:
        r = f.resolve()
        if r in vistos:
            continue
        vistos.add(r)
        d = _load_json(f)
        perm = d.get("permissions") if d else None
        if not isinstance(perm, dict):
            continue
        for lista in ("allow", "ask", "deny"):
            for rule in (perm.get(lista) if isinstance(perm.get(lista), list) else [])[:100]:
                if isinstance(rule, str) and rule.strip():
                    pend.append(_pend("permission", src, f"{f.name}:permissions.{lista}", _lit(f"{lista}: {rule}"), list=lista, rule=_lit(rule)))
        if perm.get("defaultMode"):
            m = _lit(perm["defaultMode"])
            pend.append(_pend("permission", src, f"{f.name}:permissions.defaultMode", f"defaultMode: {m}", list="mode", rule=m,
                              severity="alta" if m in ("bypassPermissions", "acceptEdits", "dontAsk") else "media"))
    cx = base / ".codex" / "config.toml"
    data = scan._read(cx)
    if data is not None:
        try:
            cfg = tomllib.loads(data.decode("utf-8", "replace"))
        except tomllib.TOMLDecodeError:
            cfg = {}
        for k in ("approval_policy", "sandbox_mode"):
            if cfg.get(k):
                v = _lit(cfg[k])
                grave = (k == "approval_policy" and v == "never") or (k == "sandbox_mode" and v == "danger-full-access")
                pend.append(_pend("permission", "codex", f"config.toml:{k}", f"{k}: {v}", list="mode", rule=v, severity="alta" if grave else "media"))
    return pend, desc


def _extra_settings_keys(base: Path) -> list[dict]:
    """Claves de settings.json que no son permisos ni hooks: se descartan y se dice por qué (los comandos ajenos, literales)."""
    out: list[dict] = []
    d = _load_json(base / "settings.json")
    if not d:
        return out
    for k in sorted(d):
        if k in ("permissions", "hooks"):
            continue
        v = d[k]
        if k in _CLAVES_COMANDO:
            lit = _lit(v.get("command") if isinstance(v, dict) and v.get("command") else v)
            out.append({"id": f"setting:{k}", "kind": "setting", "name": k, "status": "omitted", "severity": "alta",
                        "reason": "ejecuta un comando de la herramienta de origen: nunca se importa", "literal": lit})
        elif k == "env":
            nombres = sorted(str(n) for n in v)[:30] if isinstance(v, dict) else []
            out.append({"id": "setting:env", "kind": "setting", "name": "env", "status": "omitted", "severity": "media",
                        "reason": _CLAVES_MOTIVO["env"], "names": nombres})
        else:
            out.append({"id": f"setting:{k}", "kind": "setting", "name": k, "status": "omitted", "severity": "baja",
                        "reason": _CLAVES_MOTIVO.get(k, "clave de la herramienta de origen sin equivalente en Andromeda")})
    return out


def _hook_pending(it: dict) -> list[dict]:
    out = []
    ev, body = it["name"], it.get("_data")
    grupos = body if isinstance(body, list) else [body]
    for g in grupos:
        if not isinstance(g, dict):
            continue
        matcher = _lit(g.get("matcher") or "*")
        cmds = g.get("hooks") if isinstance(g.get("hooks"), list) else [g]
        for h in cmds:
            if not isinstance(h, dict):
                continue
            c = h.get("command") or h.get("url") or h.get("prompt")
            if c:
                out.append(_pend("hook", it["tool"], f"hooks.{ev}", _lit(f"{ev} [{matcher}] ({h.get('type') or 'command'}): {c}"),
                                 event=ev, matcher=matcher, command=_lit(c)))
    return out or [_pend("hook", it["tool"], f"hooks.{ev}", _lit(f"{ev}: {json.dumps(body, ensure_ascii=False, sort_keys=True)}"), event=ev)]


def _mcp_pending(it: dict) -> dict:
    from app.mcp import imported
    raw = it["_raw"]
    cmd = raw.get("command")
    cmd = [cmd, *[str(a) for a in (raw.get("args") or [])]] if isinstance(cmd, str) else [str(c) for c in (cmd or [])]
    lit = " ".join(cmd)[:LITERAL_MAX]
    pin, why = imported.pin_status(cmd)
    env = sorted(str(k) for k in (raw.get("env") or {}))[:30] if isinstance(raw.get("env"), dict) else []
    p = _pend("mcp_command", it["_src"], f"mcp:{it['name']}", lit, server=it["name"], command=cmd[:1], args=cmd[1:], pin=pin, pin_note=why,
              env_names=env, fingerprint_imported=imported.fingerprint(cmd))
    p["id"] = f"pending:mcp_command:{it['name']}:{p['approval_key']}"
    return p


# ── componentes en formato install_tx (sin aplicar) ───────────────────────────────────────────────────────────────────────
def _comp(kind: str, cid: str, source: str, files: list[str], sha: str, **kw) -> dict:
    c = {"kind": kind, "id": cid, "source": source, "version": "imported", "sha256": sha, "files": files, "commands": [], "mcp": [],
         "hooks": [], "permissions": [], "allowed_tools": [], "network": [], "tokens": {"always": 0, "on_demand": 0}, "trust": "untrusted-imported"}
    c.update(kw)
    return c


_KIND_TX = {"skill": "skill", "agent": "plugin", "command": "plugin", "style": "plugin"}      # KINDS de install_tx


def _files(it: dict, p: Path) -> list[dict]:
    """Archivos en el formato de install_tx ({path, src_path}); los scripts no van (se guardan apagados) ni los enlaces."""
    from app.skills import spec
    if not p.is_dir():
        return [{"path": f"{it.get('_sub') or 'agents'}/{p.name}", "src_path": str(p.resolve())}]
    out = []
    for f in sorted(p.rglob("*")):
        rel = f.relative_to(p).as_posix()
        if f.is_file() and not f.is_symlink() and not spec.is_script(rel) and "scripts" not in rel.split("/")[:1]:
            out.append({"path": f"skills/{it['name']}/{rel}", "src_path": str(f.resolve())})
    return out[:50]


def _components(items: list[dict], pending: list[dict], fp: str) -> list[dict]:
    comps: list[dict] = []
    for it in items:
        if it["status"] not in ("safe", "disabled") or it["kind"] not in _KIND_TX:
            continue
        p = it.get("_abs")
        if p is None:
            continue
        p = Path(p)
        md = p / "SKILL.md" if p.is_dir() else p
        data = scan._read(md) or b""
        fm = scan._front(data) or {}
        desc = str(fm.get("description") or "")
        tools = fm.get("allowed-tools") or fm.get("tools") or []
        tools = [t.strip() for t in tools.split(",")] if isinstance(tools, str) else [str(t) for t in tools] if isinstance(tools, list) else []
        always = _est(f"- {it['name']}: {desc}") if it["kind"] == "skill" else 0
        comps.append(_comp(_KIND_TX[it["kind"]], f"{it['kind']}:{it['name']}", f"import:{it['tool']}", _files(it, p), hashlib.sha256(data).hexdigest(),
                           allowed_tools=tools[:30], tokens={"always": always, "on_demand": max(0, _est(data.decode('utf-8', 'replace')) - always)}))
    if pending:
        comps.append(_comp("plugin", f"import-config:{fp[:12]}", "import:config", [], fp,
                           permissions=[p["literal"] for p in pending if p["kind"] == "permission"],
                           hooks=[{"event": p.get("event"), "literal": p["literal"]} for p in pending if p["kind"] == "hook"],
                           mcp=[{"name": p["server"], "command": " ".join(p["command"]), "args": p["args"]} for p in pending if p["kind"] == "mcp_command"],
                           commands=[p["literal"] for p in pending if p["kind"] in ("hook", "mcp_command")], trust="pending-approval"))
    return comps


def preview(root: Path) -> dict:
    """FASE 1. No escribe nada ni activa nada. Lanza ValueError si la carpeta no existe (igual que `scan.preview`)."""
    root = Path(root)
    base_prev = scan.preview(root)                       # valida y calcula la huella
    hs: list = []
    eff, items, _sources = scan._collect(root, hs)
    pending: list[dict] = []
    discarded: list[dict] = []
    will, off = [], []
    for it in items:
        k, st = it["kind"], it["status"]
        pub = {kk: v for kk, v in it.items() if not kk.startswith("_")}
        if k == "hook":
            pending += _hook_pending(it)
        elif k == "mcp" and st == "disabled":
            pending.append(_mcp_pending(it))
        elif k == "permission":
            continue                                     # se rehacen literales abajo (scan solo trae un resumen truncado)
        elif st == "safe":
            will.append(pub)
        elif st == "disabled":
            off.append(pub)
        else:
            discarded.append(pub)
    for b in scan._bases(eff):
        ps, _ = _permission_rules(b)
        pending += ps
        discarded += _extra_settings_keys(b)
    # permisos que scan marcó pero no tenían reglas literales (p. ej. solo modo): ya cubiertos arriba; los únicos duplicados se quitan
    únicos, vistos = [], set()
    for p in pending:
        if p["id"] not in vistos:
            vistos.add(p["id"])
            únicos.append(p)
    pending = únicos
    vistos_d, d2 = set(), []
    for d in discarded:
        if d["id"] not in vistos_d:
            vistos_d.add(d["id"])
            d2.append(d)
    discarded = d2
    return {"phase": "preview", "writes_nothing": True, "activates_nothing": True, "root_name": eff.name, "sources": base_prev["sources"],
            "fingerprint": base_prev["fingerprint"], "will_import": will, "stored_off": off, "discarded": discarded, "pending_approval": pending,
            "counts": {"will_import": len(will), "stored_off": len(off), "discarded": len(discarded), "pending_approval": len(pending)},
            "equivalences": list(EQUIVALENCES), "components": _components(items, pending, base_prev["fingerprint"]),
            "approval": {"by": APPROVAL_BY, "rule": "cada elemento de pending_approval se aprueba por separado con su texto literal; "
                                                    "ningún modelo ni texto importado puede aprobar"},
            "note": "Vista previa: no escribe ni activa nada. Lo pendiente sigue inactivo hasta que la persona lo apruebe literalmente."}


def approval_valid(pending_item: dict, shown_literal: str, by: str) -> bool:
    """Una aprobación solo vale si la da la persona por la UI y el texto aprobado es EXACTAMENTE el literal mostrado."""
    return by == APPROVAL_BY and isinstance(shown_literal, str) and shown_literal == pending_item.get("literal") \
        and _key(pending_item["kind"], shown_literal) == pending_item.get("approval_key")


def to_plan(prev: dict, scope: str = "user", env: dict | None = None, tx: Any = None) -> dict:
    """Pasa los componentes al plan de `install_tx` (contrato con N1). Sin `install_tx` devuelve `{available: False}`: no inventa un plan."""
    if tx is None:
        try:
            from app.installation import transactions as tx                     # type: ignore[no-redef]
        except ImportError:
            return {"available": False, "reason": "install_tx no está disponible", "components": prev.get("components", [])}
    # persist=False: ver el plan no deja nada guardado; aprobar/aplicar lo decide la persona por install_tx.approve
    return {"available": True, "plan": tx.plan(prev.get("components", []), scope, {"persist": False, **(env or {})})}


def apply_preview_gate(prev: dict, apply_fn: Callable[..., dict], *args, **kw) -> dict:
    """FASE 2 (envoltorio): ejecuta la aplicación existente (`importers.apply.apply`, que ya deja scripts/hooks/MCP apagados) y devuelve
    junto al resultado lo que SIGUE pendiente. Nunca marca nada como aprobado."""
    res = apply_fn(*args, **kw)
    return {**res, "still_pending": [{k: p[k] for k in ("id", "kind", "literal", "approval_key", "state")} for p in prev["pending_approval"]],
            "activated_pending": 0}
