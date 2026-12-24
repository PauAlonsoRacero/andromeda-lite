"""UI-01 — conectores con logo local, estado visible y CLI a un clic."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests/e2e"))


def test_conectores_con_logo_estado_y_cli(tmp_path):
    from harness import stack
    from playwright.sync_api import sync_playwright
    try:
        with sync_playwright() as p:
            p.chromium.launch().close()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"Chromium no disponible: {exc}")
    with stack(tmp_path) as (port, _ws):
        r = subprocess.run([sys.executable, str(ROOT / "tests/e2e/connectors_flow.py"), str(port), str(tmp_path / "shots")],
                           capture_output=True, text=True, timeout=200)
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-2500:]


def test_cada_marca_del_catalogo_tiene_logo_o_monograma_declarado():
    brands = json.loads((ROOT / "frontend/src/data/brands.json").read_text(encoding="utf-8"))
    assert brands["source"].endswith("(CC0-1.0)") and len(brands["icons"]) >= 25
    assert all(v["d"].startswith(("M", "m")) for v in brands["icons"].values())
    doc = (ROOT / "docs/BRANDS.md").read_text(encoding="utf-8")
    assert "CC0" in doc and "marcas" in doc.lower() and "monograma" in doc.lower()
