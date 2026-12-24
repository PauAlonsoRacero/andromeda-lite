"""QA-05 · regresión visual: lógica de comparación (sintética), línea base explícita por plataforma y capturas estables de la app real."""
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tests/e2e"))
import visual_regression as vr  # noqa: E402

PIL = pytest.importorskip("PIL.Image")


def _png(path: Path, color=(10, 20, 30), size=(40, 30), dot=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    im = PIL.new("RGB", size, color)
    if dot:
        im.putpixel(dot, (255, 255, 255))
    im.save(path)


def test_igual_ok_y_diferencia_mide_ratio(tmp_path):
    base, new = tmp_path / "b", tmp_path / "n"
    _png(base / "1.2-dark/chat.png")
    _png(new / "1.2-dark/chat.png")
    rows = vr.compare_tree(base, new)
    assert rows[0]["estado"] == "ok" and rows[0]["ratio"] == 0 and vr.resumen(rows)["pasa"]
    _png(new / "1.2-dark/chat.png", color=(200, 20, 30))
    rows = vr.compare_tree(base, new, diff_dir=tmp_path / "d")
    assert rows[0]["estado"] == "cambiada" and rows[0]["ratio"] > vr.TOL_DEFAULT and not vr.resumen(rows)["pasa"]
    assert (tmp_path / "d/1.2-dark/chat.png").exists()          # imagen de diferencia para el informe


def test_un_pixel_suelto_entra_en_la_tolerancia_pero_se_contabiliza(tmp_path):
    base, new = tmp_path / "b", tmp_path / "n"
    _png(base / "c.png", size=(100, 100))
    _png(new / "c.png", size=(100, 100), dot=(3, 3))
    r = vr.compare_tree(base, new)[0]
    assert r["estado"] == "ok" and 0 < r["px_changed"] < 0.001


def test_tamano_distinto_siempre_falla(tmp_path):
    base, new = tmp_path / "b", tmp_path / "n"
    _png(base / "c.png", size=(40, 30))
    _png(new / "c.png", size=(41, 30))
    r = vr.compare_tree(base, new)[0]
    assert r["estado"] == "cambiada" and r["size_mismatch"]


def test_sin_linea_base_no_pasa_y_nunca_se_crea_sola(tmp_path):
    base, new = tmp_path / "no-existe", tmp_path / "n"
    _png(new / "c.png")
    rows = vr.compare_tree(base, new)
    assert rows[0]["estado"] == "sin_base" and not vr.resumen(rows)["pasa"]
    assert not base.exists(), "comparar NO debe escribir la línea base"
    assert vr.update_baselines(new, base) == 1 and vr.resumen(vr.compare_tree(base, new))["pasa"]   # solo la orden explícita la escribe


def test_base_huerfana_se_avisa(tmp_path):
    base, new = tmp_path / "b", tmp_path / "n"
    _png(base / "a.png"); _png(base / "vieja.png"); _png(new / "a.png")
    est = {r["captura"]: r["estado"] for r in vr.compare_tree(base, new)}
    assert est == {"a.png": "ok", "vieja.png": "huerfana"}


def test_informe_markdown_lista_lo_que_falla(tmp_path):
    base, new = tmp_path / "b", tmp_path / "n"
    _png(base / "a.png"); _png(new / "a.png", color=(255, 0, 0)); _png(new / "b.png")
    md = vr.report_md(vr.compare_tree(base, new), vr.TOL_DEFAULT, "linux-x86_64-chromium")
    assert "| a.png | cambiada |" in md and "| b.png | sin_base |" in md


def test_plan_de_combos_cubre_diseños_temas_e_incognito():
    assert {(d, t) for d, t, _ in vr.COMBOS} >= {(d, t) for d in ("1.0", "1.1", "1.2") for t in ("dark", "light")}
    assert any(inc for *_, inc in vr.COMBOS) and vr.combo_name("1.2", "dark", True) == "1.2-dark-incognito"
    assert "animation:none" in vr.FREEZE_CSS and "transition:none" in vr.FREEZE_CSS


def test_la_clave_de_plataforma_separa_las_bases():
    k = vr.platform_key()
    assert k.endswith("-chromium") and k.split("-")[0] in ("linux", "macos", "windows")
    assert vr.BASE_ROOT.as_posix().endswith("tests/visual/app")


# ── app real ───────────────────────────────────────────────────────────────────────────────────
def _stack_o_skip(tmp_path):
    pytest.importorskip("playwright.sync_api")
    if not (ROOT / "frontend/dist/index.html").exists():
        pytest.skip("sin frontend/dist")
    from harness import stack
    from playwright.sync_api import sync_playwright
    try:
        with sync_playwright() as p:
            p.chromium.launch().close()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"Chromium no disponible: {exc}")
    return stack(tmp_path)


def _capturar(port, out):
    return subprocess.run([sys.executable, str(ROOT / "tests/e2e/visual_flow.py"), str(port), str(out)], capture_output=True, text=True, timeout=280)


def test_capturas_de_la_app_son_estables_y_se_comparan_con_la_base_de_esta_plataforma(tmp_path):
    with _stack_o_skip(tmp_path) as (port, _ws):
        a, b = tmp_path / "a", tmp_path / "b"
        for out in (a, b):
            r = _capturar(port, out)
            assert r.returncode == 0, r.stdout[-1500:] + r.stderr[-1500:]
    n = len(list(a.rglob("*.png")))
    assert n == len(vr.COMBOS) * 3
    # el fondo de 1.1/1.2 deja ruido residual de ~1e-6 (tramado de degradados) entre dos pasadas: se admite 1/10 de la tolerancia
    inestables = [x for x in vr.compare_tree(a, b, tol=vr.TOL_DEFAULT / 10) if x["estado"] != "ok"]
    assert not inestables, f"capturas no estables entre dos pasadas: {inestables}"
    base = vr.BASE_ROOT / vr.platform_key()
    if not base.exists():
        pytest.skip(f"sin línea base para {vr.platform_key()} (generarla a propósito: scripts/visual_regression.py update-baselines)")
    rows = vr.compare_tree(base, a, diff_dir=tmp_path / "diff")
    assert vr.resumen(rows)["pasa"], vr.report_md(rows, vr.TOL_DEFAULT, vr.platform_key())
