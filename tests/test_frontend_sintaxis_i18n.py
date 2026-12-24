"""El fichero de traducciones debe ser JavaScript válido (una comilla sin escapar rompió la compilación del 06/11)."""
from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.skipif(shutil.which("node") is None, reason="node no instalado")
@pytest.mark.parametrize("ruta", ["frontend/src/stores/i18n.js"] + [f"frontend/src/i18n/{x}.js" for x in ("es", "en", "de", "zh", "fr", "ca")])
def test_i18n_es_javascript_valido(ruta):
    with tempfile.TemporaryDirectory() as d:
        copia = Path(d) / "check.mjs"
        copia.write_text((ROOT / ruta).read_text(encoding="utf-8"), encoding="utf-8")
        r = subprocess.run(["node", "--check", str(copia)], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr[-600:]
