"""1.4 — presentaciones .pptx reales: portada, diapositivas, viñetas, tabla, notas del orador y límites."""
import pytest

pptx = pytest.importorskip("pptx")
from pptx import Presentation  # noqa: E402

from app.agent import presentations as P  # noqa: E402
from app.agent.registry import build_registry  # noqa: E402
from app.agent.tools import ToolContext, ToolError  # noqa: E402
from app.core.doc_builder import PPTX_MAX_BULLETS, PPTX_MAX_SLIDES, build_document, is_binary_doc, parse_slides  # noqa: E402
from app.core.workspace import Workspace  # noqa: E402

TEXTO = """# Mi charla
Subtítulo de prueba

## Puntos clave
- uno
  - sub uno
- dos
Notas: di esto en voz alta
y esto también

## Cifras
| mes | total |
|---|---|
| ene | 15 |
| feb | 20 |
Notas: comenta febrero
"""


def textos(sl):
    return [sh.text_frame.text for sh in sl.shapes if sh.has_text_frame and sh.text_frame.text.strip()]


def test_parseo():
    s = parse_slides(TEXTO)
    assert [x["title"] for x in s] == ["Mi charla", "Puntos clave", "Cifras"]
    assert s[0]["cover"] and s[0]["subtitle"] == "Subtítulo de prueba"
    assert s[1]["bullets"] == [(0, "uno"), (1, "sub uno"), (0, "dos")] and s[1]["notes"] == "di esto en voz alta\ny esto también"
    assert s[2]["table"] == [["mes", "total"], ["ene", "15"], ["feb", "20"]] and s[2]["notes"] == "comenta febrero"


def test_ida_y_vuelta_del_archivo(tmp_path):
    out = tmp_path / "c.pptx"
    build_document(out, TEXTO)
    prs = Presentation(str(out))
    assert len(prs.slides) == 3 and prs.slide_width > prs.slide_height          # 16:9
    assert "Mi charla" in textos(prs.slides[0]) and "Subtítulo de prueba" in textos(prs.slides[0])
    cuerpo = textos(prs.slides[1])
    assert "Puntos clave" in cuerpo and any("uno" in t and "dos" in t for t in cuerpo)
    assert prs.slides[1].notes_slide.notes_text_frame.text.startswith("di esto en voz alta")
    tablas = [sh for sh in prs.slides[2].shapes if sh.has_table]
    assert len(tablas) == 1 and tablas[0].table.cell(2, 1).text == "20"
    assert prs.slides[2].notes_slide.notes_text_frame.text == "comenta febrero"


def test_limites():
    muchas = "\n".join(f"## s{i}\n- x" for i in range(PPTX_MAX_SLIDES + 20))
    assert len(parse_slides("# t\n" + muchas)) == PPTX_MAX_SLIDES


def test_limite_de_viñetas_y_texto_largo(tmp_path):
    out = tmp_path / "l.pptx"
    build_document(out, "# t\n## s\n" + "\n".join(f"- {'x' * 800}" for _ in range(30)))
    sl = Presentation(str(out)).slides[1]
    cuerpo = next(sh for sh in sl.placeholders if sh.placeholder_format.idx == 1)
    pars = cuerpo.text_frame.paragraphs
    assert len(pars) == PPTX_MAX_BULLETS and all(len(p.text) <= 300 for p in pars)


def test_vacio_es_error(tmp_path):
    with pytest.raises(ValueError, match="vacía"):
        build_document(tmp_path / "v.pptx", "\n\n")


def test_es_documento_binario():
    assert is_binary_doc("a/b.PPTX")


def test_herramienta_crea_con_version_y_valida(tmp_path):
    ws = Workspace(root=tmp_path)
    tool = build_registry(web=False, documents=False, memory=False).get("create_presentation")
    assert tool is not None and not tool.read_only
    ctx = ToolContext(workspace=ws)
    out = tool.handler(ctx, {"path": "charlas/c.pptx", "content": TEXTO})
    assert "3 diapositiva" in out and (tmp_path / "charlas/c.pptx").is_file()
    assert len(Presentation(str(tmp_path / "charlas/c.pptx")).slides) == 3
    for malo in ({"path": "c.txt", "content": TEXTO}, {"path": "c.pptx", "content": "  "}, {"path": "../fuera.pptx", "content": TEXTO},
                 {"path": "/abs.pptx", "content": TEXTO}):
        with pytest.raises(ToolError):
            tool.handler(ctx, malo)
    assert not (tmp_path.parent / "fuera.pptx").exists()


def test_pide_permiso_y_no_se_ofrece_sin_python_pptx(tmp_path, monkeypatch):
    from app.agent.permissions import PermissionEngine
    reg = build_registry(web=False, documents=False, memory=False)
    d = PermissionEngine(reg, Workspace(root=tmp_path)).decide("create_presentation", {"path": "x.pptx", "content": "# t"})
    assert d.action == "ask"
    monkeypatch.setattr(P, "available", lambda: False)
    assert build_registry(web=False, documents=False, memory=False).get("create_presentation") is None
