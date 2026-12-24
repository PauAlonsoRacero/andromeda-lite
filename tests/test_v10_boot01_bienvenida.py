"""BOOT-01 (producción) — escena de Bienvenida servida por desktop.py: autónoma, sigue el manifiesto (SND-02),
se puede saltar, espera al backend lento sin repetir saludos y solo sale en la primera ejecución.
desktop.py se importa en un subproceso (redirige su salida y fija variables al importarse)."""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _html(tmp_path, lang="es"):
    env = {**os.environ, "HOME": str(tmp_path), "APPDATA": str(tmp_path), "XDG_DATA_HOME": str(tmp_path)}
    env.pop("ANDROMEDA_DATA_DIR", None)
    codigo = f"""import sys, json; sys.path.insert(0, {str(ROOT)!r})
import desktop as d
d._LANG = {lang!r}
open("out.json", "w").write(json.dumps({{"html": d.build_welcome_html(), "dec": d.welcome_decision()}}))
"""
    subprocess.run([sys.executable, "-c", codigo], env=env, capture_output=True, text=True, timeout=60, cwd=str(tmp_path))
    return json.loads((tmp_path / "out.json").read_text())


def test_escena_autonoma_con_el_manifiesto(tmp_path):
    if not (ROOT / "frontend/dist/sounds/welcome_score.wav").exists():
        pytest.skip("sin frontend/dist")
    out = _html(tmp_path)
    h = out["html"]
    assert h and "__" not in re.sub(r"window\.__welcome|__ANDROMEDA", "", h).replace("__welcome", "")
    assert not re.search(r'(src|href)="https?://', h) and "fetch(" not in h
    assert 'src="data:image/png;base64,' in h and 'src="data:audio/wav;base64,' in h
    man = json.loads((ROOT / "frontend/public/sounds/manifest.json").read_text(encoding="utf-8"))
    w = next(s for s in man["sounds"] if s["id"] == "welcome_score")
    assert json.dumps(w["sync_points_s"]) in h and f"END = {round(w['duration_ms'] / 1000, 3)}" in h
    assert '"Preparando Andromeda\\u2026"' in h or "Preparando Andromeda" in h
    assert out["dec"]["show"] is True and out["dec"]["reason"] == "new"     # carpeta de datos vacía: instalación nueva


def test_desktop_la_integra_sin_bloquear():
    src = (ROOT / "desktop.py").read_text(encoding="utf-8")
    assert 'build_welcome_html() if _show_welcome else None' in src
    assert '_first_run_call("mark_started")' in src and '_first_run_call("mark_seen", skipped=(res != "done"))' in src
    assert "welcomeBackendReady" in src and "window.setStage && setStage(" in src
    assert "desktop_assets" in (ROOT / "build_desktop.spec").read_text(encoding="utf-8")


def test_escena_en_navegador(tmp_path):
    """Chromium: completa ~10,5 s (ronda 3 de la UI: empieza en «Hello» y cada saludo nace de una letra de otro; el último es el
    del idioma de la app); Esc salta; sin backend espera en la composición final."""
    if not (ROOT / "frontend/dist/sounds/welcome_score.wav").exists():
        pytest.skip("sin frontend/dist")
    sync_playwright = pytest.importorskip("playwright.sync_api", reason="playwright no instalado (pip install playwright)").sync_playwright
    try:
        with sync_playwright() as p:
            p.chromium.launch().close()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"Chromium no disponible: {exc}")
    page = tmp_path / "w.html"
    page.write_text(_html(tmp_path)["html"], encoding="utf-8")
    url = page.as_uri()
    with sync_playwright() as p:
        b = p.chromium.launch(args=["--autoplay-policy=no-user-gesture-required"])
        pg = b.new_page(viewport={"width": 1100, "height": 720})
        vistos = []
        pg.expose_function("vi", lambda x: vistos.append(x))
        pg.add_init_script("new MutationObserver(() => { const h = document.getElementById('hello'); if (h) window.vi(h.textContent) })"
                           ".observe(document, {subtree: true, childList: true, characterData: true})")
        pg.goto(url)
        pg.evaluate("welcomeBackendReady()")
        pg.wait_for_function("window.__welcome === 'done'", timeout=16000)
        saludos = [v for i, v in enumerate(vistos) if v and (i == 0 or vistos[i - 1] != v)]
        assert saludos[0] == "Hello" and saludos[-1] == "Hola" and 5 <= len(saludos) <= 8, saludos
        assert len(set(saludos)) >= 5, saludos
        pg.screenshot(path=str(tmp_path / "fin.png"))
        # Esc salta; con el backend listo termina enseguida
        pg.goto(url)
        pg.evaluate("welcomeBackendReady()")
        pg.wait_for_timeout(500)
        pg.keyboard.press("Escape")
        pg.wait_for_function("window.__welcome === 'skipped'", timeout=4000)
        # backend lento: no termina y muestra «Preparando…»
        pg.goto(url)
        pg.wait_for_timeout(11500)
        assert pg.evaluate("window.__welcome") == ""
        assert "Preparando" in pg.locator("#hello").inner_text()
        pg.evaluate("welcomeBackendReady()")
        pg.wait_for_function("window.__welcome === 'done'", timeout=4000)
        b.close()


def test_logo_y_fuente_reales_de_andromeda(tmp_path):
    """El logo es el de la barra lateral (andromeda-logo.png, sin deformar) y el nombre va en Playfair Display 600 embebida."""
    import base64
    if not (ROOT / "frontend/dist/sounds/welcome_score.wav").exists():
        pytest.skip("sin frontend/dist")
    h = _html(tmp_path)["html"]
    logo = base64.b64encode((ROOT / "frontend/public/andromeda-logo.png").read_bytes()).decode()
    assert logo in h
    assert "@font-face{font-family:'Playfair Display';font-style:normal;font-weight:600" in h
    assert re.search(r"#name\{[^}]*font-family:'Playfair Display'[^}]*font-weight:600", h) and '>Andromeda</div>' in h
    assert re.search(r"#logo\{[^}]*height:120px;width:auto", h), "el logo conserva su proporción (249×186)"
    side = (ROOT / "frontend/src/components/Sidebar.jsx").read_text(encoding="utf-8")
    assert "/andromeda-logo.png" in side and "'Playfair Display'" in side and "font-weight:600" in side
