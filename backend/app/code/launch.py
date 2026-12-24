"""HAR-A03: `.andromeda/launch.json` — configuraciones de arranque declaradas por el proyecto.

    {"configurations": [{"name": "web", "command": "npm run dev", "port": 5173}]}

Solo se LEEN y se validan: nada se ejecuta desde aquí. El agente las ve como sugerencia y las lanza con
`run_command(background=true, port=…)`, que sigue pidiendo aprobación por comando. Un archivo roto devuelve el error,
no se adivina.
"""
from __future__ import annotations

import json
from pathlib import Path

MAX_BYTES = 64 * 1024
MAX_CONFIGS = 20


class LaunchError(ValueError):
    pass


def path_of(root: Path) -> Path:
    return Path(root) / ".andromeda" / "launch.json"


def load(root: Path) -> list[dict]:
    p = path_of(root)
    if not p.is_file():
        return []
    if p.stat().st_size > MAX_BYTES:
        raise LaunchError("launch.json demasiado grande")
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise LaunchError(f"launch.json no es JSON válido: {exc}") from exc
    confs = data.get("configurations") if isinstance(data, dict) else None
    if not isinstance(confs, list):
        raise LaunchError("launch.json necesita una lista «configurations»")
    out, vistos = [], set()
    for i, c in enumerate(confs[:MAX_CONFIGS]):
        if not isinstance(c, dict):
            raise LaunchError(f"configuración {i}: debe ser un objeto")
        name, cmd = str(c.get("name") or "").strip(), str(c.get("command") or "").strip()
        if not name or not cmd:
            raise LaunchError(f"configuración {i}: faltan «name» o «command»")
        if name in vistos:
            raise LaunchError(f"configuración repetida: {name}")
        vistos.add(name)
        port = c.get("port")
        if port is not None:
            if not isinstance(port, int) or isinstance(port, bool) or not (1 <= port <= 65535):
                raise LaunchError(f"configuración {name}: «port» debe ser un entero 1-65535")
        out.append({"name": name[:80], "command": cmd[:1000], "port": port})
    return out
