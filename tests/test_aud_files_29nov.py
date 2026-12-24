"""AUD-FILES (29-nov) — auditoría de creación de archivos, documentos y entornos. Cada test reproduce un defecto real: se crea
el archivo y se reabre/valida con la librería de verdad (python-docx, openpyxl, python-pptx, pypdf)."""
import io
import os
import stat
import sys
import time

import pytest

from app.agent.edit_apply import apply_edit
from app.core.workspace import Workspace

CTRL = "Ruido\x07de\x1bterminal\x00 ñ 😀"


@pytest.fixture
def ws(tmp_path):
    return Workspace(root=tmp_path.resolve())


# ── AUD-FILES-01: la escritura atómica conservaba 0600 de mkstemp ─────────────────────────────────────
@pytest.mark.skipif(os.name == "nt", reason="permisos POSIX")
@pytest.mark.parametrize("versiones", [True, False])
def test_editar_un_script_conserva_el_bit_de_ejecucion(tmp_path, versiones):
    w = Workspace(root=tmp_path.resolve(), versions=None if versiones else False)
    f = tmp_path / "run.sh"
    f.write_text("#!/bin/sh\necho hola\n")
    os.chmod(f, 0o755)
    w.write("run.sh", "#!/bin/sh\necho adiós\n")
    assert stat.S_IMODE(f.stat().st_mode) == 0o755
    assert f.read_text(encoding="utf-8").endswith("adiós\n")


@pytest.mark.skipif(os.name == "nt", reason="permisos POSIX")
def test_archivo_nuevo_respeta_la_umask_y_no_queda_0600(ws, tmp_path):
    from app.core.version_store import _UMASK
    ws.write("web/index.html", "<!doctype html><title>x</title>")
    ws.write_bytes("outputs/informe.docx", b"PK\x03\x04datos")
    for rel in ("web/index.html", "outputs/informe.docx"):
        assert stat.S_IMODE((tmp_path / rel).stat().st_mode) == 0o666 & ~_UMASK


@pytest.mark.skipif(os.name == "nt", reason="permisos POSIX")
def test_los_objetos_internos_del_historial_siguen_siendo_privados(ws, tmp_path):
    f = tmp_path / "a.txt"
    f.write_text("uno")
    ws.write("a.txt", "dos")
    objs = [p for p in (ws.versions.dir / "objects").glob("*/*")]
    assert objs and all(stat.S_IMODE(p.stat().st_mode) == 0o600 for p in objs)


# ── AUD-FILES-02 / 03 / 09: finales de línea y BOM al editar ────────────────────────────────────────
def test_edicion_exacta_en_archivo_crlf_no_mezcla_finales_de_linea():
    r = apply_edit("a\r\nb\r\nc\r\n", "b", "b1\nb2")
    assert r.text == "a\r\nb1\r\nb2\r\nc\r\n"
    assert r.text.count("\n") == r.text.count("\r\n")


def test_edicion_en_archivo_lf_no_cambia():
    assert apply_edit("a\nb\n", "b", "b1\nb2").text == "a\nb1\nb2\n"


def test_bom_utf8_se_conserva_y_la_primera_linea_casa_ignorando_sangria():
    t = "﻿def f():\n    return 1\n"
    r = apply_edit(t, "def f():\n  return 1", "def f():\n  return 2")
    assert r.text == "﻿def f():\n    return 2\n"
    assert r.strategy == "ws"                                 # antes caía a «fuzzy» y perdía el BOM


def test_bom_y_crlf_a_la_vez_en_un_archivo_real(ws, tmp_path):
    from app.core import file_actions as fa
    (tmp_path / "w.txt").write_bytes("﻿uno\r\ndos\r\n".encode("utf-8"))
    res = fa.execute_actions("", ws, [fa.FileAction("edit", {"path": "w.txt", "find": "dos", "replace": "dos\ntres"}, "")])
    assert res[0].ok, res[0].detail
    assert (tmp_path / "w.txt").read_bytes() == "﻿uno\r\ndos\r\ntres\r\n".encode("utf-8")


def test_append_en_archivo_crlf_mantiene_crlf(ws, tmp_path):
    from app.core import file_actions as fa
    (tmp_path / "log.txt").write_bytes(b"l1\r\nl2")
    res = fa.execute_actions("", ws, [fa.FileAction("append", {"path": "log.txt"}, "l3\nl4\n")])
    assert res[0].ok, res[0].detail
    assert (tmp_path / "log.txt").read_bytes() == b"l1\r\nl2\r\nl3\r\nl4"


# ── AUD-FILES-04: caracteres de control rompían docx/pptx/xlsx ────────────────────────────────────────
def _gen(spec):
    from app.docspec.render import render
    from app.docspec.schema import validate
    from app.docspec.verify import verify
    s = validate(spec)
    data = render(s, lambda p: b"")
    rep = verify(data, s)
    assert rep.ok, rep.fallos
    return data


def test_docx_con_caracteres_de_control_se_genera_y_reabre():
    from docx import Document
    data = _gen({"version": 1, "format": "docx", "title": "T", "blocks": [
        {"type": "heading", "level": 1, "text": CTRL}, {"type": "paragraph", "text": CTRL},
        {"type": "table", "header": ["a", "b"], "rows": [[CTRL, "1"]]}]})
    d = Document(io.BytesIO(data))
    texto = "\n".join(p.text for p in d.paragraphs) + d.tables[0].cell(1, 0).text
    assert "Ruidodeterminal ñ 😀" in texto and "\x07" not in texto


def test_pptx_y_xlsx_con_caracteres_de_control_se_generan_y_reabren():
    import openpyxl
    from pptx import Presentation
    p = Presentation(io.BytesIO(_gen({"version": 1, "format": "pptx", "slides": [{"title": CTRL, "bullets": [CTRL], "notes": CTRL}]})))
    assert "Ruidodeterminal" in p.slides[0].shapes.title.text
    wb = openpyxl.load_workbook(io.BytesIO(_gen({"version": 1, "format": "xlsx", "sheets": [
        {"name": "H", "columns": [{"name": "t", "type": "text"}], "rows": [[CTRL]]}]})))
    assert wb["H"]["A2"].value == "Ruidodeterminal ñ 😀"


@pytest.mark.parametrize("ext", ["docx", "xlsx", "pptx", "pdf"])
def test_constructor_clasico_acepta_caracteres_de_control(tmp_path, ext):
    from app.core.doc_builder import build_document
    out = tmp_path / f"x.{ext}"
    build_document(out, f"# Título\n\n{CTRL}\n\n- punto\n")
    assert out.stat().st_size > 0
    if ext == "docx":
        from docx import Document
        assert any("Ruidodeterminal" in p.text for p in Document(str(out)).paragraphs)


def test_artefacto_documento_exporta_docx_con_caracteres_de_control(tmp_path):
    from docx import Document
    from app.artifacts.kinds import get
    k = get("docs")
    c = k.validate({"title": "T", "blocks": [{"type": "paragraph", "text": CTRL}]})
    data, _mime, _n = k.export({"title": "T", "content": c}, "docx", tmp_path)
    assert any("Ruidodeterminal" in p.text for p in Document(io.BytesIO(data)).paragraphs)


# ── AUD-FILES-05: fórmula a otra hoja del mismo libro rechazada por verify ──────────────────────────────
SHEETS = [{"name": "Gastos", "columns": [{"name": "Concepto", "type": "text"}, {"name": "Importe", "type": "number"}],
           "rows": [["Café", "1,5"], ["Té", "2"], ["Total", "=SUMA(B2:B3)"]]},
          {"name": "Resumen", "columns": [{"name": "v", "type": "number"}], "rows": [["=Gastos!B4"], ["='Gastos'!B2*2"]]}]


def test_formula_a_otra_hoja_del_libro_se_guarda_y_reabre():
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(_gen({"version": 1, "format": "xlsx", "sheets": SHEETS})))
    assert wb["Resumen"]["A2"].value == "=Gastos!B4"
    assert wb["Gastos"]["B4"].value == "=SUM(B2:B3)"


def test_formula_a_otra_hoja_fuera_de_su_tabla_sigue_siendo_un_fallo():
    from app.docspec.render import render
    from app.docspec.schema import validate
    from app.docspec.verify import verify
    sh = [SHEETS[0], {"name": "Resumen", "columns": [{"name": "v", "type": "number"}], "rows": [["=Gastos!B90"]]}]
    s = validate({"version": 1, "format": "xlsx", "sheets": sh})
    rep = verify(render(s), s)
    assert any("Gastos!B90" in f for f in rep.fallos)


def test_texto_entre_comillas_no_cuenta_como_referencia():
    sh = [{"name": "H", "columns": [{"name": "a", "type": "text"}, {"name": "b", "type": "number"}],
           "rows": [["x", "1"]], "formulas": [{"cell": "B3", "formula": '=IF(A2="ZZ999",1,0)'}]}]
    _gen({"version": 1, "format": "xlsx", "sheets": sh})


# ── AUD-FILES-06: HTML generado sin viewport / con <title> vacío ───────────────────────────────────────
def test_html_de_create_document_pasa_el_lint_de_calidad():
    from app.agent.lint import lint_html
    data = _gen({"version": 1, "format": "html", "title": "Informe", "lang": "es", "blocks": [{"type": "paragraph", "text": "hola"}]})
    avisos = lint_html(data.decode("utf-8"), None, "es")
    assert not [a for a in avisos if "viewport" in a or "title" in a], avisos


def test_html_de_artefacto_documento_sin_titulo_pasa_el_lint(tmp_path):
    from app.agent.lint import lint_html
    from app.artifacts.kinds import get
    k = get("docs")
    c = k.validate({"title": "", "blocks": [{"type": "paragraph", "text": "hola"}]})
    data, _m, _n = k.export({"title": "x", "content": c}, "html", tmp_path)
    avisos = lint_html(data.decode("utf-8"), None, "es")
    assert not [a for a in avisos if "viewport" in a or "title" in a], avisos


# ── AUD-FILES-10: tabla Markdown dentro de un texto → hoja con columnas reales ──────────────────────────
def test_xlsx_desde_markdown_con_titulo_y_tabla_separa_columnas(tmp_path):
    import openpyxl
    from app.core.doc_builder import build_document
    out = tmp_path / "t.xlsx"
    build_document(out, "# Ventas 2026\n\nResumen del trimestre:\n\n| Mes | Total |\n|---|---|\n| Enero | 1200 |\n| Febrero | 15.5 |\n\nFin.")
    filas = list(openpyxl.load_workbook(out).active.iter_rows(values_only=True))
    assert filas[0][0] == "Ventas 2026"
    assert ("Mes", "Total") in filas and ("Enero", 1200) in filas and ("Febrero", 15.5) in filas
    assert filas[-1][0] == "Fin."


def test_xlsx_texto_sin_tabla_sigue_una_linea_por_celda(tmp_path):
    import openpyxl
    from app.core.doc_builder import build_document
    out = tmp_path / "n.xlsx"
    build_document(out, "Hola, qué tal\nSegunda línea")
    assert [r[0] for r in openpyxl.load_workbook(out).active.iter_rows(values_only=True)] == ["Hola, qué tal", "Segunda línea"]


# ── AUD-FILES-07: herramientas de entornos heredaban os.environ completo ──────────────────────────────
def test_herramientas_de_entornos_no_heredan_secretos(monkeypatch):
    from app.code import environments as E
    monkeypatch.setenv("ANDROMEDA_SECRETO_PRUEBA", "no-debe-verse")
    monkeypatch.setenv("ANDROID_HOME", "/sdk")
    vistos = []

    def falso(argv, **kw):
        vistos.append(kw.get("env"))
        raise OSError("no existe")
    monkeypatch.setattr(E.subprocess, "run", falso)
    assert E._run(["adb", "devices"], 5) is None
    env = vistos[0]
    assert env is not None and "ANDROMEDA_SECRETO_PRUEBA" not in env and env.get("ANDROID_HOME") == "/sdk"
    popen = []
    monkeypatch.setattr(E.subprocess, "Popen", lambda argv, **kw: popen.append(kw.get("env")))
    E._spawn(["emulator", "-avd", "x"])
    assert popen[0] is not None and "ANDROMEDA_SECRETO_PRUEBA" not in popen[0]


# ── AUD-FILES-08: al vencer el plazo quedaban procesos nietos huérfanos ─────────────────────────────────
@pytest.mark.skipif(os.name == "nt", reason="grupo de procesos POSIX")
def test_timeout_del_entorno_local_mata_tambien_a_los_nietos(tmp_path):
    from app.code.env_provider import Lease, LocalProvider
    marca = tmp_path / "vivo"
    nieto = f"import time;time.sleep(2);open(r'{marca}','w').write('x')"
    hijo = f"import subprocess,sys,time;subprocess.Popen([sys.executable,'-c',{nieto!r}]);time.sleep(30)"
    t0 = time.monotonic()
    r = LocalProvider().run(Lease(id="t", provider="local", cwd=str(tmp_path)), [sys.executable, "-c", hijo], 1)
    assert r["timeout"] is True and time.monotonic() - t0 < 10
    time.sleep(3)
    assert not marca.exists(), "el nieto sobrevivió al plazo"


def test_entorno_local_mezcla_stdout_y_stderr_en_orden(tmp_path):
    from app.code.env_provider import Lease, LocalProvider
    r = LocalProvider().run(Lease(id="t", provider="local", cwd=str(tmp_path)),
                            [sys.executable, "-c", "import sys;print('a',flush=True);print('b',file=sys.stderr,flush=True);print('c')"], 20)
    assert r["exit_code"] == 0 and r["output"].split() == ["a", "b", "c"]


# ── AUD-FILES-11: el PDF daba por bueno texto que la fuente no puede dibujar ─────────────────────────────
def test_pdf_con_emoji_avisa_de_que_saldran_cuadros():
    from app.docspec.render import render
    from app.docspec.schema import validate
    from app.docspec.verify import verify
    s = validate({"version": 1, "format": "pdf", "title": "x", "blocks": [{"type": "paragraph", "text": "Hecho ✅ 😀"}]})
    rep = verify(render(s, lambda p: b""), s)
    assert rep.ok and any("cuadros" in x and "😀" in x for x in rep.no_pude)
    s2 = validate({"version": 1, "format": "pdf", "title": "x", "blocks": [{"type": "paragraph", "text": "Ñandú «niño» € 中文"}]})
    assert not any("cuadros" in x for x in verify(render(s2, lambda p: b""), s2).no_pude)


# ── AUD-FILES-12: caracteres prohibidos en nombres de Windows (simulado) ────────────────────────────────
@pytest.mark.parametrize("nombre", ["informe?.docx", "a*b.txt", "x<y>.md", 'c"d.txt', "tubo|.txt"])
def test_nombres_con_caracteres_prohibidos_en_windows(nombre):
    from app.core.workspace import windows_name_problem
    assert windows_name_problem(nombre)


@pytest.mark.parametrize("nombre", ["informe final (v2) ñ.docx", "datos_2026-11.xlsx", "presentación #1.pptx"])
def test_nombres_normales_siguen_valiendo_en_windows(nombre):
    from app.core.workspace import windows_name_problem
    assert windows_name_problem(nombre) is None
