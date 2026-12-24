"""VIS-02 — materiales: cristal solo en controles y navegación (≤ 2 a la vez en 1.2), nada con transparencia reducida,
y alternativas para colores forzados y navegadores sin backdrop-filter."""
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests/e2e"))


def test_superficies_con_cristal(tmp_path):
    from harness import stack
    from playwright.sync_api import sync_playwright
    try:
        with sync_playwright() as p:
            p.chromium.launch().close()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"Chromium no disponible: {exc}")
    with stack(tmp_path) as (port, _ws):
        r = subprocess.run([sys.executable, str(ROOT / "tests/e2e/glass_flow.py"), str(port)], capture_output=True, text=True, timeout=150)
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-2000:]


def test_alternativas_declaradas():
    css = (ROOT / "frontend/src/styles/ui12.css").read_text(encoding="utf-8")
    for x in ("@media (prefers-reduced-transparency: reduce)", "body.reduce-transparency", "@media (forced-colors: active)",
              "@supports not (backdrop-filter: blur(1px))"):
        assert x in css, x
    d12 = (ROOT / "frontend/src/styles/design12.css").read_text(encoding="utf-8")
    assert "--d12-mat-regular" in d12 and "--d12-mat-opaque" in d12
