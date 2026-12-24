#!/usr/bin/env python3
"""Importa el catálogo de plugins, skills y conectores de Claude a Andromeda (07/11/2026). Se puede volver a ejecutar.

Fuentes (repos públicos de Anthropic, Apache-2.0; los partner-built traen su propia MIT/Apache):
  anthropics/knowledge-work-plugins   → plugins de trabajo (Cowork/Chat) + marketplace con terceros
  anthropics/claude-plugins-official  → plugins de desarrollo (Code) + external_plugins + marketplace con terceros
  anthropics/skills                   → skills sueltas (docx, pdf, pptx, xlsx, frontend-design…)

Qué hace:
  1. COPIA (con atribución) los plugins cuyo código está en esos repos → config/plugins/claude/<id>/ (formato de Claude intacto:
     .claude-plugin/plugin.json, skills/*/SKILL.md, commands/*.md, .mcp.json, README.md…). Andromeda los lee tal cual.
  2. NO copia los plugins de terceros que el marketplace solo REFERENCIA (url / git-subdir con su propia licencia): los apunta
     en config/claude_directory.json para instalarlos bajo demanda desde Andromeda (clonando su origen, con su licencia).
  3. Junta todos los servidores MCP que declaran los plugins en ese mismo directorio (pestaña Conectores → Descubrir).

Uso:  python scripts/import_claude_catalog.py <carpeta con los 3 repos clonados>
      (git clone --depth 1 https://github.com/anthropics/{knowledge-work-plugins,claude-plugins-official,skills})
"""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEST = ROOT / "config" / "plugins" / "claude"
DIRECTORY = ROOT / "config" / "claude_directory.json"
REDISTRIBUIBLES = {"MIT", "Apache-2.0"}
MAX_FILE = 1_500_000                    # nada de vídeos/gifs/bundles enormes en el paquete de la app
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "dist", "build"}

# Categorías como las de Claude (Personalizar → Categorías), en castellano. La clave es el id estable.
CATEGORIES = {
    "engineering": "Ingeniería", "code": "Código", "files": "Archivos y documentos", "design-media": "Diseño y multimedia",
    "pipelines": "Pipelines y tareas programadas", "tickets": "Tickets y tareas", "apis": "APIs", "notes": "Notas y memoria",
    "reference": "Documentación de referencia", "ai": "Modelos de IA y agentes", "websites": "Sitios web",
    "databases": "Bases de datos", "contacts": "Contactos y leads", "cloud": "Servidores y nube", "finance": "Finanzas",
    "logs": "Logs y errores", "marketing": "Marketing", "email": "Correo y mensajes", "pull-requests": "Pull requests",
    "sales": "Ventas", "operations": "Operaciones", "product": "Producto", "research": "Investigación",
    "financial-services": "Servicios financieros", "dependencies": "Dependencias y paquetes", "learning": "Aprendizaje",
    "data": "Datos", "design": "Diseño", "security": "Seguridad", "hr": "Personas y RR. HH.", "legal": "Legal",
    "support": "Atención al cliente", "productivity": "Productividad", "other": "Otros",
}
MARKET_CAT = {"development": "code", "productivity": "productivity", "database": "databases", "monitoring": "logs",
              "security": "security", "deployment": "cloud", "design": "design", "automation": "pipelines", "learning": "learning",
              "testing": "code", "math": "research", "location": "apis", "migration": "code"}
NAME_CAT = {"bio-research": "research", "customer-support": "support", "data": "data", "design": "design",
            "engineering": "engineering", "enterprise-search": "notes", "finance": "finance", "human-resources": "hr",
            "legal": "legal", "marketing": "marketing", "operations": "operations", "product-management": "product",
            "productivity": "productivity", "sales": "sales", "small-business": "operations", "pdf-viewer": "files",
            "cowork-plugin-management": "ai", "apollo": "contacts", "brand-voice": "marketing", "common-room": "contacts",
            "slack": "email", "zoom-plugin": "email", "anthropic-skills": "files"}


def _cat_for(name: str, desc: str, market_cat: str | None = None) -> str:
    if name in NAME_CAT:
        return NAME_CAT[name]
    if name.endswith("-lsp"):
        return "code"
    if market_cat and market_cat in MARKET_CAT:
        return MARKET_CAT[market_cat]
    d = (name + " " + desc).lower()
    for words, cat in ((("pull request", " pr ", "review"), "pull-requests"), (("security", "vulnerab"), "security"),
                       (("database", "sql", "postgres"), "databases"), (("deploy", "cloud", "kubernetes", "terraform"), "cloud"),
                       (("design", "figma", "ui "), "design"), (("mcp", "plugin", "agent", "skill"), "ai"),
                       (("doc", "pdf", "file"), "files"), (("email", "slack", "message", "chat"), "email")):
        if any(w in d for w in words):
            return cat
    return "engineering"


def _copy_tree(src: Path, dst: Path) -> int:
    n = 0
    for p in src.rglob("*"):
        rel = p.relative_to(src)
        if any(part in SKIP_DIRS for part in rel.parts) or p.is_symlink():
            continue
        if p.is_file():
            if p.stat().st_size > MAX_FILE:
                continue
            t = dst / rel
            t.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, t)
            n += 1
    return n


def _mcp_servers(plugin_dir: Path) -> dict:
    f = plugin_dir / ".mcp.json"
    if not f.exists():
        return {}
    try:
        d = json.loads(f.read_text(encoding="utf-8"))
    except Exception:                                          # noqa: BLE001
        return {}
    return d.get("mcpServers", d) if isinstance(d, dict) else {}


def _meta(plugin_dir: Path) -> dict:
    f = plugin_dir / ".claude-plugin" / "plugin.json"
    try:
        return json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
    except Exception:                                          # noqa: BLE001
        return {}


def main(src: Path) -> None:
    kwp, off, sk = src / "knowledge-work-plugins", src / "claude-plugins-official", src / "skills"
    if DEST.exists():
        shutil.rmtree(DEST)
    DEST.mkdir(parents=True)
    vendored: list[dict] = []
    connectors: dict[str, dict] = {}

    def add(plugin_dir: Path, source: str, modes: list[str], license_name: str, market: dict | None = None) -> None:
        if license_name not in REDISTRIBUIBLES:                # p. ej. claude-security: «All rights reserved», no se puede redistribuir
            print(f"omitido (licencia no libre): {plugin_dir.name}")
            return
        meta = _meta(plugin_dir)
        pid = meta.get("name") or plugin_dir.name
        dst = DEST / pid
        files = _copy_tree(plugin_dir, dst)
        desc = meta.get("description") or (market or {}).get("description") or ""
        cat = _cat_for(pid, desc, (market or {}).get("category"))
        andro = {"source": source, "modes": modes, "category": cat, "license": license_name,
                 "author": (meta.get("author") or (market or {}).get("author") or {}).get("name", "Anthropic"),
                 "upstream": f"https://github.com/anthropics/{source}/tree/main/" + str(plugin_dir.relative_to(src / source))}
        (dst / ".claude-plugin").mkdir(exist_ok=True)
        (dst / ".claude-plugin" / "andromeda.json").write_text(json.dumps(andro, ensure_ascii=False, indent=1), encoding="utf-8")
        for sid, cfg in _mcp_servers(plugin_dir).items():
            c = connectors.setdefault(sid, {"id": sid, **{k: v for k, v in cfg.items() if k in ("type", "url", "command", "args", "headers")},
                                            "used_by": [], "category": cat})
            c["used_by"].append(pid)
        vendored.append({"id": pid, "files": files, "category": cat, "source": source})

    def lic(d: Path, default: str = "Apache-2.0") -> str:
        f = next((p for p in d.iterdir() if p.name.lower().startswith("licen")), None)
        if not f:
            return default
        head = f.read_text(encoding="utf-8", errors="replace")[:200]
        return "MIT" if "MIT" in head else "Apache-2.0" if "Apache" in head else "ver LICENSE"

    for d in sorted(kwp.iterdir()):
        if d.is_dir() and (d / ".claude-plugin" / "plugin.json").exists():
            add(d, "knowledge-work-plugins", ["chat"], lic(d))
    for d in sorted((kwp / "partner-built").iterdir()):
        if d.is_dir():
            add(d, "knowledge-work-plugins", ["chat"], lic(d))
    for d in sorted((off / "plugins").iterdir()):
        if d.is_dir():
            add(d, "claude-plugins-official", ["code"], lic(d))
    for d in sorted((off / "external_plugins").iterdir()):
        if d.is_dir():
            add(d, "claude-plugins-official", ["chat", "code"], lic(d))
    # anthropics/skills → un plugin «anthropic-skills» con todas las skills sueltas
    sdst = DEST / "anthropic-skills"
    n = _copy_tree(sk / "skills", sdst / "skills")
    for extra in ("README.md", "THIRD_PARTY_NOTICES.md"):
        if (sk / extra).exists():
            shutil.copy2(sk / extra, sdst / extra)
    (sdst / ".claude-plugin").mkdir(parents=True, exist_ok=True)
    (sdst / ".claude-plugin" / "plugin.json").write_text(json.dumps({
        "name": "anthropic-skills", "displayName": "Skills de Anthropic", "version": "1.0.0",
        "description": "Las skills de referencia de Anthropic: documentos Word, Excel, PowerPoint y PDF, diseño frontend, "
                       "creación de skills y de servidores MCP, arte generativo, comunicación interna y más.",
        "author": {"name": "Anthropic"}}, ensure_ascii=False, indent=1), encoding="utf-8")
    (sdst / ".claude-plugin" / "andromeda.json").write_text(json.dumps({
        "source": "skills", "modes": ["chat", "code"], "category": "files", "license": "Apache-2.0", "author": "Anthropic",
        "upstream": "https://github.com/anthropics/skills"}, ensure_ascii=False, indent=1), encoding="utf-8")
    vendored.append({"id": "anthropic-skills", "files": n, "category": "files", "source": "skills"})

    # Plugins de terceros que el marketplace solo referencia → directorio (instalación bajo demanda)
    have = {v["id"] for v in vendored}
    third: dict[str, dict] = {}
    for mk in (kwp / ".claude-plugin" / "marketplace.json", off / ".claude-plugin" / "marketplace.json"):
        m = json.loads(mk.read_text(encoding="utf-8"))
        for p in m.get("plugins", []):
            s = p.get("source")
            if isinstance(s, str) or p["name"] in have or p["name"] in third:
                continue
            if s.get("source") not in ("url", "git-subdir") or not str(s.get("url", "")).startswith("https://"):
                continue                                    # p. ej. «command»: ejecuta un instalador propio → no se ofrece
            third[p["name"]] = {"id": p["name"], "name": p.get("displayName") or p["name"], "description": p.get("description", ""),
                                "author": (p.get("author") or {}).get("name", ""), "homepage": p.get("homepage", ""),
                                "category": _cat_for(p["name"], p.get("description", ""), p.get("category")),
                                "source": {k: v for k, v in s.items() if k in ("source", "url", "path", "ref", "sha")},
                                "marketplace": m.get("name")}
    DIRECTORY.write_text(json.dumps({
        "generated": "2026-11-07", "categories": CATEGORIES,
        "plugins": sorted(third.values(), key=lambda x: x["id"]),
        "connectors": sorted(connectors.values(), key=lambda x: x["id"]),
        "note": "Plugins de terceros: no se incluyen en Andromeda; se instalan bajo demanda desde su origen y con SU licencia.",
    }, ensure_ascii=False, indent=1), encoding="utf-8")
    (DEST / "NOTICE.md").write_text(
        "# Plugins y skills de Claude incluidos en Andromeda\n\n"
        "Copiados sin modificar de los repositorios públicos de Anthropic (licencia Apache-2.0, salvo los partner-built, que "
        "conservan su licencia MIT/Apache en su carpeta):\n\n"
        "- https://github.com/anthropics/knowledge-work-plugins\n- https://github.com/anthropics/claude-plugins-official\n"
        "- https://github.com/anthropics/skills\n\n"
        "Andromeda solo añade `.claude-plugin/andromeda.json` (modo, categoría, origen). Copyright de sus autores.\n",
        encoding="utf-8")
    tot_sk = sum(len(list((DEST / v["id"]).glob("skills/*/SKILL.md"))) for v in vendored)
    tot_cmd = sum(len(list((DEST / v["id"]).glob("commands/*.md"))) for v in vendored)
    print(f"plugins incluidos: {len(vendored)} · skills: {tot_sk} · comandos: {tot_cmd} · "
          f"plugins de terceros en el directorio: {len(third)} · conectores: {len(connectors)}")


if __name__ == "__main__":
    main(Path(sys.argv[1] if len(sys.argv) > 1 else "."))
