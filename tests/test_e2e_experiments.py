"""UI-04 — selector animado de Experimentos: píldora con transform, teclado y movimiento reducido."""
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests/e2e"))


def test_selector_de_experimentos(tmp_path):
    from harness import stack
    from playwright.sync_api import sync_playwright
    try:
        with sync_playwright() as p:
            p.chromium.launch().close()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"Chromium no disponible: {exc}")
    with stack(tmp_path) as (port, _ws):
        r = subprocess.run([sys.executable, str(ROOT / "tests/e2e/experiments_flow.py"), str(port), str(tmp_path / "shots")],
                           capture_output=True, text=True, timeout=200)
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-2500:]


def test_solo_transform_y_variante_sin_movimiento():
    css = (ROOT / "frontend/src/styles/ui12.css").read_text(encoding="utf-8")
    b = css[css.index("UI-04. Selector animado"):]
    assert "transition: transform var(--ui-in) var(--ease-ui)" in b and "translateX(100%)" in b
    assert "prefers-reduced-motion: reduce) { .exp-thumb { transition: none; }" in b
    thumb = b[b.index(".exp-thumb {"):b.index("}", b.index(".exp-thumb {"))]
    for prohibido in ("transition: left", "transition: width", "transition: all"):
        assert prohibido not in thumb
