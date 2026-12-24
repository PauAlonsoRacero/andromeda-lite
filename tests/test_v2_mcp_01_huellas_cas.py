"""V2-MCP-01 — huella sobre el canónico íntegro (la vista truncada no es de confianza), almacén dañado ≠ primera vez,
y aprobación por compare-and-set (huella mostrada + huella actual)."""
import asyncio
import json

import pytest

from app.mcp.fingerprint import FingerprintError, FingerprintStore, MAX_CANON, MAX_TEXT, diff_text, fingerprint
from app.mcp.protocol import MCPResult, MCPTool

S = "global/srv"


def T(name="t", desc="d", schema=None):
    return MCPTool(name=name, description=desc, input_schema=schema if schema is not None else {"type": "object"}, server_id="srv")


def grande(extra="a"):
    return {"type": "object", "properties": {f"p{i}": {"type": "string", "description": extra * 20} for i in range(600)}}


def test_esquema_largo_cambiando_solo_la_cola_cambia_la_huella_y_no_rompe_la_vista(tmp_path):
    st = FingerprintStore(tmp_path)
    a, b = grande("a"), grande("a")
    b["properties"]["p599"]["description"] = "CAMBIADO"                     # el cambio cae FUERA de la vista truncada (8000)
    assert len(json.dumps(a)) > MAX_TEXT
    st.check(S, [T(schema=a)])
    r = st.check(S, [T(schema=b)])
    assert r["blocked"]["t"]["kind"] == "changed"                           # la huella sí ve la cola
    p = st.pending(S)["t"]                                                  # y la vista truncada no revienta (antes: JSONDecodeError)
    assert p["fp"] == fingerprint("t", "d", b) and isinstance(p["diff"], str)
    assert diff_text({"schema": '{"a": "truncad', "description": ""}, {"schema": "{}", "description": ""})   # no lanza


def test_aprobar_exige_la_huella_mostrada(tmp_path):
    st = FingerprintStore(tmp_path)
    st.check(S, [T(desc="v1")])
    st.check(S, [T(desc="v2")])
    mostrada = st.pending(S)["t"]["fp"]
    st.check(S, [T(desc="v3")])                                             # cambia entre la vista previa y la aprobación
    assert st.approve(S, "t", expected_fp=mostrada) is False
    assert "t" in st.pending(S)
    assert st.approve(S, "t", expected_fp=st.pending(S)["t"]["fp"]) is True
    assert st.pending(S) == {}


def test_aprobar_exige_que_la_definicion_viva_coincida(tmp_path):
    st = FingerprintStore(tmp_path)
    st.check(S, [T(desc="v1")])
    st.check(S, [T(desc="v2")])
    vivo_otro = FingerprintStore.entry_fp(T(desc="v9"))
    assert st.approve(S, "t", current_fp=vivo_otro) is False
    assert st.approve(S, "t", current_fp=FingerprintStore.entry_fp(T(desc="v2"))) is True


def test_almacen_danado_no_aprueba_ni_se_sobrescribe(tmp_path):
    st = FingerprintStore(tmp_path)
    st.check(S, [T(desc="v1")])
    st.check(S, [T(desc="v2")])
    (tmp_path / "mcp_fingerprints.json").write_text("{roto", encoding="utf-8")
    assert st.approve(S, "t") is False
    assert (tmp_path / "mcp_fingerprints.json").read_text(encoding="utf-8") == "{roto"
    with pytest.raises(FingerprintError):
        st.check(S, [T()])


def test_error_al_guardar_no_abre_confianza(tmp_path, monkeypatch):
    st = FingerprintStore(tmp_path)
    st.check(S, [T(desc="v1")])
    st.check(S, [T(desc="v2")])

    def falla(d):
        raise OSError("disco lleno")
    monkeypatch.setattr(st, "_save", falla)
    assert st.approve(S, "t") is False
    monkeypatch.undo()
    assert "t" in FingerprintStore(tmp_path).pending(S)                      # sigue pendiente


def test_definicion_por_encima_del_tope_no_es_verificable_ni_aprobable(tmp_path):
    st = FingerprintStore(tmp_path)
    enorme = T(desc="x" * (MAX_CANON + 1))
    r = st.check(S, [T("ok"), enorme.__class__("enorme", "y" * (MAX_CANON + 1), {}, "srv")])
    assert r["blocked"]["enorme"]["kind"] == "oversize" and "ok" not in r["blocked"]
    assert st.approve(S, "enorme") is False and "enorme" in st.pending(S)


def test_pending_sin_fp_antiguo_y_forma_rara_no_revienta(tmp_path):
    (tmp_path / "mcp_fingerprints.json").write_text(json.dumps({S: {"approved": {}, "pending": {"t": {"kind": "new", "schema": "{trunc"}}}}))
    st = FingerprintStore(tmp_path)
    assert st.pending(S)["t"]["fp"] == "" and st.approve(S, "t") is False


# ── manager + ruta ──────────────────────────────────────────────────────────
def _manager(tmp_path, monkeypatch, tools):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    import app.mcp.manager as mm

    class C:
        connected, last_error = True, ""
        fuente = list(tools)

        def __init__(self, server_id="", command=None, env=None):
            self.server_id = server_id
            self.tools = list(C.fuente)

        async def connect(self):
            return True
    monkeypatch.setattr(mm, "MCPStdioClient", C)
    m = mm.MCPManager()
    asyncio.run(m._connect_server("srv", {"command": ["x"]}))
    m._rebuild_tools()
    return m, mm, C


def test_manager_approve_change_cas(tmp_path, monkeypatch):
    m, mm, C = _manager(tmp_path, monkeypatch, [T("t", "v1")])
    C.fuente[:] = [T("t", "v2")]
    asyncio.run(m._connect_server("srv", {"command": ["x"]}))               # reconexión: v2 queda pendiente
    assert "t" in m.blocked["srv"]
    pend = m.fingerprints().pending(S)["t"]["fp"]
    assert m.approve_change("srv", "t", "0" * 64) is False and "t" in m.blocked["srv"]      # no es la huella mostrada
    m._clients["srv"].tools = [T("t", "otra")]                               # la definición viva cambió tras la vista previa
    assert m.approve_change("srv", "t", pend) is False
    m._clients["srv"].tools = [T("t", "v2")]
    assert m.approve_change("srv", "t", pend) is True and "t" not in m.blocked["srv"]


def test_ruta_approve_acepta_fp_y_rechaza_tipo_malo(tmp_path, monkeypatch, shared_client):
    m, mm, C = _manager(tmp_path, monkeypatch, [T("t", "v1")])
    C.fuente[:] = [T("t", "v2")]
    asyncio.run(m._connect_server("srv", {"command": ["x"]}))
    pend = m.fingerprints().pending(S)["t"]["fp"]
    app = shared_client.app
    previo = getattr(app.state, "mcp_manager", None)
    app.state.mcp_manager = m
    try:
        assert shared_client.post("/api/mcp/changes/approve", json={"server": "srv", "tool": "t", "fp": 5}).status_code == 400
        assert shared_client.post("/api/mcp/changes/approve", json={"server": "srv", "tool": "t", "fp": "x" * 64}).status_code == 404
        assert shared_client.post("/api/mcp/changes/approve", json={"server": "srv", "tool": "t", "fp": pend}).status_code == 200
        assert shared_client.get("/api/mcp/changes").json()["servers"].get("srv", {}) == {}
    finally:
        app.state.mcp_manager = previo
