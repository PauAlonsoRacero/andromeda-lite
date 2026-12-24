"""BOOT-04: «Start» sustituye al Onboarding (5 pasos, migración de claves, sin listas fijas)."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FE = ROOT / "frontend"
START = FE / "src/components/Start.jsx"
APP = FE / "src/App.jsx"


def test_start_sustituye_a_onboarding():
    assert START.exists()
    assert not (FE / "src/components/Onboarding.jsx").exists()
    app = APP.read_text(encoding="utf-8")
    import re
    assert re.search(r"import\s+Start\s+from\s+'\./components/Start(\.jsx)?'", app)
    assert "decideStart" in app and "start-reminder" in app


def test_cinco_pasos_y_sin_estilos_en_linea():
    src = START.read_text(encoding="utf-8")
    for s in ("hello", "ollama", "models", "activate", "ready"):
        assert f"'{s}'" in src or f'"{s}"' in (FE / "src/services/startstate.js").read_text(encoding="utf-8")
    assert "style={{" not in src, "Start no usa estilos en línea (VIS-03)"
    assert "/api/models/recommend" in src, "los modelos salen del recomendador (MOD-02)"


def test_el_comando_de_ollama_no_se_ejecuta():
    """Se muestra para copiar; ni Start ni el backend lanzan instaladores."""
    src = START.read_text(encoding="utf-8")
    assert "ollamaInstallCommand" in src
    assert "/api/ollama/install" not in src


def test_textos_en_seis_idiomas():
    import re
    pat = re.compile(r"['\"]((?:start|rec)\.[a-z_]+)['\"]\s*:")
    packs = {lang: set(pat.findall((FE / f"src/i18n/{lang}.js").read_text(encoding="utf-8")))
             for lang in ("es", "en", "de", "zh", "fr", "ca")}
    assert len(packs["es"]) >= 30
    for lang, keys in packs.items():
        assert keys == packs["es"], (lang, sorted(packs["es"] ^ keys)[:5])
    usadas = {k for k in re.findall(r"t\(['\"]((?:start|rec)\.[a-z_]+)", START.read_text(encoding="utf-8")) if not k.endswith("_")}  # prefijos dinámicos
    assert usadas <= packs["es"], sorted(usadas - packs["es"])


@pytest.mark.skipif(shutil.which("node") is None, reason="sin node")
def test_migracion_de_claves_node():
    r = subprocess.run(["node", "--test", "test/startstate_boot04.test.mjs"], cwd=FE,
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-2000:]
