"""W4: selección dirigida en hojas de varias pestañas (v2): ref con «sheet», guardia por pestaña, región por pestaña."""
import pytest

from app.artifacts import selection as sel
from app.artifacts.store import ArtifactError, ArtifactStore


@pytest.fixture
def st(tmp_path):
    return ArtifactStore(tmp_path / "art")


def _v2(st):
    c = {"version": 2, "active": 0, "sheets": [
        {"name": "Ventas", "columns": 3, "rows": [["a", "b", "c"], [1, 2, 3]]},
        {"name": "Costes", "columns": 3, "rows": [["x", "y", "z"], [4, 5, 6]]}]}
    return st.create("sheet", "h", c)


def test_ref_v2_valida_la_pestana_y_por_defecto_usa_la_activa(st):
    art = st.get(_v2(st)["id"])
    assert sel.parse_ref(art, {"kind": "range", "range": "b2"})["sheet"] == "Ventas"
    r = sel.parse_ref(art, {"kind": "range", "range": "A1:B2", "sheet": "Costes"})
    assert r["sheet"] == "Costes" and r["range"] == "A1:B2"
    for bad in ({"kind": "range", "range": "A1", "sheet": "Nada"}, {"kind": "range", "range": "A1", "sheet": 3}, {"kind": "range", "range": "Z1", "sheet": "Ventas"}):
        with pytest.raises(ValueError):
            sel.parse_ref(art, bad)


def test_guardia_distingue_pestanas_y_region_value_lee_la_correcta(st):
    a = _v2(st)
    art = st.get(a["id"])
    ref = sel.parse_ref(art, {"kind": "range", "range": "B2", "sheet": "Costes"})
    assert sel.region_value("sheet", art["content"], ref) == [5]
    assert sel.outside_region(art, ref, [{"op": "set", "path": "/sheets/1/rows/1/1", "value": 9}]) == []
    assert sel.outside_region(art, ref, [{"op": "set", "path": "/sheets/0/rows/1/1", "value": 9}]) == ["/sheets/0/rows/1/1"]   # misma celda, otra pestaña
    assert sel.outside_region(art, ref, [{"op": "set", "path": "/sheets/1/rows/0/0", "value": 9}]) != []
    sel.set_active(st, a["id"], {"kind": "range", "range": "B2", "sheet": "Costes"}, "5")
    with pytest.raises(ArtifactError, match="fuera de ella"):
        sel.guard_agent_patch(st, a["id"], [{"op": "set", "path": "/sheets/0/rows/1/1", "value": 9}])


def test_hoja_v1_rechaza_una_pestana_ajena(st):
    h = st.create("sheet", "v1", {"columns": 2, "rows": [["a", "b"]]})
    art = st.get(h["id"])
    assert "sheet" not in sel.parse_ref(art, {"kind": "range", "range": "A1"})
    with pytest.raises(ValueError):
        sel.parse_ref(art, {"kind": "range", "range": "A1", "sheet": "Otra"})
