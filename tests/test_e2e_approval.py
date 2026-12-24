"""CODE-05 — tarjeta de aprobación en Chromium real (Code, Ollama falso, carpeta real)."""
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests/e2e"))


@pytest.mark.parametrize("flow", ["approval_flow", "leftovers_flow"])
def test_tarjeta_de_aprobacion_exacta_y_opciones(tmp_path, flow):
    from harness import stack
    from playwright.sync_api import sync_playwright
    try:
        with sync_playwright() as p:
            p.chromium.launch().close()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"Chromium no disponible: {exc}")
    with stack(tmp_path, fake_ollama=True) as (port, ws):
        r = subprocess.run([sys.executable, str(ROOT / f"tests/e2e/{flow}.py"), str(port), str(ws / "proy"), str(tmp_path / "shots")],
                           capture_output=True, text=True, timeout=240)
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-2500:]
