"""Un texto que no cabe en el modelo, en Chromium real con Ollama falso."""
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
pytest.importorskip("playwright.sync_api")
if not (ROOT / "frontend/dist/index.html").exists():
    pytest.skip("falta frontend/dist (npm run build)", allow_module_level=True)
sys.path.insert(0, str(ROOT / "tests/e2e"))


def test_texto_mas_largo_que_la_ventana(tmp_path):
    from harness import stack
    from playwright.sync_api import sync_playwright
    try:
        with sync_playwright() as p:
            p.chromium.launch().close()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"Chromium no disponible: {exc}")
    with stack(tmp_path, fake_ollama=True) as (port, _ws):
        r = subprocess.run([sys.executable, str(ROOT / "tests/e2e/long_text_flow.py"), str(port), str(tmp_path)],
                           capture_output=True, text=True, timeout=150)
    assert r.returncode == 0, r.stdout + r.stderr
