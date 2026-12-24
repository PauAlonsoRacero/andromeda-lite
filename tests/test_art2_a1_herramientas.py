"""A1 (ART2-004/022/031): esquemas de herramientas generados del registro + paridad frontend/backend, perfil de capacidades y refresh no bloqueante."""
import re
import threading
import time
from pathlib import Path

import pytest

from app.artifacts import capabilities as caps
from app.artifacts import kinds
from app.artifacts import tools as T
from app.artifacts.store import ArtifactStore

RAIZ = Path(__file__).resolve().parents[1]
REG = (RAIZ / "frontend" / "src" / "artifacts" / "registry.js").read_text(encoding="utf-8")
# Diferencias DOCUMENTADAS entre los botones del frontend y lo que exporta el backend: «json» es el modelo (API/automatización), no un botón.
BACK_ONLY_FORMATS = {"json", "html", "zip"}      # zip: paquete del artefacto (otro agente), sin botón propio


def _front() -> dict:
    out = {}
    for m in re.finditer(r"\{ id: '(\w+)'.*?formats: \[([^\]]*)\], templates: \[([^\]]*)\]", REG, re.S):
        out[m.group(1)] = {"formats": set(re.findall(r"'([\w@-]+)'", m.group(2))), "templates": set(re.findall(r"'([\w@-]+)'", m.group(3)))}
    return out


def test_paridad_frontend_backend_formatos_y_plantillas():
    front, back = _front(), {k.name: k for k in kinds.all_kinds()}
    assert set(front) <= set(back), "el frontend ofrece un tipo que el backend no tiene"
    for tid, f in front.items():
        assert f["formats"] <= set(back[tid].formats), f"{tid}: botón de exportar sin formato en el backend"
        assert set(back[tid].formats) - f["formats"] <= BACK_ONLY_FORMATS, f"{tid}: el backend exporta formatos que el frontend no conoce y no están documentados"
        assert f["templates"] <= set(back[tid].templates), f"{tid}: plantilla del frontend inexistente en el backend"
    assert "sheet" in front and {"xlsx", "csv"} <= front["sheet"]["formats"]


def test_descripciones_y_esquemas_salen_del_registro():
    ks = kinds.all_kinds()
    cd, pd, ed = T.create_description(), T.patch_description(), T.export_description()
    cp, ep = T.create_params(), T.export_params()
    assert set(cp["properties"]["type"]["enum"]) == {k.name for k in ks} and "sheet" in cp["properties"]["type"]["enum"]
    assert set(ep["properties"]["format"]["enum"]) >= {"xlsx", "csv", "json", "docx", "pptx"}
    for k in ks:
        assert k.name in cd and k.name in ed
        for f in k.formats:
            assert f in ed
    assert "cell_set" in pd and "range_fill" in pd and "move_slide" in pd and "edit_element" in pd
    assert cd.split(". ")[0].count(",") >= len(ks) - 1, "la primera frase (la que ve un modelo pequeño) lista todos los tipos"


def test_un_tipo_nuevo_aparece_en_las_tres_herramientas_sin_editar_textos():
    class Nuevo(kinds.Kind):
        name, label, formats = "zzz_nuevo", "Nuevo", ("zzzfmt",)
        templates = {"uno": {"a": 1}}
        ops_doc = "zzz_op {x}"

        def validate(self, content):
            return content

    kinds.register(Nuevo())
    try:
        assert "zzz_nuevo" in T.create_description() and "uno" in T.create_description()
        assert "zzz_nuevo" in T.create_params()["properties"]["type"]["enum"]
        assert "zzz_op {x}" in T.patch_description()
        assert "zzzfmt" in T.export_description() and "zzzfmt" in T.export_params()["properties"]["format"]["enum"]
    finally:
        kinds._REG.pop("zzz_nuevo", None)             # noqa: SLF001


def test_modelo_falso_crea_una_hoja_y_fija_una_celda(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    from app.agent.tools import ToolContext, ToolRegistry
    from app.core.workspace import Workspace
    reg = ToolRegistry()
    T.register_artifact_tools(reg)
    (tmp_path / "ws").mkdir()
    ctx = ToolContext(workspace=Workspace(root=tmp_path / "ws"), extra={})
    enum = reg.get("artifact_create").parameters["properties"]["type"]["enum"]
    assert "sheet" in enum                                       # el «modelo» solo puede elegir lo que el esquema dice
    out = reg.get("artifact_create").handler(ctx, {"type": "sheet", "title": "Gastos", "template": "vacia"})
    aid = out.split("id=")[1].split()[0]
    assert "Parche aplicado" in reg.get("artifact_patch").handler(ctx, {"id": aid, "base_revision": 1, "ops": [{"op": "cell_set", "ref": "B2", "value": 42}]})
    assert ArtifactStore(tmp_path / "datos" / "artifacts").get(aid)["content"]["rows"][1][1] == 42
    assert "Exportado" in reg.get("artifact_export").handler(ctx, {"id": aid, "format": "csv", "path": "g.csv"})
    output, = [o for o in ctx.extra["outputs"] if o.get("path")]          # la hoja del estudio y su archivo exportado tienen tarjeta propia
    assert output["path"] == "g.csv" and output["format"] == "csv"
    assert output["size"] == (tmp_path / "ws" / "g.csv").stat().st_size


# ── ART2-022 ──
def test_perfil_documento_sin_run_command_y_panel_de_datos_solo_lee():
    todas = {"read_file", "write_file", "edit_file", "run_command", "run_analysis", "web_search", "memory_write", "delete", "move",
             "artifact_read", "artifact_patch", "artifact_export", "artifact_check", "artifact_templates", "query_data", "list_dir", "find_files", "search_files"}
    doc = caps.tool_set("docs", todas)
    assert "run_command" not in doc and "web_search" not in doc and "write_file" not in doc and "artifact_patch" in doc
    dat = caps.tool_set("data", todas)
    escrituras = {"write_file", "edit_file", "delete", "move", "run_command", "run_analysis", "web_search", "memory_write", "artifact_export"}
    assert not (dat & escrituras) and "query_data" in dat and caps.profile_for("data").files == "read"
    for k in ("docs", "slides", "sheet", "design", "whiteboard", "page", "data", "desconocido"):
        p = caps.profile_for(k)
        assert p.network is False and p.exec is False and not (p.tools & {"run_command", "run_analysis", "web_search", "web_fetch"})


def test_ampliar_exige_aprobacion_exacta_y_solo_intersecta():
    disp = {"read_file", "run_command", "artifact_read"}
    assert "run_command" not in caps.tool_set("docs", disp)
    assert "run_command" in caps.tool_set("docs", disp, grants=["run_command"])
    for mal in (["*"], ["run_*"], ["run_command, read_file"], [None], ["Run_Command"]):
        with pytest.raises(caps.GrantError):
            caps.tool_set("docs", disp, grants=mal)
    assert caps.restrict({"read_file", "run_command"}, "docs", disp) == {"read_file"}          # pedir más no concede más
    assert caps.check("docs", "run_command") [0] is False


def test_el_tipo_sale_del_almacen(tmp_path):
    st = ArtifactStore(tmp_path / "a")
    a = st.create("data", "d", None)
    assert caps.profile_for_artifact(st, a["id"]).kind == "data"


# ── ART2-031 ──
@pytest.fixture
def client(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "ws"))
    (tmp_path / "ws").mkdir()
    from app import create_app
    app = create_app()
    with TestClient(app, base_url="http://127.0.0.1:8771", headers={"X-Andromeda-Token": app.state.session_token, "Origin": "http://127.0.0.1:8771"}) as c:
        yield c


def _panel(c, n=12):
    ws = [{"id": f"w{i}", "kind": "table", "title": f"W{i}", "sql": "SELECT 1"} for i in range(n)]
    return c.post("/api/art", json={"type": "data", "title": "P", "content": {"source": "v.csv", "widgets": ws}}).json()["id"]


def _fake(monkeypatch, delay=0.15):
    def fake(root, source, sql, sheet=None, timeout=10.0):
        time.sleep(delay)
        return {"columns": ["a"], "data": [[1]], "truncated": False}
    monkeypatch.setattr("app.agent.data_sql.run_query", fake)


def test_refresh_no_bloquea_otras_rutas_y_guarda_atomico(client, monkeypatch):
    _fake(monkeypatch)
    aid = _panel(client, 8)
    res = {}
    t = threading.Thread(target=lambda: res.update(r=client.post(f"/api/art/{aid}/refresh")))
    t0 = time.time()
    t.start()
    time.sleep(0.3)
    lat = []
    while t.is_alive() and time.time() - t0 < 5:
        s = time.time()
        assert client.get("/api/art/types").status_code == 200
        lat.append(time.time() - s)
        st = client.get(f"/api/art/{aid}/refresh/status").json()
        time.sleep(0.05)
    t.join()
    assert lat and max(lat) < 0.5, f"otras rutas tardaron {max(lat):.2f}s mientras se actualizaba"
    assert st["state"] in ("running", "done") and res["r"].status_code == 200 and len(res["r"].json()["widgets"]) == 8
    assert client.get(f"/api/art/{aid}/data").json()["widgets"][0]["rows"] == [[1]]
    assert client.get(f"/api/art/{aid}/refresh/status").json()["state"] == "done"
    print(f"REFRESH 8 widgets x 0.15s: {len(lat)} peticiones concurrentes, max {max(lat) * 1000:.0f} ms")


def test_refresh_se_cancela_sin_escribir_parcial(client, monkeypatch):
    _fake(monkeypatch, 0.2)
    aid = _panel(client, 12)
    res = {}
    t = threading.Thread(target=lambda: res.update(r=client.post(f"/api/art/{aid}/refresh")))
    t.start()
    time.sleep(0.5)
    assert client.post(f"/api/art/{aid}/refresh").status_code == 409            # ya hay uno en marcha
    assert client.post(f"/api/art/{aid}/refresh/cancel").json() == {"cancelled": True}
    t.join(timeout=10)
    assert res["r"].status_code == 409 and res["r"].json()["cancelled"] is True and res["r"].json()["done"] < 12
    assert client.get(f"/api/art/{aid}/data").json() == {"updated_at": None, "widgets": []}
    assert client.get(f"/api/art/{aid}/refresh/status").json()["state"] == "cancelled"
    assert client.post(f"/api/art/{aid}/refresh").status_code == 200            # y se puede volver a lanzar


def test_rutas_nuevas_papelera_proyecto_capacidades(client):
    a = client.post("/api/art", json={"type": "docs", "title": "x", "project_id": "pp"}).json()["id"]
    assert [x["id"] for x in client.get("/api/art?project_id=pp").json()["artifacts"]] == [a]
    assert client.get(f"/api/art/{a}/capabilities").json()["exec"] is False
    assert client.post(f"/api/art/{a}/delete").status_code == 200
    assert client.get("/api/art/trash").json()["trash"][0]["id"] == a
    assert client.post(f"/api/art/trash/{a}/restore").json()["restored"] is True
    assert client.post(f"/api/art/{a}/project", json={"project_id": None}).status_code == 200
    assert client.post(f"/api/art/{a}/purge").json()["count"] == 1
    assert client.get(f"/api/art/{a}").status_code == 404
    import base64
    b = client.post("/api/art", json={"type": "docs", "title": "y"}).json()["id"]
    assert client.put(f"/api/art/{b}/assets/f.pdf", json={"data": base64.b64encode(b"%PDF-1.4").decode()}).status_code == 200
    r = client.get(f"/api/art/{b}/assets/f.pdf")
    assert r.status_code == 200 and r.headers["content-disposition"].startswith("attachment")
    assert client.put(f"/api/art/{b}/assets/x.svg", json={"data": base64.b64encode(b"<svg xmlns='http://www.w3.org/2000/svg'><script/></svg>").decode()}).status_code == 400


def test_cell_set_local_nested_value():
    sheet = kinds.get("sheet")
    content = sheet.template("blank")
    nested = {"op": "cell_set", "path": "/widgets/0/cell_set", "value": {"ref": "A1", "value": "Marte"}}
    canonical = {"op": "cell_set", "ref": "A1", "value": "Marte"}
    assert sheet.expand_ops(content, [nested]) == sheet.expand_ops(content, [canonical])
    with pytest.raises(ValueError):
        sheet.expand_ops(content, [{**nested, "path": "/rows/2/0"}])
    with pytest.raises(ValueError):
        sheet.expand_ops(content, [{"op": "cell_set", "ref": "A1"}])
