#!/usr/bin/env python3
"""BASE-01 (Plan Maestro v10): inventario reproducible del repositorio.

Solo lee. No importa nada con efectos: la app se crea con un directorio de datos
temporal y sin arrancar el ciclo de vida (no hay red, ni Ollama, ni MCP).

Uso (desde la raíz del repo):
    PYTHONPATH=backend ANDROMEDA_ENVIRONMENT=test python docs/dev/baseline_inventory.py > inventario.json

Dos ejecuciones sobre el mismo árbol dan el mismo JSON byte a byte (todo va
ordenado y no se incluye ninguna fecha, ruta absoluta ni identificador de proceso).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
FRONT = ROOT / "frontend" / "src"
CONFIG = ROOT / "config"


def _read(p: Path) -> str:
    try:
        return p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def rutas() -> dict:
    """Rutas HTTP y WebSocket tal como las registra `create_app()`."""
    tmp = tempfile.mkdtemp(prefix="andromeda-base01-")
    os.environ.setdefault("ANDROMEDA_ENVIRONMENT", "test")
    os.environ["ANDROMEDA_DATA_DIR"] = tmp
    os.environ.setdefault("MEMORY_DB_PATH", str(Path(tmp) / "memory.db"))
    sys.path.insert(0, str(BACKEND))
    from app import create_app  # noqa: PLC0415

    app = create_app()
    http, ws, otros = [], [], []

    def recorrer(rutas_, prefijo=""):
        # FastAPI reciente guarda cada include_router como un nodo perezoso
        # (_IncludedRouter): hay que bajar a su router original con el prefijo.
        for r in rutas_:
            nombre = type(r).__name__
            if nombre == "_IncludedRouter":
                pref = getattr(r.include_context, "prefix", "") or ""
                recorrer(r.original_router.routes, prefijo + pref)
                continue
            path = prefijo + getattr(r, "path", "")
            if nombre in ("APIRoute", "Route"):
                for m in sorted(getattr(r, "methods", None) or []):
                    if m not in ("HEAD", "OPTIONS"):
                        http.append(f"{m} {path}")
            elif "WebSocket" in nombre:
                ws.append(path)
            else:
                otros.append(f"{nombre} {path}")

    recorrer(app.routes)
    return {
        "http": sorted(set(http)),
        "websocket": sorted(set(ws)),
        "otros_montajes": sorted(set(otros)),
    }


def comandos_slash() -> dict:
    sys.path.insert(0, str(BACKEND))
    from app.core import slash_commands as sc  # noqa: PLC0415

    canon: dict[str, dict] = {}
    for clave, cmd in sc.COMMANDS.items():
        e = canon.setdefault(cmd.name, {"kind": cmd.kind, "aliases": []})
        if clave != cmd.name:
            e["aliases"].append(clave)
    for e in canon.values():
        e["aliases"].sort()
    return dict(sorted(canon.items()))


_PERSISTED = re.compile(r"persisted\(\s*['\"]([A-Za-z0-9_.\-]+)['\"]")
_LS = re.compile(r"localStorage\.(?:getItem|setItem|removeItem)\(\s*['\"]([^'\"]+)['\"]")
_UISTATE = re.compile(r"/api/uistate/([A-Za-z0-9_.\-]+)")
_ANDRO_KEY = re.compile(r"['\"](andromeda[_.][A-Za-z0-9_.\-]+)['\"]")


def frontend() -> dict:
    persisted, ls, ui, literales = set(), set(), set(), set()
    componentes, otros = [], []
    for p in sorted(FRONT.rglob("*")):
        if not p.is_file() or p.suffix not in (".js", ".jsx"):
            continue
        rel = p.relative_to(ROOT).as_posix()
        if p.suffix == ".jsx":
            componentes.append(rel)
        else:
            otros.append(rel)
        if p.name == "i18n.js":
            continue  # textos, no claves de estado
        t = _read(p)
        persisted.update(_PERSISTED.findall(t))
        ls.update(_LS.findall(t))
        ui.update(_UISTATE.findall(t))
        literales.update(_ANDRO_KEY.findall(t))
    return {
        "ajustes_persisted": sorted(persisted),
        "claves_localstorage_directas": sorted(ls - persisted),
        "claves_uistate_en_url": sorted(ui),
        "literales_andromeda_no_persisted": sorted(literales - persisted - ls),
        "componentes_jsx": componentes,
        "modulos_js": otros,
    }


def _yaml(p: Path):
    import yaml  # noqa: PLC0415

    try:
        return yaml.safe_load(_read(p)) or {}
    except Exception as exc:  # noqa: BLE001
        return {"__error__": type(exc).__name__}


def conectores() -> dict:
    data = _yaml(CONFIG / "mcp_servers.yaml")
    servers = data.get("servers", {}) if isinstance(data, dict) else {}
    out = {}
    for nombre, s in sorted(servers.items()):
        s = s or {}
        cmd = s.get("command") or []
        out[nombre] = {
            "runtime": s.get("runtime"),
            "needs": s.get("needs"),
            "lanzador": cmd[0] if cmd else None,
            "requires_key": sorted(s.get("requires_key") or []),
            "verified": s.get("verified"),
            "category": s.get("category"),
            "enabled": s.get("enabled"),
        }
    cli = {}
    for p in sorted((CONFIG / "cli_profiles").glob("*.yaml")):
        d = _yaml(p)
        cli[p.stem] = sorted(d.keys()) if isinstance(d, dict) else []
    return {"mcp_servers": out, "cli_profiles": cli}


def ecosistema() -> dict:
    skills = sorted(p.name for p in (CONFIG / "skills").iterdir() if p.is_dir())
    plugins = {}
    for p in sorted((CONFIG / "plugins").iterdir()):
        if not p.is_dir():
            continue
        manifiestos = sorted(
            f.relative_to(p).as_posix()
            for f in p.rglob("*")
            if f.is_file() and f.name in ("plugin.yaml", "plugin.json", "SKILL.md")
        )
        plugins[p.name] = {
            "manifiestos_plugin": sum(1 for m in manifiestos if not m.endswith("SKILL.md")),
            "skills": sum(1 for m in manifiestos if m.endswith("SKILL.md")),
            "archivos": sum(1 for f in p.rglob("*") if f.is_file()),
        }
    return {"skills_de_serie": skills, "plugins": plugins}


_FMT = re.compile(r"['\"]([A-Za-z0-9_\-./]*\.(?:db|sqlite|sqlite3|jsonl|json))['\"]")
_NO_DATOS = ("package", "tsconfig", "manifest.json", "openapi")


def formatos() -> dict:
    """Nombres de archivo persistidos citados en el backend y en desktop.py (heurística)."""
    por_archivo: dict[str, set[str]] = {}
    fuentes = [*sorted((BACKEND / "app").rglob("*.py")), ROOT / "desktop.py"]
    for p in fuentes:
        t = _read(p)
        for nombre in _FMT.findall(t):
            base = nombre.rsplit("/", 1)[-1]
            if not base or base.startswith(".json") or any(x in base for x in _NO_DATOS):
                continue
            por_archivo.setdefault(base, set()).add(p.relative_to(ROOT).as_posix())
    sqlite = sorted(
        p.relative_to(ROOT).as_posix()
        for p in sorted((BACKEND / "app").rglob("*.py"))
        if "sqlite3.connect" in _read(p)
    )
    return {
        "archivos_citados": {k: sorted(v) for k, v in sorted(por_archivo.items())},
        "modulos_con_sqlite3_connect": sqlite,
    }


def pruebas() -> dict:
    t = ROOT / "tests"
    return {
        "archivos_test": len(sorted(t.glob("test_*.py"))),
        "archivos_e2e": sorted(p.relative_to(ROOT).as_posix() for p in (t / "e2e").glob("*.py"))
        if (t / "e2e").is_dir()
        else [],
    }


def main() -> None:
    inv = {
        "rutas": rutas(),
        "comandos_slash": comandos_slash(),
        "frontend": frontend(),
        "conectores": conectores(),
        "ecosistema": ecosistema(),
        "formatos_persistidos": formatos(),
        "pruebas": pruebas(),
    }
    inv["resumen"] = {
        "rutas_http": len(inv["rutas"]["http"]),
        "rutas_websocket": len(inv["rutas"]["websocket"]),
        "comandos_slash": len(inv["comandos_slash"]),
        "ajustes_persisted": len(inv["frontend"]["ajustes_persisted"]),
        "componentes_jsx": len(inv["frontend"]["componentes_jsx"]),
        "mcp_servers": len(inv["conectores"]["mcp_servers"]),
        "cli_profiles": len(inv["conectores"]["cli_profiles"]),
        "skills_de_serie": len(inv["ecosistema"]["skills_de_serie"]),
        "plugins": len(inv["ecosistema"]["plugins"]),
        "skills_en_plugins": sum(p["skills"] for p in inv["ecosistema"]["plugins"].values()),
        "archivos_test": inv["pruebas"]["archivos_test"],
    }
    cuerpo = json.dumps(inv, ensure_ascii=False, indent=1, sort_keys=True)
    inv["sha256_del_inventario"] = hashlib.sha256(cuerpo.encode("utf-8")).hexdigest()
    sys.stdout.write(json.dumps(inv, ensure_ascii=False, indent=1, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
