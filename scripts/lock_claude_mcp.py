"""lock_claude_mcp.py — regenera config/plugins/claude-mcp.lock.json (1.2).

El lock guarda la huella del `.mcp.json` de cada plugin de Claude incluido. Si un archivo cambia sin pasar por aquí, Andromeda bloquea sus
conectores. Ejecútalo solo DESPUÉS de revisar los cambios (por ejemplo, tras scripts/import_claude_catalog.py):

    python scripts/lock_claude_mcp.py            # escribe el lock y lista lo que cambia
    python scripts/lock_claude_mcp.py --check    # código 1 si no está al día
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app import plugins as pl  # noqa: E402

NOTA = "sha256 del JSON canónico del .mcp.json de cada plugin incluido. Se regenera con scripts/lock_claude_mcp.py tras revisar los cambios."


def build(plugins_dir: Path) -> dict:
    out = {}
    for sub in sorted((plugins_dir / "claude").iterdir()):
        if (sub / ".mcp.json").is_file():
            out[json.loads((sub / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))["name"]] = pl.mcp_hash(sub)
    return {"format": "andromeda-mcp-lock/1", "note": NOTA, "plugins": dict(sorted(out.items()))}


def main(argv: list[str]) -> int:
    d = ROOT / "config" / "plugins"
    if not (d / "claude").is_dir():
        print("config/plugins/claude no está en este árbol: el lock no se toca")
        return 0
    f, nuevo = d / pl.MCP_LOCK, build(d)
    try:
        viejo = json.loads(f.read_text(encoding="utf-8")).get("plugins") or {}
    except (OSError, ValueError):
        viejo = {}
    cambios = sorted(k for k in {*viejo, *nuevo["plugins"]} if viejo.get(k) != nuevo["plugins"].get(k))
    for k in cambios:
        print(("cambia " if k in viejo and k in nuevo["plugins"] else "nuevo  " if k in nuevo["plugins"] else "quitado ") + k)
    if "--check" in argv:
        return 1 if cambios else 0
    f.write_text(json.dumps(nuevo, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"{len(nuevo['plugins'])} plugins en {f.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
