"""UI-02 — Personalizar abre en Descubrir, categorías al final con skills y plugins, directorio por páginas."""
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests/e2e"))


def test_descubrir_primero_categorias_al_final_y_paginacion(tmp_path):
    from harness import stack
    from playwright.sync_api import sync_playwright
    try:
        with sync_playwright() as p:
            p.chromium.launch().close()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"Chromium no disponible: {exc}")
    with stack(tmp_path) as (port, _ws):
        r = subprocess.run([sys.executable, str(ROOT / "tests/e2e/customize_discover_flow.py"), str(port), str(tmp_path / "shots")],
                           capture_output=True, text=True, timeout=200)
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-2500:]


def test_el_directorio_ya_no_se_recorta_a_120():
    src = (ROOT / "frontend/src/components/CustomizePanel.jsx").read_text(encoding="utf-8")
    assert "slice(0, 120)" not in src and "DIR_PAGE" in src and "createSignal('discover')" in src
