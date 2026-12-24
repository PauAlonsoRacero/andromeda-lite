"""ECO-06 — asistente de importación en Chromium real: detectar, revisar, cancelar en cada paso, importar, informe y deshacer."""
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests/e2e"))
sys.path.insert(0, str(ROOT / "tests"))


def test_asistente_de_importacion_flujo_completo(tmp_path):
    from harness import stack
    from playwright.sync_api import sync_playwright
    from test_v10_eco05_importers import _arbol
    try:
        with sync_playwright() as p:
            p.chromium.launch().close()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"Chromium no disponible: {exc}")
    origen = _arbol(tmp_path / "origen")
    with stack(tmp_path, fake_ollama=True) as (port, _ws):
        r = subprocess.run([sys.executable, str(ROOT / "tests/e2e/import_flow.py"), str(port), str(origen), str(tmp_path / "shots")],
                           capture_output=True, text=True, timeout=240)
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-2500:]
