"""Fase 4 — panel de Progreso/Usado derivado del registro de eventos, en Chromium (3 pasos, 60 lecturas, 2 dominios)."""
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
pytest.importorskip("playwright.sync_api")
if not (ROOT / "frontend/dist/index.html").exists():
    pytest.skip("falta frontend/dist (npm run build)", allow_module_level=True)
sys.path.insert(0, str(ROOT / "tests/e2e"))
sys.path.insert(0, str(ROOT / "backend"))


@pytest.mark.e2e
def test_panel_progreso_derivado_del_registro(tmp_path):
    from harness import stack
    from playwright.sync_api import sync_playwright
    try:
        with sync_playwright() as p:
            p.chromium.launch().close()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"Chromium no disponible: {exc}")
    data = tmp_path / "data"
    data.mkdir()
    with stack(tmp_path, fake_ollama=True) as (port, _ws):
        r = subprocess.run([sys.executable, str(ROOT / "tests/e2e/progress_flow.py"), str(port), str(tmp_path / "shots"), str(data)],
                           capture_output=True, text=True, timeout=120)
    import shutil
    shutil.copytree(tmp_path / "shots", "/tmp/shots_progress", dirs_exist_ok=True)
    assert r.returncode == 0, r.stdout + r.stderr
