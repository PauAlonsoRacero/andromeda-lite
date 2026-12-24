"""ART-02..06 — el Estudio de artefactos en Chromium real (iframe aislado, conflicto, pizarra). Se omite si falta Playwright/Chromium o frontend/dist."""
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests/e2e"))
pytest.importorskip("playwright.sync_api")
if not (ROOT / "frontend/dist/index.html").exists():
    pytest.skip("falta frontend/dist (npm run build)", allow_module_level=True)


@pytest.mark.e2e
def test_estudio_aislamiento_y_conflicto(tmp_path):
    from harness import stack
    from playwright.sync_api import sync_playwright
    try:
        with sync_playwright() as p:
            p.chromium.launch().close()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"Chromium no disponible: {exc}")
    with stack(tmp_path) as (port, _ws):
        r = subprocess.run([sys.executable, str(ROOT / "tests/e2e/studio_flow.py"), str(port)], capture_output=True, text=True, timeout=240)
    assert r.returncode == 0, r.stdout[-2500:] + r.stderr[-2500:]
