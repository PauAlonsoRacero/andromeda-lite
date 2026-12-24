"""Diseño unificado de la 1.2 en un navegador real (tests/e2e/diseno_flow.py)."""
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests/e2e"))


@pytest.mark.e2e
def test_diseno_unificado(tmp_path):
    from harness import stack
    from playwright.sync_api import sync_playwright
    try:
        with sync_playwright() as p:
            p.chromium.launch().close()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"Chromium no disponible: {exc}")
    with stack(tmp_path) as (port, _):
        r = subprocess.run([sys.executable, str(ROOT / "tests/e2e/diseno_flow.py"), str(port), str(tmp_path)],
                           capture_output=True, text=True, timeout=240)
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-2500:]
