"""§4.14 / F59 — axe-core sobre las pantallas principales en Chromium: ninguna violación grave (serious/critical).
Se omite si falta Playwright/Chromium, frontend/dist o axe-core (npm ci en frontend)."""
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
AXE = ROOT / "frontend/node_modules/axe-core/axe.min.js"
pytest.importorskip("playwright.sync_api")
if not (ROOT / "frontend/dist/index.html").exists() or not AXE.exists():
    pytest.skip("falta frontend/dist o axe-core (npm ci && npm run build)", allow_module_level=True)
sys.path.insert(0, str(ROOT / "tests/e2e"))


def test_sin_violaciones_graves_de_accesibilidad(tmp_path):
    from harness import stack
    from playwright.sync_api import sync_playwright
    try:
        with sync_playwright() as p:
            p.chromium.launch().close()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"Chromium no disponible: {exc}")
    with stack(tmp_path) as (port, _ws):
        r = subprocess.run([sys.executable, str(ROOT / "tests/e2e/axe_flow.py"), str(port), str(AXE)],
                           capture_output=True, text=True, timeout=150)
    assert r.returncode == 0, r.stdout + r.stderr
