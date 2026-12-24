"""VIS-10 (y evidencia de VIS-05) — galería de componentes: solo en desarrollo, todos los estados accesibles y capturas
estables por componente comparadas con la línea base de tests/visual/galeria/."""
import functools
import http.server
import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FE = ROOT / "frontend"
BASE = ROOT / "tests/visual/galeria"
GAL = (FE / "src/dev/Gallery.jsx").read_text(encoding="utf-8")


def test_no_se_distribuye_en_produccion():
    idx = (FE / "src/index.jsx").read_text(encoding="utf-8")
    assert "(import.meta.env.DEV || import.meta.env.VITE_GALLERY === '1')" in idx
    dist = FE / "dist"
    if not dist.exists():
        pytest.skip("sin frontend/dist")
    for f in dist.rglob("*"):
        if f.is_file() and f.suffix in (".js", ".css", ".html"):
            t = f.read_text(encoding="utf-8", errors="ignore")
            assert "gal-item" not in t and "__gallery" not in t, f
    spec = (ROOT / "build_desktop.spec").read_text(encoding="utf-8")
    assert "dist-gallery" not in spec


def test_cubre_los_componentes_compartidos_y_todos_los_estados():
    for nombre in ("StateView", "STATES", "Toggle", "SettingRow", "Dropdown", "ContextMeter", "variant=\"banner\"",
                   "variant=\"card\"", "inline", "btn-primary", "cust-add", "banner-error"):
        assert nombre in GAL, nombre
    st = (FE / "src/components/State.jsx").read_text(encoding="utf-8")
    assert "export const STATES = ['empty', 'loading', 'partial', 'blocked', 'error', 'recovered']" in st


def test_ningun_panel_principal_usa_estados_ad_hoc():
    for p in ("CustomizePanel", "ModelsPanel", "ProjectsPanel", "ArtifactsPanel", "StatsPanel"):
        src = (FE / f"src/components/{p}.jsx").read_text(encoding="utf-8")
        assert 'class="mac-empty"' not in src and 'class="pj-empty"' not in src and 'class="banner banner-warn"' not in src, p
        assert "Necesitas al menos" not in src and "Activa un especialista" not in src, p   # textos sin traducir


def _png_diff(a: Path, b: Path) -> float:
    from PIL import Image, ImageChops
    ia, ib = Image.open(a).convert("RGB"), Image.open(b).convert("RGB")
    if ia.size != ib.size:
        return 1.0
    h = ImageChops.difference(ia, ib).histogram()
    tot = sum(i % 256 * n for i, n in enumerate(h))
    return tot / (ia.size[0] * ia.size[1] * 3 * 255)


def _capturar(dist: Path, out: Path):
    h = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(dist))
    h.log_message = lambda *a: None
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), h)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        return subprocess.run([sys.executable, str(ROOT / "tests/e2e/gallery_flow.py"), f"http://127.0.0.1:{srv.server_port}", str(out),
                               str(FE / "node_modules/axe-core/axe.min.js")], capture_output=True, text=True, timeout=300)
    finally:
        srv.shutdown()


def test_capturas_estables_y_iguales_a_la_linea_base(tmp_path):
    pytest.importorskip("playwright.sync_api")
    pytest.importorskip("PIL")
    if not (FE / "node_modules/.bin/vite").exists():
        pytest.skip("sin node_modules (npm ci)")
    dist = tmp_path / "dist-gallery"
    r = subprocess.run([str(FE / "node_modules/.bin/vite"), "build", "--outDir", str(dist), "--emptyOutDir"], cwd=FE,
                       env={**{k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "LANG")}, "VITE_GALLERY": "1"},
                       capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stderr[-1500:]
    a, b = tmp_path / "a", tmp_path / "b"
    for out in (a, b):
        r = _capturar(dist, out)
        if r.returncode != 0 and "Executable doesn't exist" in r.stderr:
            pytest.skip("Chromium no disponible")
        assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-1500:]      # incluye axe: 0 graves (salvo CONOCIDAS de 1.0/1.1)
    pngs = sorted(p.relative_to(a) for p in a.rglob("*.png"))
    assert len(pngs) >= 60
    inestables = [str(p) for p in pngs if _png_diff(a / p, b / p) > 0]
    assert not inestables, f"capturas no estables entre dos pasadas: {inestables}"
    if os.environ.get("ANDROMEDA_UPDATE_GALLERY_BASELINE") == "1" or not BASE.exists():
        shutil.rmtree(BASE, ignore_errors=True)
        shutil.copytree(a, BASE)
    cambiadas = [str(p) for p in pngs if not (BASE / p).exists() or _png_diff(a / p, BASE / p) > 0.002]
    assert not cambiadas, f"componentes con aspecto distinto a la línea base (ANDROMEDA_UPDATE_GALLERY_BASELINE=1 si es a propósito): {cambiadas}"
