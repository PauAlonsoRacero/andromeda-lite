"""VIS-01 — diseño 1.2 aislado: ámbito CSS, 1.0/1.1 congelados (hash de reglas + estilos calculados) y clase de cuerpo."""
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("design_freeze", ROOT / "scripts/design_freeze.py")
df = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(df)
BASE = ROOT / "tests/manifests/diseno_linea_base.json"


def test_design12_todo_bajo_su_ambito():
    assert df.scope_errors() == []


def test_el_comprobador_de_ambito_detecta_fugas(tmp_path, monkeypatch):
    f = tmp_path / "design12.css"
    f.write_text(".card { color: red }\n@keyframes rise {}\nbody.design-12 { --x: 1px }\n")
    monkeypatch.setattr(df, "D12", f)
    e = df.scope_errors()
    assert any(".card" in x for x in e) and any("rise" in x for x in e) and any("--x" in x for x in e)


def test_reglas_de_10_y_11_congeladas():
    assert df.main(["--check"]) == 0, "una hoja de 1.0/1.1 cambió: si es a propósito, scripts/design_freeze.py --update"


def test_ajuste_ayudantes_y_clases():
    s = (ROOT / "frontend/src/stores/settings.js").read_text(encoding="utf-8")
    assert "export const DESIGNS = ['1.0', '1.1', '1.2']" in s
    assert "export const designIs" in s and "export const designAtLeast" in s and "designClasses" in s
    assert "export const design = () => '1.2'" in s
    app = (ROOT / "frontend/src/App.jsx").read_text(encoding="utf-8")
    assert "design() === '1.1'" not in app and "designClasses(design())" in app
    for f in (ROOT / "frontend/src").rglob("*.js*"):
        if "i18n" not in f.parts:
            assert "design() === '1.1'" not in f.read_text(encoding="utf-8") and "design()==='1.1' ?" not in f.read_text(encoding="utf-8"), f


def test_diseno_unico_sin_invitacion():
    sp = (ROOT / "frontend/src/components/SettingsPanel.jsx").read_text(encoding="utf-8")
    assert "S.setDesign(" not in sp and "d12-invite" not in sp
    idx = (ROOT / "frontend/src/index.jsx").read_text(encoding="utf-8")
    assert idx.index("ui12.css") < idx.index("design12.css")        # 1.2 se carga la última


def test_linea_base_visual_de_10_y_11_y_clase_de_12(tmp_path):
    pytest.importorskip("playwright.sync_api")
    if not (ROOT / "frontend/dist/index.html").exists():
        pytest.skip("falta frontend/dist (npm run build)")
    sys.path.insert(0, str(ROOT / "tests/e2e"))
    from harness import stack
    out = tmp_path / "d.json"
    with stack(tmp_path) as (port, _ws):
        r = subprocess.run([sys.executable, str(ROOT / "tests/e2e/design_flow.py"), str(port), str(out)],
                           capture_output=True, text=True, timeout=150)
    if r.returncode != 0 and "Executable doesn't exist" in r.stderr:
        pytest.skip("Chromium no disponible")
    assert r.returncode == 0, r.stdout + r.stderr
    d = json.loads(out.read_text(encoding="utf-8"))
    assert d["1.0"]["body_classes"] == ["design-10"]
    assert d["1.1"]["body_classes"] == ["design-11"]
    assert d["1.2"]["body_classes"] == ["design-11", "design-12"]
    assert d["1.2"] != d["1.1"], "1.2 debería verse distinto de 1.1"
    if os.environ.get("ANDROMEDA_UPDATE_DESIGN_BASELINE") == "1" or not BASE.exists():
        BASE.write_text(json.dumps({k: d[k] for k in ("1.0", "1.1")}, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    base = json.loads(BASE.read_text(encoding="utf-8"))
    for k in ("1.0", "1.1"):
        assert d[k] == base[k], f"el aspecto de {k} cambió (ANDROMEDA_UPDATE_DESIGN_BASELINE=1 si es a propósito)"
