"""VIS-08 — incógnito y tema: todas las superficies cambian en el mismo intervalo (fotogramas medidos en Chromium) y con
movimiento reducido el cambio es instantáneo."""
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_una_sola_transicion_en_css():
    css = (ROOT / "frontend/src/styles/ui12.css").read_text(encoding="utf-8")
    assert "html.transmuting body * { transition-property: opacity, transform, filter !important; }" in css
    assert "@media (prefers-reduced-motion: no-preference) {\nhtml.transmuting .titlebar" in css
    top = (ROOT / "frontend/src/components/TopBar.jsx").read_text(encoding="utf-8")
    assert "aria-pressed={props.incognito()}" in top and "class=\"tb-incognito\"" in top   # sin transición propia en línea


def test_la_red_de_seguridad_anterior_no_corta_la_siguiente():
    js = (ROOT / "frontend/src/services/transmute.js").read_text(encoding="utf-8")
    assert "const turno = ++_turn" in js and "clearTimeout(_safety)" in js and "MIN_MS" in js


def test_fotogramas_intermedios_sin_desfases(tmp_path):
    pytest.importorskip("playwright.sync_api")
    if not (ROOT / "frontend/dist/index.html").exists():
        pytest.skip("falta frontend/dist (npm run build)")
    sys.path.insert(0, str(ROOT / "tests/e2e"))
    from harness import stack
    with stack(tmp_path) as (port, _ws):
        r = subprocess.run([sys.executable, str(ROOT / "tests/e2e/transmute_flow.py"), str(port)],
                           capture_output=True, text=True, timeout=200)
    if r.returncode != 0 and "Executable doesn't exist" in r.stderr:
        pytest.skip("Chromium no disponible")
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-2000:]
