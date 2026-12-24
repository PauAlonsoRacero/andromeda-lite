"""VIS-03 — escala tipográfica documentada y usada; sin estilos en línea nuevos con valores literales."""
import importlib.util
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("type_scale", ROOT / "scripts/design/type_scale.py")
ts = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ts)


def test_informe_al_dia_y_sin_estilos_en_linea_nuevos():
    assert ts.main(["--check"]) == 0


def test_ningun_literal_que_coincida_con_la_escala():
    inv = ts.inventory()
    assert all(d["literales_en_escala"] == 0 for d in inv.values()), inv
    assert inv["font-size"]["tokens_usados"] > 800 and inv["font-weight"]["tokens_usados"] > 200


def test_tokens_definidos_una_vez():
    css = (ROOT / "frontend/src/styles/index.css").read_text(encoding="utf-8")
    for t in list(ts.FS.values()) + list(ts.LH.values()) + list(ts.FW.values()):
        assert len(re.findall(rf"{t}\s*:\s*[0-9.]", css)) == 1, t


def test_la_regla_detecta_un_estilo_en_linea_nuevo(tmp_path, monkeypatch):
    f = tmp_path / "X.jsx"
    f.write_text('<div style="font-size:13px;padding:7px">x</div>\n<span style={`gap:3px`} />')
    monkeypatch.setattr(ts, "SRC", tmp_path)
    monkeypatch.setattr(ts, "ROOT", tmp_path)
    assert ts.inline_counts() == {"X.jsx": 3}


def test_migracion_no_toca_calc_ni_definiciones():
    m = ts._decl("font-size")
    assert not m.search("font-size: calc(12.5px * 2);") and not m.search("--fs-sm:    12.5px;")
    assert m.search("font-size: 12.5px !important;")
