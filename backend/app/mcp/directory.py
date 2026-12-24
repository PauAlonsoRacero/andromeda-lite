"""Lectura del directorio integrado de conectores."""
from app.platform_support.paths import bundle_config


def claude_directory() -> dict:
    import json as _json
    f = bundle_config() / "claude_directory.json"
    try:
        return _json.loads(f.read_text(encoding="utf-8"))
    except Exception:                                          # noqa: BLE001
        return {"connectors": [], "categories": {}}


def directory_command(c: dict) -> tuple[list[str], list[str]]:
    """Comando local para un conector del directorio: los remotos (http/sse) van por mcp-remote con versión fija (como el
    catálogo); las cabeceras con ${VAR} pasan a ser claves que el usuario introduce. Los stdio se copian tal cual."""
    import re as _re
    if c.get("url"):
        cmd = ["npx", "-y", "mcp-remote@0.15.1", str(c["url"])]
        for k, v in (c.get("headers") or {}).items():
            cmd += ["--header", f"{k}:{v}"]
        names = sorted(set(_re.findall(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}", " ".join(cmd))))
        return cmd, names
    cmd = [str(c.get("command") or ""), *[str(a) for a in c.get("args") or []]]
    return cmd, []


