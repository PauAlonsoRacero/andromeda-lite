"""Solo se redistribuyen plugins con licencia libre: uno «All rights reserved» no puede ir en el repositorio ni en la app."""
import json
import re
from pathlib import Path

PLUGINS = Path(__file__).resolve().parents[1] / "config" / "plugins"
PROHIBE = re.compile(r"all rights reserved.{0,400}proprietary|you may not:?.{0,200}distribute", re.I | re.S)


def test_ningun_plugin_incluido_prohibe_redistribuir():
    malos = [str(f.relative_to(PLUGINS)) for f in PLUGINS.rglob("LICEN*") if f.is_file() and PROHIBE.search(f.read_text(encoding="utf-8", errors="replace"))]
    assert malos == []


def test_la_licencia_declarada_es_libre():
    for f in (PLUGINS / "claude").glob("*/.claude-plugin/andromeda.json"):
        assert json.loads(f.read_text(encoding="utf-8"))["license"] in {"MIT", "Apache-2.0"}, f
