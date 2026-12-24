"""Servidores MCP importados de otras herramientas (Claude Code, Codex, Gemini CLI, Cursor) — C60/F47/F48.

Reglas: no se ejecuta nada al importar; todo entra DESACTIVADO y sin aprobar; solo se activa tras aprobar el comando EXACTO
(huella SHA-256 del comando mostrado); los valores de variables de entorno NO se copian (solo sus nombres, que pasan a ser
claves que el usuario introduce en Andromeda); un paquete de npx/uvx sin versión exacta no se puede activar (F48).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path

from app.platform_support.fsutil import atomic_write_text

SOURCES = ("claude", "codex", "gemini", "cursor", "cli", "catalog")   # cli: `andromeda mcp add` (P16); catalog: NEW-61
MAX_SERVERS = 30
_ID = re.compile(r"[^a-z0-9]+")
_NPM = re.compile(r"^(@[\w.-]+/)?[\w.-]+@\d+\.\d+\.\d+([-+][\w.]+)?$")
_PY = re.compile(r"^[\w.-]+==\d[\w.]*$")
_ENVNAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
_PELIGRO = re.compile(r"(^|[\s/\\])(sudo|su|rm|dd|mkfs|curl|wget|nc|ssh|powershell|pwsh|cmd|bash|sh|zsh)(\.exe)?($|[\s])", re.I)


def _path() -> Path:
    # CORE-01: antes caía en la ruta RELATIVA "data/" si no había variables. Ahora: ANDROMEDA_DATA_DIR, o la carpeta de
    # la base de memoria si solo se fijó esa, o el resolvedor único.
    if os.environ.get("ANDROMEDA_DATA_DIR") or not os.environ.get("ANDROMEDA_MEMORY_DB_PATH"):
        from app.platform_support import paths
        return paths.data_dir() / "mcp_imported.json"
    return Path(os.environ["ANDROMEDA_MEMORY_DB_PATH"]).parent / "mcp_imported.json"


def fingerprint(command: list[str]) -> str:
    return hashlib.sha256(json.dumps([str(c) for c in command], ensure_ascii=False).encode()).hexdigest()[:16]


def pin_status(command: list[str]) -> tuple[str, str]:
    """('pinned'|'unpinned'|'custom', motivo). npx/uvx exigen versión exacta; otros ejecutables no se pueden comprobar."""
    exe = Path(str(command[0])).name.lower().removesuffix(".exe").removesuffix(".cmd")
    args = [str(a) for a in command[1:] if not str(a).startswith("-")]
    pkg = args[0] if args else ""
    if exe == "npx":
        return ("pinned", "") if _NPM.match(pkg) and "@latest" not in pkg else ("unpinned", f"npx sin versión exacta ({pkg or 'sin paquete'})")
    if exe in ("uvx", "pipx"):
        return ("pinned", "") if _PY.match(pkg) else ("unpinned", f"{exe} sin «==versión» ({pkg or 'sin paquete'})")
    return "custom", "ejecutable propio: no se puede comprobar qué versión es"


def _clean(raw: dict, source: str) -> dict:
    cmd = raw.get("command")
    if isinstance(cmd, str):
        cmd = [cmd, *[str(a) for a in (raw.get("args") or [])]]
    if not isinstance(cmd, list) or not cmd or not all(isinstance(c, str) and c and len(c) < 1000 for c in cmd) or len(cmd) > 40:
        raise ValueError("comando no válido")
    env = raw.get("env") if isinstance(raw.get("env"), dict) else {}
    names = sorted({str(k) for k in env if _ENVNAME.match(str(k))})
    status, why = pin_status(cmd)
    warnings = ([why] if why else []) + (["las variables de entorno no se copian: introduce sus valores en Andromeda"] if names else [])
    if _PELIGRO.search(" ".join(cmd)):
        warnings.append("el comando usa un intérprete o una herramienta de red/sistema: léelo entero antes de aprobar")
    # SEC-10 paso 6: ningún conector importado está verificado por Andromeda → se recomienda aislarlo y fijar versión.
    exe = Path(str(cmd[0])).name.lower()
    aislado = exe in ("docker", "podman")
    recomendacion = None if aislado else (
        "Conector no verificado: ejecútalo aislado en un contenedor (p. ej. `docker run --rm -i --network none "
        "--read-only <imagen>@sha256:…`) y fija la versión exacta del paquete o de la imagen.")
    return {"command": cmd, "requires_key": names, "source": source, "pin": status, "warnings": warnings,
            "fingerprint": fingerprint(cmd), "approved": False, "verified": False, "isolated": aislado,
            "recommendation": recomendacion}


def load() -> dict:
    try:
        d = json.loads(_path().read_text(encoding="utf-8"))
        return d if isinstance(d, dict) and isinstance(d.get("servers"), dict) else {"servers": {}}
    except (OSError, ValueError):
        return {"servers": {}}


def _save(d: dict) -> None:
    _path().parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(_path(), json.dumps(d, ensure_ascii=False, indent=2))


def slug(source: str, name: str) -> str:
    return f"imp-{source}-{_ID.sub('-', str(name).lower()).strip('-')[:40] or 'servidor'}"


def add(source: str, servers: dict) -> dict:
    """Añade (sin activar) servidores propuestos. Devuelve {'added': [ids], 'skipped': [{name, reason}]}."""
    if source not in SOURCES:
        raise ValueError("origen desconocido")
    if not isinstance(servers, dict):
        raise ValueError("se esperaba un objeto {nombre: configuración}")
    d = load()
    added, skipped = [], []
    for name, raw in servers.items():
        sid = slug(source, name)
        if not isinstance(raw, dict):
            skipped.append({"name": str(name), "reason": "configuración no válida"}); continue
        if raw.get("url") and not raw.get("command"):
            skipped.append({"name": str(name), "reason": "servidor remoto (URL): no se importa"}); continue
        try:
            c = _clean(raw, source)
        except ValueError as exc:
            skipped.append({"name": str(name), "reason": str(exc)}); continue
        old = d["servers"].get(sid)
        if old and old.get("fingerprint") == c["fingerprint"]:
            c["approved"] = bool(old.get("approved"))             # mismo comando: se conserva la aprobación
        if sid not in d["servers"] and len(d["servers"]) >= MAX_SERVERS:
            skipped.append({"name": str(name), "reason": f"máximo {MAX_SERVERS} servidores importados"}); continue
        c["label"] = f"{name} (importado de {source})"
        d["servers"][sid] = c
        added.append(sid)
    _save(d)
    return {"added": added, "skipped": skipped}


def approve(sid: str, fp: str) -> bool:
    """Aprueba SOLO si la huella coincide con el comando guardado (lo que el usuario vio)."""
    d = load()
    s = d["servers"].get(sid)
    if not s or s.get("fingerprint") != fp or fingerprint(s["command"]) != fp:
        return False
    if s["pin"] == "unpinned":
        return False
    s["approved"] = True
    _save(d)
    return True


def remove(sid: str) -> bool:
    d = load()
    if d["servers"].pop(sid, None) is None:
        return False
    _save(d)
    return True


def merge_into(config: dict, enabled: dict[str, bool]) -> dict:
    """Añade al catálogo los importados. Sin aprobar o con versión sin fijar, nunca quedan activos."""
    servers = config.setdefault("servers", {})
    for sid, s in load()["servers"].items():
        if sid in servers:
            continue
        ok = bool(s.get("approved")) and s.get("pin") != "unpinned" and fingerprint(s["command"]) == s.get("fingerprint")
        servers[sid] = {"label": s.get("label", sid), "enabled": bool(enabled.get(sid)) and ok,
                        "description": f"Importado de {s.get('source')}. " + ("Aprobado." if ok else "Pendiente de aprobar el comando exacto."),
                        "command": list(s["command"]), "install": " ".join(s["command"]), "requires_key": list(s.get("requires_key") or []),
                        "runtime": "node" if Path(s["command"][0]).name.startswith("npx") else "python" if Path(s["command"][0]).name.startswith(("uvx", "pipx")) else "other",
                        "setup": "auto", "risk": "alto" if s.get("pin") != "pinned" else "normal", "imported": True}
        # NEW-61/56: lo instalado desde el catálogo lleva su perfil de aislamiento y, si es imagen, el runtime docker
        if s.get("isolation_profile"):
            servers[sid]["isolation_profile"] = s["isolation_profile"]
        if s.get("runtime") == "docker" and s.get("image"):
            servers[sid].update(runtime="docker", image=s["image"], args=[])
        if s.get("catalog"):
            c = s["catalog"]
            servers[sid]["catalog"] = {k: c.get(k) for k in ("source", "id", "version", "commit", "license", "repo")}
    return config
