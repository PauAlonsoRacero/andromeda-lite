"""ART2-016 (sistema de diseño por proyecto) y ART2-017 (plantillas declarativas). Temporales, sin red ni modelo."""
import pytest

from app.artifacts import design_system as ds, kinds, templates as tpl
from app.artifacts.store import ArtifactStore

PID = "proyecto-abc123"


@pytest.fixture
def st(tmp_path):
    return ArtifactStore(tmp_path / "art")


# ── ART2-016 ──
def test_precedencia_peticion_sistema_defecto():
    system = {"tokens": {"--primary": "#112233", "--accent": "#aabbcc"}}
    got = ds.resolve({"--primary": "#ff0000"}, system)
    assert got["--primary"] == "#ff0000"                 # petición > sistema
    assert got["--accent"] == "#aabbcc"                  # sistema
    assert got["--background"] == ds.DEFAULT_TOKENS["--background"]   # defecto
    assert ds.resolve(None, None) == ds.DEFAULT_TOKENS


def test_entidad_por_proyecto_con_revision(tmp_path):
    s = ds.DesignSystemStore(tmp_path)
    assert s.get(PID)["revision"] == 0
    r1 = s.put(PID, {"tokens": {"--primary": "#3b5bdb"}, "fonts": [{"role": "body", "family": "Inter"}]}, 0)
    assert r1["revision"] == 1 and s.get(PID)["tokens"]["--primary"] == "#3b5bdb"
    with pytest.raises(ds.DesignSystemError, match="conflicto"):
        s.put(PID, {"tokens": {}}, 0)                    # revisión base vieja: no pisa
    with pytest.raises(ds.DesignSystemError):
        s.get("../x")                                    # id de proyecto no válido


@pytest.mark.parametrize("bad", [
    {"tokens": {"--x": "url(http://evil/a.png)"}}, {"tokens": {"primary": "#fff"}}, {"tokens": {"--x": "@import 'a'"}},
    {"logos": [{"name": "l", "data": "http://evil/logo.png"}]}, {"logos": [{"name": "l", "data": "data:image/svg+xml;base64,AAAA"}]},
    {"fonts": [{"role": "body", "family": "https://evil/font.woff"}]}, {"fonts": [{"role": "x", "family": "Inter"}]}, "no-objeto",
])
def test_validacion_rechaza(bad):
    with pytest.raises(ds.DesignSystemError):
        ds.validate(bad)


def test_importar_css_extrae_tokens_y_rechaza_lo_peligroso():
    css = ":root{--primary:#FFF; --bg:url(http://evil/x.png); --text:#1F2937;} /* --oculto:#000 */ body{font-family:'Inter', sans-serif}"
    r = ds.import_css(css)
    assert r["tokens"] == {"--primary": "#ffffff", "--text": "#1f2937"} and r["rejected"] == ["--bg"]
    assert r["fonts"] == [{"role": "body", "family": "Inter"}]
    with pytest.raises(ds.DesignSystemError):
        ds.import_css("x" * 200_000)


def test_cambiar_el_primario_actualiza_presentacion_y_diseno(st):
    sl = st.create("slides", "p", template="propuesta")
    dz = st.create("design", "d", template="tarjeta")
    tokens = ds.resolve({"--primary": "#e11d48"}, {"tokens": {"--background": "#fafafa"}})
    r1, r2 = ds.apply(st, sl["id"], tokens), ds.apply(st, dz["id"], tokens)
    assert r1["applied"] and r2["applied"]
    assert st.get(sl["id"])["content"]["theme"]["primary"] == "#e11d48" and st.get(sl["id"])["content"]["theme"]["background"] == "#fafafa"
    assert st.get(dz["id"])["content"]["tokens"]["--primary"] == "#e11d48"
    assert ds.check_output(st.get(sl["id"]), tokens) == [] and ds.check_output(st.get(dz["id"]), tokens) == []
    # el historial no se reescribe: hay revisión 2 y la 1 sigue siendo la original
    assert st.revision_content(sl["id"], 1)["theme"]["primary"] != "#e11d48"


def test_documento_admite_theme_y_lo_exporta_sin_fingir(st, tmp_path):
    """W4 (ART2-016 cerrado): DOC_SPEC admite `theme`; ds.apply lo aplica y html/docx/pdf lo llevan."""
    d = st.create("docs", "d", template="informe")
    tokens = ds.resolve({"--primary": "#e11d48"}, {})
    r = ds.apply(st, d["id"], tokens)
    assert r["applied"] is True and st.get(d["id"])["content"]["theme"]["primary"] == "#e11d48"
    assert ds.check_output(st.get(d["id"]), tokens) == []
    art = st.get(d["id"])
    k = kinds.get("docs")
    html, mime, _ = k.export(art, "html", tmp_path)
    assert b"h1,h2,h3{color:#e11d48}" in html
    docx, _, _ = k.export(art, "docx", tmp_path)
    assert b"E11D48" in __import__("zipfile").ZipFile(__import__("io").BytesIO(docx)).read("word/document.xml")
    pdf, _, _ = k.export(art, "pdf", tmp_path)
    assert pdf.startswith(b"%PDF")


def test_theme_de_documento_rechaza_colores_no_validos():
    from app.core.docgen import schemas
    base = {"title": "t", "blocks": [{"type": "paragraph", "text": "x"}]}
    assert schemas.validate({**base, "theme": {"primary": "#112233", "text": "#000000"}}, schemas.DOC_SPEC) == []
    assert schemas.validate({**base, "theme": {"primary": "red;}</style><script>"}}, schemas.DOC_SPEC)
    assert schemas.validate({**base, "theme": {"font": "x"}}, schemas.DOC_SPEC)


# ── ART2-017 ──
def test_catalogo_incluye_builtin_y_extra_con_vista_previa():
    cat = tpl.catalog()
    ids = {(r["type"], r["id"]) for r in cat}
    assert ("slides", "propuesta") in ids and ("docs", "propuesta_doc") in ids and ("slides", "pitch") in ids
    assert all(r["preview"]["summary"] for r in cat) and all(len(r["preview"]["lines"]) <= 12 for r in cat)
    assert {r["type"] for r in tpl.catalog(type_="sheet")} == {"sheet"}


def test_las_plantillas_extra_son_validas_para_su_tipo():
    for ty, d in tpl.EXTRA.items():
        for tid in d:
            kinds.get(ty).validate(tpl.content_of(ty, tid))


def test_elegir_propuesta_desde_el_chat_crea_el_artefacto_con_esa_plantilla(tmp_path, monkeypatch):
    from app.agent.tools import ToolContext
    from app.artifacts import tools as at
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    from app.agent.tools import ToolRegistry
    reg = ToolRegistry()
    at.register_artifact_tools(reg)
    assert {"artifact_check", "artifact_templates"} <= set(reg._tools) and reg.get("artifact_templates").read_only
    ctx = ToolContext(workspace=None, extra={})
    out = reg.get("artifact_create").handler(ctx, {"type": "slides", "template": "propuesta", "title": "P"})
    aid = out.split("id=")[1].split()[0]
    titles = [s["title"] for s in at.store().get(aid)["content"]["slides"]]
    assert titles == ["Contexto", "Propuesta", "Siguientes pasos"] or "Propuesta" in titles
    out2 = reg.get("artifact_create").handler(ctx, {"type": "slides", "template": "pitch", "title": "Q"})           # plantilla extra
    assert [s["title"] for s in at.store().get(out2.split("id=")[1].split()[0])["content"]["slides"]][1] == "Problema"
    assert "slides/propuesta" in reg.get("artifact_templates").handler(ctx, {"type": "slides"})


def test_plantilla_de_proyecto_versionada_y_validada(tmp_path, st):
    content = {"title": "Mi plantilla", "blocks": [{"type": "paragraph", "text": "hola"}]}
    m1 = tpl.save_project_template(tmp_path, PID, "docs", "mia", "Mía", "d", content)
    m2 = tpl.save_project_template(tmp_path, PID, "docs", "mia", "Mía", "d", content)
    assert (m1["version"], m2["version"]) == (1, 2)
    assert any(r["source"] == "project" and r["version"] == 2 for r in tpl.catalog(tmp_path, PID, "docs"))
    art = tpl.instantiate(st, "docs", "mia", "x", data_dir=tmp_path, project_id=PID)
    assert art["content"] == content
    with pytest.raises(tpl.TemplateError):
        tpl.save_project_template(tmp_path, PID, "docs", "mala", "x", "", {"title": "t", "blocks": [{"type": "script", "text": "x"}]})   # no se guarda
    with pytest.raises(tpl.TemplateError):
        tpl.instantiate(st, "docs", "inexistente")                       # no cae en la primera plantilla
    with pytest.raises(tpl.TemplateError):
        tpl.save_project_template(tmp_path, PID, "docs", "../x", "x", "", content)


def test_la_lista_es_de_solo_lectura(tmp_path):
    antes = sorted(p for p in tmp_path.rglob("*"))
    tpl.catalog(tmp_path, PID)
    assert sorted(p for p in tmp_path.rglob("*")) == antes
