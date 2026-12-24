"""UX-011 F1: tipo «Hoja» (rejilla con fórmulas) en el marco de artefactos: crear, editar a mano, cambio del agente,
deshacer por versión, exportar y reabrir."""
import io
import json

import pytest

from app.artifacts.kinds import sheet as sh
from app.artifacts.store import ArtifactStore


@pytest.fixture
def st(tmp_path):
    return ArtifactStore(tmp_path / "art")


def _vals(rows, cols=None):
    return sh.evaluate({"columns": cols or max(len(r) for r in rows), "rows": rows})


def test_formulas_basicas_y_rangos():
    v = _vals([[1, 2, "=A1+B1"], [3, 4, "=SUM(A1:B2)"], ["=AVERAGE(A1:A2)", "=MAX(A1:B2)*2", "=(A1+B1)/B2"]])
    assert v[0][2] == 3 and v[1][2] == 10 and v[2][0] == 2 and v[2][1] == 8 and v[2][2] == 0.75


def test_errores_quedan_en_la_celda():
    v = _vals([["=A1"], ["=1/0"], ["=ZZ9"], ["=__import__('os')"], ["=B5+1", "texto"]])
    assert v[0][0] == "#REF!" and v[1][0] == "#DIV/0!" and v[2][0] == "#NAME?" and v[3][0] in ("#ERR!", "#NAME?") and v[4][0] == "#VALUE!"


def test_ciclo_indirecto():
    v = _vals([["=B1", "=A1"]])
    assert v[0] == ["#REF!", "#REF!"]


def test_validacion_rechaza():
    k = sh.Sheet()
    for bad in ({"columns": 0, "rows": [[]]}, {"columns": 2, "rows": [[1, 2, 3]]}, {"columns": 2, "rows": [[{"x": 1}]]}, {"columns": 27, "rows": [[]]}):
        with pytest.raises(ValueError):
            k.validate(bad)


def test_ciclo_completo_del_tipo(st):
    a = st.create("sheet", "Gastos", template="presupuesto")                              # crear
    assert a["type"] == "sheet" and a["content"]["rows"][4][1] == "=SUM(B2:B4)"
    b = st.patch(a["id"], 1, [{"op": "set", "path": "/rows/1/1", "value": 900}], actor="user")   # editar a mano
    c = st.patch(a["id"], b["revision"], [{"op": "cell_set", "ref": "C5", "value": "=B5*1.21"},  # cambio del agente
                                          {"op": "range_fill", "range": "A7:B7", "value": 1}])
    vals = json.loads(st.export(a["id"], "json")[0])["values"]
    assert vals[4][1] == 1260 and vals[4][2] == pytest.approx(1524.6) and vals[6][:2] == [1, 1]
    st.restore(a["id"], b["revision"]) if hasattr(st, "restore") else None                 # deshacer (versión)
    d = st.get(a["id"])
    assert len(d["content"]["rows"]) == 5 and d["revision"] > c["revision"]
    data, mime, name = st.export(a["id"], "xlsx")                                          # exportar y reabrir
    from openpyxl import load_workbook
    ws = load_workbook(io.BytesIO(data)).active
    assert name.endswith(".xlsx") and ws["B5"].value == "=SUM(B2:B4)" and ws["B2"].value == 900
    csv = st.export(a["id"], "csv")[0].decode()
    assert "Total,1260" in csv


def test_csv_sin_inyeccion(st):
    a = st.create("sheet", "x", {"columns": 1, "rows": [["@cmd"], ["=1+1"]]})
    assert st.export(a["id"], "csv")[0].decode().splitlines() == ["'@cmd", "2"]


def test_cell_set_fuera_de_rango(st):
    a = st.create("sheet", "x", template="vacia")
    with pytest.raises(ValueError):
        st.patch(a["id"], 1, [{"op": "cell_set", "ref": "Z1", "value": 1}])
    with pytest.raises(ValueError):
        st.patch(a["id"], 1, [{"op": "cell_set", "ref": "1A", "value": 1}])
