"""QA-06 · accesibilidad por pantalla × diseño × tema, flujos de teclado, emulación de reduced-motion y forced-colors."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tests/e2e"))
import a11y_report as ar  # noqa: E402

AXE = ROOT / "frontend/node_modules/axe-core/axe.min.js"


def _v(id_, impact, n=1):
    return {"id": id_, "impact": impact, "n": n, "help": "x", "ej": []}


def test_la_severidad_distingue_bloquea_de_aviso():
    f = ar.fila("chat", "normal", [_v("color-contrast", "serious"), _v("heading-order", "moderate"), _v("aria-allowed-role", "minor"), _v("x", "critical")])
    assert [v["id"] for v in f["bloquean"]] == ["color-contrast", "x"] and len(f["avisos"]) == 2
    assert not ar.resumen([f])["pasa"]
    assert ar.resumen([ar.fila("chat", "normal", [_v("heading-order", "moderate")])])["pasa"]      # los avisos se registran, no rompen


def test_un_fallo_de_teclado_rompe_y_una_excepcion_declarada_no(monkeypatch):
    f = ar.fila("p", "normal", [], [{"flujo": "a", "ok": True}, {"flujo": "b", "ok": False, "detalle": "d"}])
    assert not ar.resumen([f])["pasa"] and "**teclado** b" in ar.informe_md([f])
    monkeypatch.setitem(ar.KNOWN, ("p", "color-contrast"), "motivo")
    g = ar.fila("p", "normal", [_v("color-contrast", "serious")])
    assert ar.resumen([g])["pasa"] and len(g["declaradas"]) == 1
    assert ar.caducadas([ar.fila("p", "normal", [])]) == [("p", "color-contrast")]               # excepción que ya no aparece → se avisa


def test_el_informe_markdown_es_por_pantalla():
    md = ar.informe_md([ar.fila("chat · 1.2-dark", "normal", [_v("heading-order", "moderate")]), ar.fila("paleta · 1.2-dark", "forced-colors", [])])
    assert "| chat · 1.2-dark | normal | 0 | 1 |" in md and "| paleta · 1.2-dark | forced-colors | 0 | 0 |" in md


def test_el_foco_de_los_botones_sobrevive_a_colores_forzados():
    css = (ROOT / "frontend/src/styles/ui12.css").read_text(encoding="utf-8")
    assert "@media (forced-colors: active)" in css and "outline: 2px solid Highlight" in css


def test_flujo_completo_en_chromium(tmp_path):
    pytest.importorskip("playwright.sync_api")
    if not (ROOT / "frontend/dist/index.html").exists() or not AXE.exists():
        pytest.skip("falta frontend/dist o axe-core")
    from harness import stack
    from playwright.sync_api import sync_playwright
    try:
        with sync_playwright() as p:
            p.chromium.launch().close()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"Chromium no disponible: {exc}")
    out = tmp_path / "informe.json"
    with stack(tmp_path) as (port, _ws):
        r = subprocess.run([sys.executable, str(ROOT / "tests/e2e/a11y_flow.py"), str(port), str(AXE), str(out)], capture_output=True, text=True, timeout=560)
    assert r.returncode == 0, r.stdout[-1500:] + r.stderr[-1500:]
    filas = json.loads(out.read_text(encoding="utf-8"))
    contextos = {f["contexto"] for f in filas}
    assert contextos == {"normal", "reduced-motion", "forced-colors"}
    pantallas = {f["pantalla"] for f in filas}
    assert {f"chat · {d}-{t}" for d in ("1.0", "1.1", "1.2") for t in ("dark", "light")} <= pantallas
    res = ar.resumen(filas)
    assert res["pasa"], ar.informe_md(filas)
