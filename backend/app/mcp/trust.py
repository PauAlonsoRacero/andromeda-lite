"""Lectura de la confianza local configurada para un conector MCP."""


def server_trusted(manager, server_id: str) -> bool:
    try:
        cfg = (manager._load_config().get("servers", {}) or {}).get(server_id) or {}
        return str(cfg.get("trust", "")).lower() == "trusted"
    except Exception:                                      # noqa: BLE001
        return False
