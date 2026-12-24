"""CODE-07 — volver a un punto + rehacer en Chromium real (Code, Ollama falso, carpeta real)."""
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests/e2e"))


def test_rewind_restaura_pide_confirmar_y_se_rehace(tmp_path):
    from harness import stack
    from playwright.sync_api import sync_playwright
    try:
        with sync_playwright() as p:
            p.chromium.launch().close()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"Chromium no disponible: {exc}")
    with stack(tmp_path, fake_ollama=True) as (port, ws):
        r = subprocess.run([sys.executable, str(ROOT / "tests/e2e/rewind_flow.py"), str(port), str(ws / "proy"), str(tmp_path / "shots")],
                           capture_output=True, text=True, timeout=240)
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-2500:]


def test_la_cola_de_rehacer_sobrevive_a_recargar(tmp_path):
    from harness import stack
    from playwright.sync_api import sync_playwright
    try:
        with sync_playwright() as p:
            p.chromium.launch().close()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"Chromium no disponible: {exc}")
    with stack(tmp_path, fake_ollama=True) as (port, ws):
        r = subprocess.run([sys.executable, str(ROOT / "tests/e2e/rewind_persist_flow.py"), str(port), str(ws / "proy"), str(tmp_path / "shots"), str(tmp_path / "data")],
                           capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-2500:]
