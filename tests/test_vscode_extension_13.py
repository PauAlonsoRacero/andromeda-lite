"""Extensión de VS Code: lógica probada con node --test (sin VS Code). La integración con el editor real NO se prueba aquí."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

EXT = Path(__file__).resolve().parent.parent / "vscode-extension"


@pytest.mark.skipif(not shutil.which("node"), reason="sin node")
def test_node_suite():
    r = subprocess.run(["node", "--test", *map(str, sorted((EXT / "test").glob("*.test.js")))], capture_output=True, text=True, timeout=120)  # noqa: S603,S607
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-500:]


def test_sin_dependencias_ni_red_externa():
    for f in [EXT / "extension.js", *(EXT / "src").glob("*.js")]:
        src = f.read_text(encoding="utf-8")
        for mod in re.findall(r"require\('([^']+)'\)", src):
            assert mod.startswith("./") or mod in {"vscode", "fs", "os", "path"}, (f.name, mod)
        assert not re.search(r"https?://(?!127\.0\.0\.1|localhost)", src.replace("http://127.0.0.1", ""))


def test_version_alineada_y_comandos_registrados():
    pj = json.loads((EXT / "package.json").read_text(encoding="utf-8"))
    assert pj["version"] == (EXT.parent / "VERSION").read_text().strip()
    ext = (EXT / "extension.js").read_text(encoding="utf-8")
    assert all(c["command"] in ext for c in pj["contributes"]["commands"])
