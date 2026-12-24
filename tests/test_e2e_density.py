"""VIS-04 — dos densidades: misma letra (≥ 10.5 px), menos espacio en la compacta, en chat y ajustes principales."""
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests/e2e"))


def test_ambas_densidades(tmp_path):
    from harness import stack
    from playwright.sync_api import sync_playwright
    try:
        with sync_playwright() as p:
            p.chromium.launch().close()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"Chromium no disponible: {exc}")
    with stack(tmp_path) as (port, _ws):
        r = subprocess.run([sys.executable, str(ROOT / "tests/e2e/density_flow.py"), str(port), str(tmp_path / "shots")],
                           capture_output=True, text=True, timeout=200)
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-2000:]


def test_densidad_con_tokens_y_contexto_code():
    st = (ROOT / "frontend/src/stores/settings.js").read_text(encoding="utf-8")
    assert "export const DENSITIES = ['comfortable', 'compact']" in st
    css = (ROOT / "frontend/src/styles/ui12.css").read_text(encoding="utf-8")
    bloque = css[css.index("VIS-04: tokens de densidad"):]
    bloque = bloque[:bloque.index("\n\n")] if "\n\n" in bloque else bloque
    assert "--dn-cell-y" in bloque and "font-size" not in bloque.split("*/", 1)[1]
    d12 = (ROOT / "frontend/src/styles/design12.css").read_text(encoding="utf-8")
    assert 'body.design-12[data-ctx="code"]' in d12
    app = (ROOT / "frontend/src/App.jsx").read_text(encoding="utf-8")
    assert "document.body.dataset.ctx" in app and "document.body.dataset.density" in app
