"""P27: QA de documentos con office simulado; sin LibreOffice todo sigue funcionando."""
import asyncio
import json

from app.core.docgen import qa, render


def test_find_office_por_so():
    assert qa.find_office(which=lambda n: "/x/soffice" if n == "soffice" else None) == "/x/soffice"
    assert qa.find_office(which=lambda n: None, exists=lambda p: False) is None


def test_sin_office_no_falla(tmp_path):
    p = tmp_path / "a.docx"
    render.render_docx({"title": "t", "blocks": [{"type": "paragraph", "text": "hola"}]}, p)
    assert qa.render_preview(p, office="", run=lambda a: None) == []


def test_office_simulado_perfil_aislado_y_png(tmp_path):
    vistos = []
    src = tmp_path / "a.docx"
    render.render_docx({"title": "t", "blocks": [{"type": "paragraph", "text": "hola"}]}, src)

    def run(argv):
        vistos.append(argv)
        out = argv[argv.index("--outdir") + 1]
        render.render_pdf({"title": "t", "blocks": [{"type": "paragraph", "text": "hola"}]}, __import__("pathlib").Path(out) / "a.pdf")
    res = qa.render_preview(src, office="/x/soffice", run=run, out_dir=tmp_path / "prev")
    assert any("-env:UserInstallation=file://" in a for a in vistos[0]) and "--headless" in vistos[0]
    assert res[0].suffix == ".pdf" and res[1].suffix == ".png"


def test_comprobaciones_programaticas(tmp_path):
    p = tmp_path / "a.docx"
    spec = {"title": "t", "blocks": [{"type": "table", "header": [str(i) for i in range(14)], "rows": []},
                                     {"type": "paragraph", "text": "x" * 2100}, {"type": "image", "path": "no.png"}]}
    render.render_docx(spec, p)
    tipos = {x["tipo"] for x in qa.programmatic_checks(spec, p)}
    assert {"tabla", "texto", "accesibilidad"} <= tipos
    deck = {"title": "d", "theme": {"text": "#777777", "background": "#888888"}, "slides": [{"layout": "bullets", "title": "x", "bullets": ["y" * 150] * 6}]}
    pp = tmp_path / "d.pptx"
    render.render_pptx(deck, pp)
    tipos = {x["tipo"] for x in qa.programmatic_checks(deck, pp)}
    assert "contraste" in tipos and "diapositiva" in tipos
    assert round(qa.contrast("#000000", "#ffffff"), 1) == 21.0


def test_revision_visual_solo_con_vision_verificada(tmp_path):
    png = tmp_path / "p.png"
    from PIL import Image
    Image.new("RGB", (10, 10)).save(png)

    async def modelo(msgs, opts):
        assert msgs[0]["images"]
        return {"content": json.dumps({"problemas": [{"pagina": 1, "tipo": "corte", "descripcion": "texto cortado"}] * 7})}
    assert asyncio.run(qa.vision_review([png], modelo, vision_verified=False)) == []
    r = asyncio.run(qa.vision_review([png], modelo, vision_verified=True))
    assert len(r) == 5 and r[0]["tipo"] == "corte"


def test_avisos_bajo_el_mensaje_al_escribir(tmp_path):
    from app.core.file_actions import execute_actions
    from app.core.workspace import Workspace
    ws = Workspace(tmp_path)
    txt = 'andromeda:write path="informe.docx"\n' + ("| " + " | ".join(str(i) for i in range(14)) + " |\n|" + "---|" * 14 + "\n") + "\nandromeda:end"
    res = execute_actions(txt, ws)
    assert res and res[0].ok
