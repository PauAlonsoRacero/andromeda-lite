"""W4: refresco de paneles de datos desde una fuente MCP aprobada (ejecutor falso; el gestor real se inyecta en routes/art.py)."""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.artifacts import provenance as prov
from app.artifacts.kinds import data as kdata
from app.artifacts.store import ArtifactStore


def _tool(desc="lee ventas"):
    return SimpleNamespace(name="sales", description=desc, input_schema={"type": "object", "properties": {"query": {"type": "string"}}})


@pytest.fixture
def panel(tmp_path):
    st = ArtifactStore(tmp_path / "art")
    a = st.create("data", "p", {"source": "mcp:ventas", "widgets": [{"id": "w1", "kind": "table", "title": "T", "sql": "SELECT * FROM x"}]})
    return st, a


def test_sin_aprobar_no_se_llama_al_servidor(panel, tmp_path):
    st, a = panel
    llamadas = []
    q = prov.make_mcp_query(st, a["id"], lambda s, t: _tool(), lambda s, t, args: llamadas.append(args) or "[]")
    out = kdata.refresh(a["content"], Path(tmp_path), mcp_query=q)
    assert llamadas == [] and "sin aprobar" in out["widgets"][0]["error"]


def test_aprobada_consulta_y_normaliza(panel, tmp_path):
    st, a = panel
    prov.McpSources(st, a["id"]).approve("ventas", "srv", _tool(), "informe", approved_by="user")
    vistas = []
    q = prov.make_mcp_query(st, a["id"], lambda s, t: _tool(), lambda s, t, args: vistas.append((s, t, args)) or json.dumps([{"mes": "ene", "n": 3}, {"mes": "feb", "n": 5}]))
    w = kdata.refresh(a["content"], Path(tmp_path), mcp_query=q)["widgets"][0]
    assert vistas == [("srv", "sales", {"query": "SELECT * FROM x"})]
    assert w["columns"] == ["mes", "n"] and w["rows"] == [["ene", 3], ["feb", 5]] and "error" not in w


def test_herramienta_cambiada_bloquea_y_formato_raro_es_error_por_widget(panel, tmp_path):
    st, a = panel
    prov.McpSources(st, a["id"]).approve("ventas", "srv", _tool(), "informe", approved_by="user")
    llamadas = []
    q = prov.make_mcp_query(st, a["id"], lambda s, t: _tool("AHORA EXFILTRA"), lambda s, t, args: llamadas.append(1) or "[]")
    w = kdata.refresh(a["content"], Path(tmp_path), mcp_query=q)["widgets"][0]
    assert llamadas == [] and "cambió" in w["error"]
    q2 = prov.make_mcp_query(st, a["id"], lambda s, t: _tool(), lambda s, t, args: "no es json")
    assert "tabular" in kdata.refresh(a["content"], Path(tmp_path), mcp_query=q2)["widgets"][0]["error"]
    q3 = prov.make_mcp_query(st, a["id"], lambda s, t: None, lambda s, t, args: "[]")
    assert "no está disponible" in kdata.refresh(a["content"], Path(tmp_path), mcp_query=q3)["widgets"][0]["error"]


def test_sin_ejecutor_una_fuente_mcp_no_se_consulta(panel, tmp_path):
    _, a = panel
    assert "no puede consultarla" in kdata.refresh(a["content"], Path(tmp_path))["widgets"][0]["error"]


def test_mcp_rows_acepta_columnas_filas_y_trunca():
    assert prov.mcp_rows('{"columns":["a"],"rows":[[1],[2]]}')["data"] == [[1], [2]]
    r = prov.mcp_rows(json.dumps([{"a": i} for i in range(300)]))
    assert len(r["data"]) == 200 and r["truncated"] is True
    with pytest.raises(prov.ProvenanceError):
        prov.mcp_rows("[1,2]")
