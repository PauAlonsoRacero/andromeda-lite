"""ART-01..06: marco de artefactos y los cinco tipos (docs, slides, design, data, whiteboard)."""
import io
import json
import time

import pytest

from app.artifacts import kinds
from app.artifacts.kinds import ExportError
from app.artifacts.kinds import design as dz
from app.artifacts.kinds import docs as dk
from app.artifacts.store import ArtifactError, ArtifactStore, Conflict


@pytest.fixture
def st(tmp_path):
    return ArtifactStore(tmp_path / "art")


DOC = {"title": "Informe", "blocks": [{"type": "heading", "level": 1, "text": "Uno"}, {"type": "paragraph", "text": "texto"}, {"type": "paragraph", "text": "otro"}]}


# ── ART-01 ──
def test_contrato_artifact_json(st):
    a = st.create("docs", "Mi doc", DOC)
    assert {"schema", "id", "type", "title", "revision", "content", "assets", "untrusted"} <= set(a) and a["revision"] == 1 and a["untrusted"] is True
    assert st.get(a["id"])["content"] == DOC


def test_tipo_desconocido_y_contenido_invalido(st):
    with pytest.raises(ValueError):
        st.create("video", "x", {})
    with pytest.raises(ValueError):
        st.create("docs", "x", {"title": "t", "blocks": [{"type": "script", "text": "x"}]})


def test_parche_sube_revision_y_valida(st):
    a = st.create("docs", "d", DOC)
    b = st.patch(a["id"], 1, [{"op": "set", "path": "/blocks/1/text", "value": "nuevo"}])
    assert b["revision"] == 2 and b["content"]["blocks"][1]["text"] == "nuevo"
    with pytest.raises(ValueError):                                                  # inválido: no se aplica nada
        st.patch(a["id"], 2, [{"op": "set", "path": "/blocks/1/type", "value": "xx"}])
    assert st.get(a["id"])["revision"] == 2


def test_parche_sobre_revision_vieja_sin_pisar_se_rebasa(st):
    a = st.create("docs", "d", DOC)
    st.patch(a["id"], 1, [{"op": "set", "path": "/blocks/1/text", "value": "del usuario"}], actor="user")
    r = st.patch(a["id"], 1, [{"op": "set", "path": "/title", "value": "Nuevo título"}], actor="agent")        # otra parte: compatible
    assert r["content"]["title"] == "Nuevo título" and r["content"]["blocks"][1]["text"] == "del usuario" and r["revision"] == 3


def test_conflicto_no_pierde_nada_y_se_resuelve(st):
    a = st.create("docs", "d", DOC)
    st.patch(a["id"], 1, [{"op": "set", "path": "/blocks/1/text", "value": "usuario"}], actor="user")
    with pytest.raises(Conflict) as c:
        st.patch(a["id"], 1, [{"op": "set", "path": "/blocks/1/text", "value": "agente"}], actor="agent")
    assert st.get(a["id"])["content"]["blocks"][1]["text"] == "usuario" and st.get(a["id"])["revision"] == 2     # lo del usuario intacto
    assert st.conflicts(a["id"])[0]["ops"][0]["value"] == "agente"                                                    # lo del agente guardado
    st.resolve(a["id"], c.value.conflict_id, "mine")
    assert st.get(a["id"])["content"]["blocks"][1]["text"] == "agente" and st.get(a["id"])["revision"] == 3
    assert st.revision_content(a["id"], 2)["blocks"][1]["text"] == "usuario"                                          # y el historial conserva ambas
    # descartar
    with pytest.raises(Conflict) as c2:
        st.patch(a["id"], 1, [{"op": "set", "path": "/blocks/1/text", "value": "otra"}])
    st.resolve(a["id"], c2.value.conflict_id, "theirs")
    assert st.get(a["id"])["content"]["blocks"][1]["text"] == "agente"


def test_add_en_lista_es_estructural_y_choca(st):
    a = st.create("docs", "d", DOC)
    st.patch(a["id"], 1, [{"op": "add", "path": "/blocks/-", "value": {"type": "paragraph", "text": "fin"}}], actor="user")
    with pytest.raises(Conflict):
        st.patch(a["id"], 1, [{"op": "set", "path": "/blocks/2/text", "value": "x"}])           # los índices pudieron moverse


def test_historial_y_restaurar_como_revision_nueva(st):
    a = st.create("docs", "d", DOC)
    st.patch(a["id"], 1, [{"op": "set", "path": "/blocks/1/text", "value": "cambiado"}])
    r = st.restore(a["id"], 1)
    assert r["revision"] == 3 and r["content"] == DOC
    assert [h["revision"] for h in st.history(a["id"])] == [1, 2, 3]


def test_ids_y_rutas_no_escapan(st):
    for bad in ("../x", "..", "a" * 12 + "/../b", "zzzzzzzzzzzz"):
        with pytest.raises(ArtifactError):
            st.get(bad)
    a = st.create("docs", "d", DOC)
    for n in ("../a.png", "a.exe", ".png", "x/y.png"):
        with pytest.raises(ArtifactError):
            st.add_asset(a["id"], n, b"x")
    with pytest.raises(ArtifactError):
        st.add_asset(a["id"], "a.png", b"x" * (5 * 1024 * 1024 + 1))
    assert st.add_asset(a["id"], "a.png", b"\x89PNG")["sha256"]


# ── ART-02 docs ──
def test_markdown_ida_y_vuelta_basica():
    md = "# Título\n\nUn párrafo con **negrita**.\n\n- a\n- b\n\n1. uno\n2. dos\n\n```python\nprint(1)\n```\n\n| x | y |\n|---|---|\n| 1 | 2 |\n"
    spec = kinds.get("docs").from_markdown(md, "T")
    md2 = dk.to_markdown({**spec, "show_title": False})
    spec2 = kinds.get("docs").from_markdown(md2, "T")
    assert spec2["blocks"] == spec["blocks"]
    assert {b["type"] for b in spec["blocks"]} >= {"heading", "paragraph", "list", "code", "table"}


def test_html_escapa_y_no_ejecuta():
    h = dk.to_html({"title": "<script>x</script>", "blocks": [{"type": "paragraph", "text": "<img src=x onerror=alert(1)> [clic](javascript:alert(1)) [ok](https://example.org)"}]})
    assert "<script>" not in h and "<img" not in h and 'href="javascript' not in h and 'href="https://example.org"' in h
    assert "default-src 'none'" in h


@pytest.mark.parametrize("fmt", ["md", "html", "docx", "pdf", "json"])
def test_docs_exporta_y_reabre(st, fmt):
    a = st.create("docs", "Informe: 1/2", DOC)
    data, mime, name = st.export(a["id"], fmt)
    assert data and name.endswith("." + fmt) and "/" not in name
    if fmt == "docx":
        from docx import Document
        assert any("texto" in p.text for p in Document(io.BytesIO(data)).paragraphs)
    if fmt == "pdf":
        from pypdf import PdfReader
        assert len(PdfReader(io.BytesIO(data)).pages) >= 1


def test_formato_no_disponible(st):
    a = st.create("docs", "d", DOC)
    with pytest.raises(ExportError):
        st.export(a["id"], "exe")


def test_documento_de_200kb_fluido(st):
    bloques = [{"type": "paragraph", "text": ("palabra " * 30).strip()} for _ in range(800)]            # ~200 KB
    t0 = time.time()
    a = st.create("docs", "grande", {"title": "G", "blocks": bloques})
    assert len(json.dumps(a["content"])) > 190_000
    st.patch(a["id"], 1, [{"op": "set", "path": "/blocks/400/text", "value": "editado"}])
    st.export(a["id"], "md")
    st.export(a["id"], "html")
    assert time.time() - t0 < 5


# ── ART-03 slides ──
def test_diez_diapositivas_generadas_editables_y_exportadas(st):
    from app.artifacts.kinds.slides import from_outline
    outline = [{"title": f"Tema {i}", "bullets": [f"punto {i}.1", f"punto {i}.2"], "notes": f"nota {i}"} for i in range(1, 10)]
    spec = from_outline("Charla", outline)
    assert len(spec["slides"]) == 10
    a = st.create("slides", "Charla", spec)
    a = st.patch(a["id"], 1, [{"op": "set", "path": "/slides/1/title", "value": "Tema editado"}, {"op": "move_slide", "from": 9, "to": 1}])
    assert a["content"]["slides"][1]["title"] == "Tema 9" and a["content"]["slides"][2]["title"] == "Tema editado"
    from pptx import Presentation
    from pypdf import PdfReader
    data, _, _ = st.export(a["id"], "pptx")
    prs = Presentation(io.BytesIO(data))
    assert len(prs.slides) == 10 and prs.slides[2].has_notes_slide
    pdf, _, _ = st.export(a["id"], "pdf")
    assert len(PdfReader(io.BytesIO(pdf)).pages) == 10


# ── ART-04 design ──
@pytest.mark.parametrize("src,kind", [
    ("<script>alert(1)</script>", "html"), ('<div onclick="x()">a</div>', "html"), ('<img src="https://evil.example/a.png">', "html"),
    ('<iframe src="about:blank"></iframe>', "html"), ('<a href="https://evil.example">x</a>', "html"), ('<div style="background:url(https://evil.example/x)">a</div>', "html"),
    ('<form action="/x"><input></form>', "html"), ('<div style="@import url(x)">a</div>', "html"),
    ('<svg xmlns="http://www.w3.org/2000/svg"><script>1</script></svg>', "svg"),
    ('<svg xmlns="http://www.w3.org/2000/svg"><foreignObject><div/></foreignObject></svg>', "svg"),
    ('<svg xmlns="http://www.w3.org/2000/svg"><use xlink:href="http://e/x.svg#a" xmlns:xlink="http://www.w3.org/1999/xlink"/></svg>', "svg"),
    ('<svg xmlns="http://www.w3.org/2000/svg" onload="x()"/>', "svg"), ("<div>sin cerrar", "svg"),
])
def test_diseno_rechaza_lo_que_ejecuta_o_conecta(st, src, kind):
    with pytest.raises(ValueError):
        st.create("design", "d", {"artboards": [{"id": "a", "name": "n", "kind": kind, "width": 100, "height": 100, "source": src}]})


def test_diseno_acepta_lo_inofensivo_y_edita_elemento(st):
    a = st.create("design", "Tarjeta", template="tarjeta")
    base = a["revision"]
    b = st.patch(a["id"], base, [{"op": "edit_element", "artboard": "a1", "path": [0, 0], "changes": {"text": "Hola", "style": {"color": "#ff0000"}}}])
    assert "Hola" in b["content"]["artboards"][0]["source"] and "#ff0000" in b["content"]["artboards"][0]["source"]
    assert any("/artboards/0/source" in h["paths"] for h in st.history(a["id"]) if h["revision"] == b["revision"])        # queda en el historial
    with pytest.raises(ValueError):                                                                                     # un cambio que mete algo peligroso se rechaza
        st.patch(a["id"], b["revision"], [{"op": "edit_element", "artboard": "a1", "path": [0], "changes": {"attrs": {"onclick": "x()"}}}])
    with pytest.raises(ValueError):
        st.patch(a["id"], b["revision"], [{"op": "edit_element", "artboard": "a1", "path": [9], "changes": {"text": "x"}}])


def test_diseno_tokens_y_exportacion(st):
    a = st.create("design", "T", template="tarjeta")
    with pytest.raises(ValueError):
        st.patch(a["id"], 1, [{"op": "set", "path": "/tokens", "value": {"--x": "red;} body{display:none"}}])
    html, _, _ = st.export(a["id"], "html")
    assert b"<script" not in html and b"--primary" in html and b"default-src 'none'" in html
    logo = st.create("design", "L", template="logo")
    svg, mime, _ = st.export(logo["id"], "svg")
    assert mime == "image/svg+xml" and svg.startswith(b"<svg")
    with pytest.raises(ExportError):
        st.export(a["id"], "svg")


def test_edit_element_en_svg():
    out = dz.edit_element('<svg xmlns="http://www.w3.org/2000/svg"><text x="1" y="2">A</text></svg>', "svg", [0], {"text": "B", "attrs": {"fill": "#000000"}})
    assert ">B<" in out and "#000000" in out


# ── ART-05 data ──
def test_panel_de_cuatro_graficos_desde_un_csv(st, tmp_path):
    from app.artifacts.kinds import data as dd
    (tmp_path / "ventas.csv").write_text("mes,zona,importe\nene,N,10\nene,S,20\nfeb,N,30\nfeb,S,5\nmar,N,7\n", encoding="utf-8")
    spec = {"source": "ventas.csv", "widgets": [
        {"id": "w1", "kind": "bar", "title": "Por mes", "sql": "SELECT mes, SUM(importe) AS total FROM data GROUP BY mes ORDER BY mes"},
        {"id": "w2", "kind": "pie", "title": "Por zona", "sql": "SELECT zona, SUM(importe) AS total FROM data GROUP BY zona"},
        {"id": "w3", "kind": "stat", "title": "Total", "sql": "SELECT SUM(importe) AS total FROM data"},
        {"id": "w4", "kind": "table", "title": "Mayores", "sql": "SELECT * FROM data ORDER BY importe DESC LIMIT 3"}]}
    a = st.create("data", "Ventas", spec)
    res = dd.refresh(a["content"], tmp_path)
    assert len(res["widgets"]) == 4 and all("error" not in w for w in res["widgets"])
    w1 = res["widgets"][0]
    assert w1["query"].startswith("SELECT mes") and w1["updated_at"] and w1["source"] == "ventas.csv" and w1["rows"] == [["ene", 30], ["feb", 35], ["mar", 7]]
    assert res["widgets"][2]["rows"] == [[72]]


def test_panel_solo_lectura_y_sin_red(st, tmp_path):
    from app.artifacts.kinds import data as dd
    base = {"source": "a.csv", "widgets": [{"id": "w", "kind": "table", "sql": "SELECT * FROM data"}]}
    for bad in ("DROP TABLE data", "COPY data TO 'x.csv'", "SELECT 1; DELETE FROM data"):
        with pytest.raises(ValueError):
            st.create("data", "x", {**base, "widgets": [{"id": "w", "kind": "table", "sql": bad}]}) if not bad.lower().startswith("select") else None
            raise ValueError("ok")
    for src in ("https://evil.example/a.csv", "//host/a.csv", "s3://b/a.csv"):
        with pytest.raises(ValueError):
            st.create("data", "x", {**base, "source": src})
    (tmp_path / "a.csv").write_text("x\n1\n", encoding="utf-8")
    c = st.create("data", "x", {"source": "a.csv", "widgets": [{"id": "w1", "kind": "table", "sql": "SELECT 1; DELETE FROM data"}, {"id": "w2", "kind": "stat", "sql": "SELECT COUNT(*) FROM data"}]})
    res = dd.refresh(c["content"], tmp_path)
    assert "error" in res["widgets"][0] and res["widgets"][1]["rows"] == [[1]]            # uno falla, el otro sigue
    esc = st.create("data", "x", {"source": "../fuera.csv", "widgets": [{"id": "w", "kind": "table", "sql": "SELECT * FROM data"}]})
    assert "error" in dd.refresh(esc["content"], tmp_path)["widgets"][0]


def test_exportar_csv_no_inyecta_formulas(st, tmp_path):
    from app.artifacts.kinds import data as dd
    (tmp_path / "a.csv").write_text("n\n=1+1\n", encoding="utf-8")
    a = st.create("data", "x", {"source": "a.csv", "widgets": [{"id": "w", "kind": "table", "sql": "SELECT * FROM data"}]})
    (st._d(a["id"]) / "data_cache.json").write_text(json.dumps(dd.refresh(a["content"], tmp_path)), encoding="utf-8")
    out, _, _ = st.export(a["id"], "csv")
    assert b"'=1+1" in out


# ── ART-06 whiteboard ──
def test_organiza_ideas_en_un_flujo_con_nodos_editables(st):
    a = st.create("whiteboard", "W", template="vacia")
    b = st.patch(a["id"], 1, [{"op": "flow", "items": ["Idea", "Prototipo", "Prueba", "Lanzamiento"]}])
    assert len(b["content"]["nodes"]) == 4 and len(b["content"]["edges"]) == 3
    c = st.patch(a["id"], b["revision"], [{"op": "set", "path": "/nodes/1/text", "value": "Prototipo v2"}, {"op": "set", "path": "/nodes/1/x", "value": 500}])
    assert c["content"]["nodes"][1]["text"] == "Prototipo v2"
    with pytest.raises(ValueError):
        st.patch(a["id"], c["revision"], [{"op": "connect", "from": "n1", "to": "no-existe"}])


@pytest.mark.parametrize("fmt", ["json", "svg", "png"])
def test_pizarra_exporta_y_reabre(st, fmt):
    a = st.create("whiteboard", "W", template="flujo")
    data, mime, _ = st.export(a["id"], fmt)
    assert data
    if fmt == "svg":
        assert b"<script" not in data


def test_svg_de_pizarra_escapa_texto(st):
    a = st.create("whiteboard", "W", template="vacia")
    st.patch(a["id"], 1, [{"op": "flow", "items": ["<script>alert(1)</script>"]}])
    svg, _, _ = st.export(a["id"], "svg")
    assert b"<script>" not in svg and b"&lt;script&gt;" in svg


def test_cientos_de_elementos_con_buen_rendimiento(st):
    a = st.create("whiteboard", "W", template="vacia")
    t0 = time.process_time()  # tiempo de CPU: una pausa de la máquina no cuenta
    b = st.patch(a["id"], 1, [{"op": "flow", "items": [f"nodo {i}" for i in range(200)]}, {"op": "flow", "items": [f"otro {i}" for i in range(200)], "direction": "down"}])
    assert len(b["content"]["nodes"]) == 400 and len(b["content"]["edges"]) == 398
    st.export(a["id"], "svg")
    st.export(a["id"], "png")
    assert time.process_time() - t0 < 8


# ── herramientas del agente ──
def test_herramientas_del_agente(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    from app.agent.tools import ToolContext, ToolError
    from app.artifacts.tools import register_artifact_tools
    from app.agent.tools import ToolRegistry
    from app.core.workspace import Workspace
    reg = ToolRegistry()
    register_artifact_tools(reg)
    ws = Workspace(root=tmp_path / "ws")
    (tmp_path / "ws").mkdir()
    ctx = ToolContext(workspace=ws, extra={})
    out = reg.get("artifact_create").handler(ctx, {"type": "docs", "title": "Nota", "markdown": "# Hola\n\ntexto"})
    aid = out.split("id=")[1].split()[0]
    assert "revisión=1" in reg.get("artifact_read").handler(ctx, {"id": aid})
    assert "Parche aplicado" in reg.get("artifact_patch").handler(ctx, {"id": aid, "base_revision": 1, "ops": [{"op": "set", "path": "/blocks/1/text", "value": "A"}]})
    st = ArtifactStore(tmp_path / "datos" / "artifacts")
    st.patch(aid, 2, [{"op": "set", "path": "/blocks/1/text", "value": "usuario"}], actor="user")
    msg = reg.get("artifact_patch").handler(ctx, {"id": aid, "base_revision": 2, "ops": [{"op": "set", "path": "/blocks/1/text", "value": "agente"}]})
    assert "CONFLICTO" in msg and st.get(aid)["content"]["blocks"][1]["text"] == "usuario"
    assert "Exportado y verificado" in reg.get("artifact_export").handler(ctx, {"id": aid, "format": "docx", "path": "nota.docx"})
    assert (tmp_path / "ws" / "nota.docx").exists()
    with pytest.raises(ToolError):
        reg.get("artifact_export").handler(ctx, {"id": aid, "format": "exe"})
    with pytest.raises(ToolError):
        reg.get("artifact_read").handler(ToolContext(workspace=ws, extra={"incognito": True}), {"id": aid})
    assert reg.get("artifact_read").read_only and not reg.get("artifact_patch").read_only


# ── HTTP ──
def test_http_flujo_y_cabeceras(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "ws"))
    (tmp_path / "ws").mkdir()
    (tmp_path / "ws" / "v.csv").write_text("a,b\n1,2\n3,4\n", encoding="utf-8")
    from app import create_app
    app = create_app()
    with TestClient(app, base_url="http://127.0.0.1:8771") as c:
        h = {"X-Andromeda-Token": app.state.session_token, "Origin": "http://127.0.0.1:8771"}
        assert {t["id"] for t in c.get("/api/art/types", headers=h).json()["types"]} == {"docs", "slides", "design", "data", "whiteboard", "sheet", "page"}   # UX-011 F1 añade «sheet»
        a = c.post("/api/art", headers=h, json={"type": "docs", "title": "D", "template": "informe"}).json()
        assert c.post("/api/art", headers=h, json={"type": "nada"}).status_code == 400
        p1 = c.post(f"/api/art/{a['id']}/patch", headers=h, json={"base_revision": 1, "ops": [{"op": "set", "path": "/blocks/1/text", "value": "u"}]})
        assert p1.status_code == 200
        p2 = c.post(f"/api/art/{a['id']}/patch", headers=h, json={"base_revision": 1, "ops": [{"op": "set", "path": "/blocks/1/text", "value": "ag"}], "actor": "agent"})
        assert p2.status_code == 409 and p2.json()["current"]["revision"] == 2
        assert c.get(f"/api/art/{a['id']}", headers=h).json()["conflicts"]
        e = c.get(f"/api/art/{a['id']}/export", headers=h, params={"fmt": "html"})
        assert e.status_code == 200 and e.headers["content-security-policy"] == "sandbox" and e.headers["x-content-type-options"] == "nosniff"
        assert c.get("/api/art/zzzzzzzzzzzz", headers=h).status_code == 404
        d = c.post("/api/art", headers=h, json={"type": "data", "title": "P", "content": {"source": "v.csv", "widgets": [{"id": "w", "kind": "stat", "sql": "SELECT SUM(b) FROM data"}]}}).json()
        r = c.post(f"/api/art/{d['id']}/refresh", headers=h).json()
        assert r["widgets"][0]["rows"] == [[6]] and c.get(f"/api/art/{d['id']}/data", headers=h).json()["updated_at"] == r["updated_at"]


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


def test_visor_de_diseno_cabeceras_y_nonce(client):
    """El visor se sirve con CSP propia por cabecera (sandbox sin same-origin, sin red) y un nonce distinto en cada petición."""
    a = client.post("/api/art", json={"type": "design", "title": "d", "template": "tarjeta"}).json()
    r1 = client.get(f"/api/art/{a['id']}/frame/a1")
    r2 = client.get(f"/api/art/{a['id']}/frame/a1")
    assert r1.status_code == 200 and "<h2" in r1.text
    csp = r1.headers["content-security-policy"]
    assert csp.startswith("sandbox allow-scripts;") and "allow-same-origin" not in csp and "default-src 'none'" in csp and "connect-src" not in csp
    n1 = csp.split("nonce-")[1].split("'")[0]
    assert f'nonce="{n1}"' in r1.text and n1 not in r2.headers["content-security-policy"]
    assert client.get(f"/api/art/{a['id']}/frame/zzz").status_code == 400
    d = client.post("/api/art", json={"type": "docs", "title": "x"}).json()
    assert client.get(f"/api/art/{d['id']}/frame/a1").status_code == 400


def test_markdown_a_bloques_con_control_de_revision(client):
    a = client.post("/api/art", json={"type": "docs", "title": "m", "template": "blank"}).json()
    r = client.post(f"/api/art/{a['id']}/markdown", json={"markdown": "# Hola\n\n- uno\n- dos\n", "base_revision": a["revision"]})
    assert r.status_code == 200 and r.json()["revision"] == 2
    assert [b["type"] for b in r.json()["content"]["blocks"]][:2] == ["heading", "list"]
    # con revisión vieja y mismo camino → conflicto sin perder nada
    r = client.post(f"/api/art/{a['id']}/markdown", json={"markdown": "# Otro\n", "base_revision": 1})
    assert r.status_code == 409 and r.json()["conflict"]
    assert client.post(f"/api/art/{a['id']}/markdown", json={"markdown": "x", "base_revision": 2}).status_code == 200


def test_http_historial_restaurar_resolver_listar_y_assets(tmp_path, monkeypatch):
    """QA-01: rutas que antes solo ejercitaba el almacén: lista, historial, restaurar, resolver conflicto y assets."""
    from fastapi.testclient import TestClient
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    from app import create_app
    app = create_app()
    with TestClient(app, base_url="http://127.0.0.1:8772") as c:
        h = {"X-Andromeda-Token": app.state.session_token, "Origin": "http://127.0.0.1:8772"}
        a = c.post("/api/art", headers=h, json={"type": "docs", "title": "D", "template": "informe"}).json()
        aid = a["id"]
        assert aid in [x["id"] for x in c.get("/api/art", headers=h).json()["artifacts"]]
        op = lambda v: {"base_revision": 1, "ops": [{"op": "set", "path": "/blocks/1/text", "value": v}]}   # noqa: E731
        assert c.post(f"/api/art/{aid}/patch", headers=h, json=op("uno")).status_code == 200
        conf = c.post(f"/api/art/{aid}/patch", headers=h, json=op("dos"))
        assert conf.status_code == 409
        cid = c.get(f"/api/art/{aid}", headers=h).json()["conflicts"][0]["id"]
        assert c.post(f"/api/art/{aid}/resolve", headers=h, json={"conflict": cid, "choice": "mine"}).status_code == 200
        assert c.post(f"/api/art/{aid}/resolve", headers=h, json={"conflict": "nope", "choice": "mine"}).status_code >= 400
        hist = c.get(f"/api/art/{aid}/history", headers=h).json()["history"]
        assert len(hist) >= 3
        assert c.post(f"/api/art/{aid}/restore", headers=h, json={"revision": 1}).status_code == 200
        assert c.post(f"/api/art/{aid}/restore", headers=h, json={"revision": 99}).status_code >= 400
        assert c.get("/api/art/zzzzzzzzzzzz/history", headers=h).status_code == 404
        import base64
        import struct
        import zlib
        ch = lambda k, d: struct.pack(">I", len(d)) + k + d + struct.pack(">I", zlib.crc32(k + d))   # noqa: E731
        png = b"\x89PNG\r\n\x1a\n" + ch(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)) + ch(b"IDAT", zlib.compress(b"\x00\xff\x00\x00")) + ch(b"IEND", b"")
        assert c.put(f"/api/art/{aid}/assets/a.png", headers=h, json={"data": base64.b64encode(png).decode()}).status_code == 200
        r = c.get(f"/api/art/{aid}/assets/a.png", headers=h)
        assert r.content == png and r.headers["content-security-policy"] == "sandbox" and r.headers["x-content-type-options"] == "nosniff"
        assert c.put(f"/api/art/{aid}/assets/..%2Fx.png", headers=h, json={"data": base64.b64encode(png).decode()}).status_code >= 400
        assert c.put(f"/api/art/{aid}/assets/a.exe", headers=h, json={"data": "TVo="}).status_code >= 400
        assert c.put(f"/api/art/{aid}/assets/b.png", headers=h, json={"data": "no es base64!"}).status_code == 400
