"""CODE-01 — el panel «Ejecutar» del dock sustituye a Codex, en navegador real contra el backend real (ejecución real en el aislamiento)."""
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests/e2e"))


@pytest.mark.skipif(sys.platform == "win32", reason="el dock de Code se probó solo en Linux/macOS")
def test_panel_ejecutar_unico_y_ejecuta_de_verdad(tmp_path):
    from harness import stack
    from playwright.sync_api import sync_playwright
    try:
        with sync_playwright() as p:
            p.chromium.launch().close()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"Chromium no disponible: {exc}")
    with stack(tmp_path) as (port, ws):
        r = subprocess.run([sys.executable, str(ROOT / "tests/e2e/run_flow.py"), str(port), str(ws / "proy"), str(tmp_path / "shots")],
                           capture_output=True, text=True, timeout=240)
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-2500:]
