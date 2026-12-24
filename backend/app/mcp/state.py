"""
state.py — Qué conectores MCP tiene activados el usuario.

Antes el estado se escribía dentro del mcp_servers.yaml de la propia app. En
Windows ese archivo está en C:\\Program Files y no se puede escribir sin permisos
de administrador: activar un conector fallaba. Además, cada actualización de la
app reemplazaba el YAML y el usuario perdía sus conectores.

Ahora el catálogo (el YAML) es de solo lectura y el estado vive en la carpeta de
datos del usuario, aplicado encima.
"""
from __future__ import annotations

import json
import os
from pathlib import Path


def _path() -> Path:
    # CORE-01: antes caía en la ruta RELATIVA "data/" si no había variables. Ahora: ANDROMEDA_DATA_DIR, o la carpeta de
    # la base de memoria si solo se fijó esa, o el resolvedor único.
    if os.environ.get("ANDROMEDA_DATA_DIR") or not os.environ.get("ANDROMEDA_MEMORY_DB_PATH"):
        from app.platform_support import paths
        return paths.data_dir() / "mcp_state.json"
    return Path(os.environ["ANDROMEDA_MEMORY_DB_PATH"]).parent / "mcp_state.json"


def _como_bool(v) -> bool | None:
    """N3-028: un booleano de verdad; las cadenas «true/false/1/0» de estados antiguos se migran; lo demás no vale (None).
    Antes `bool("false")` valía True y activaba el servidor."""
    if isinstance(v, bool):
        return v
    if isinstance(v, str) and v.strip().lower() in ("true", "1", "yes"):
        return True
    if isinstance(v, str) and v.strip().lower() in ("false", "0", "no", ""):
        return False
    if isinstance(v, int) and v in (0, 1):
        return bool(v)
    return None


def overrides() -> dict[str, bool]:
    try:
        datos = json.loads(_path().read_text(encoding="utf-8"))
        bruto = datos.get("enabled") if isinstance(datos, dict) else None
        if not isinstance(bruto, dict):
            return {}
        out = {str(k): b for k, v in bruto.items() if (b := _como_bool(v)) is not None}
        return out
    except (OSError, ValueError, AttributeError):
        return {}


def set_enabled(server_id: str, enabled: bool) -> None:
    if not isinstance(enabled, bool) or not isinstance(server_id, str) or not server_id:
        raise TypeError("set_enabled: server_id debe ser texto y enabled un booleano")        # N3-028
    from app.platform_support.fsutil import atomic_write_text, locked
    with locked(_path()):                         # CORE-04: leer-modificar-escribir sin perder la de otro hilo
        actual = overrides()
        actual[server_id] = bool(enabled)
        atomic_write_text(_path(), json.dumps({"enabled": actual}, indent=2))


def apply(config: dict, project_root=None) -> dict:
    """Aplica el estado del usuario sobre el catálogo (en memoria). `project_root`: los servidores de instalaciones desactivadas para ese proyecto."""
    servidores = (config or {}).get("servers") or {}
    for sid, en in overrides().items():
        if sid in servidores:
            servidores[sid]["enabled"] = en
    if project_root:
        from app.data.install_manifest import disabled_for
        for sid in disabled_for(project_root).get("ids", {}).get("mcp", ()):
            if sid in servidores:
                servidores[sid]["enabled"] = False
    from app.mcp import imported                      # importados de otras herramientas: nunca activos sin aprobar el comando
    return imported.merge_into(config if config is not None else {}, overrides())
