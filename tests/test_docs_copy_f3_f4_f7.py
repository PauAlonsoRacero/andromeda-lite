"""F3 (PDF), F4 (xlsx), F7 (copy con binarios)."""
import re

import pytest

from app.core.doc_builder import build_document
from app.core.workspace import Workspace


def _pdf_texto(ruta):
    pypdf = pytest.importorskip("pypdf")
    r = pypdf.PdfReader(str(ruta))
    return "\n".join(p.extract_text() for p in r.pages), len(r.pages)


def _sin_espacios(t):
    return re.sub(r"\s+", "", t)


# ── F3 ───────────────────────────────────────────────────────────────────────
def test_f3_linea_larga_no_pierde_texto(tmp_path):
    larga = " ".join(f"palabra{i}" for i in range(80))          # ≫ 110 caracteres
    build_document(tmp_path / "a.pdf", larga)
    texto, _ = _pdf_texto(tmp_path / "a.pdf")
    assert _sin_espacios(larga) == _sin_espacios(texto)
    assert "palabra79" in texto


def test_f3_acentos_enes_y_simbolos(tmp_path):
    muestra = "Información: ñandú, corazón, über, café, œuvre, €50, «comillas»"
    build_document(tmp_path / "b.pdf", muestra)
    texto, _ = _pdf_texto(tmp_path / "b.pdf")
    for fragmento in ("Información", "ñandú", "corazón", "über", "café", "€50"):
        assert fragmento in texto, fragmento


def test_f3_caracteres_de_marcado_se_escapan(tmp_path):
    build_document(tmp_path / "c.pdf", "a < b && c > d <b>no es negrita</b>")
    texto, _ = _pdf_texto(tmp_path / "c.pdf")
    assert "a < b && c > d" in texto and "<b>no es negrita</b>" in texto


def test_f3_muchas_lineas_paginan_sin_perder_ninguna(tmp_path):
    cuerpo = "\n".join(f"línea número {i}" for i in range(300))
    build_document(tmp_path / "d.pdf", cuerpo)
    texto, paginas = _pdf_texto(tmp_path / "d.pdf")
    assert paginas > 1
    assert "línea número 0" in texto and "línea número 299" in texto


def test_f3_encabezados_y_listas_markdown(tmp_path):
    build_document(tmp_path / "e.pdf", "# Título\n\n## Sección\n\n- uno\n- dos\n\nTexto normal")
    texto, _ = _pdf_texto(tmp_path / "e.pdf")
    assert "Título" in texto and "Sección" in texto
    assert "uno" in texto and "dos" in texto
    assert "# Título" not in texto and "- uno" not in texto      # la sintaxis no se imprime tal cual


def test_f3_texto_vacio_genera_pdf_valido(tmp_path):
    build_document(tmp_path / "f.pdf", "")
    assert (tmp_path / "f.pdf").read_bytes().startswith(b"%PDF")


def test_f3_chino_no_se_pierde(tmp_path):
    build_document(tmp_path / "g.pdf", "你好，世界 hola")
    assert (tmp_path / "g.pdf").read_bytes().startswith(b"%PDF")


# ── F4 ───────────────────────────────────────────────────────────────────────
def _filas(ruta):
    from openpyxl import load_workbook
    ws = load_workbook(str(ruta)).active
    return [[c.value for c in fila] for fila in ws.iter_rows()]


def test_f4_una_frase_con_comas_es_una_celda(tmp_path):
    build_document(tmp_path / "a.xlsx", "Hola, mundo, qué tal")
    assert _filas(tmp_path / "a.xlsx") == [["Hola, mundo, qué tal"]]


def test_f4_tabla_csv_con_mismas_columnas_y_numeros(tmp_path):
    build_document(tmp_path / "b.xlsx", "producto,unidades,precio\nlápiz,42,1.5\ngoma,7,0.25")
    filas = _filas(tmp_path / "b.xlsx")
    assert filas[0] == ["producto", "unidades", "precio"]
    assert filas[1] == ["lápiz", 42, 1.5]
    assert isinstance(filas[1][1], int) and isinstance(filas[2][2], float)


def test_f4_campos_entre_comillas_respetan_la_coma(tmp_path):
    build_document(tmp_path / "c.xlsx", 'nombre,nota\n"García, Ana",9\n"Pérez, Luis",7')
    assert _filas(tmp_path / "c.xlsx")[1] == ["García, Ana", 9]


def test_f4_tabuladores(tmp_path):
    build_document(tmp_path / "d.xlsx", "a\tb\n1\t2")
    assert _filas(tmp_path / "d.xlsx") == [["a", "b"], [1, 2]]


def test_f4_filas_con_distinto_numero_de_columnas_no_es_tabla(tmp_path):
    texto = "Uno, dos\nTres, cuatro, cinco\nSeis"
    build_document(tmp_path / "e.xlsx", texto)
    assert _filas(tmp_path / "e.xlsx") == [["Uno, dos"], ["Tres, cuatro, cinco"], ["Seis"]]


def test_f4_no_convierte_lo_que_parece_numero_pero_no_lo_es(tmp_path):
    build_document(tmp_path / "f.xlsx", "codigo,telefono\n007,+34600111222\n0123,1e5x")
    filas = _filas(tmp_path / "f.xlsx")
    assert filas[1] == ["007", "+34600111222"]       # ceros a la izquierda: texto
    assert filas[2] == ["0123", "1e5x"]


def test_f4_tabla_markdown(tmp_path):
    build_document(tmp_path / "g.xlsx", "| a | b |\n|---|---|\n| 1 | x |\n| 2 | y |")
    assert _filas(tmp_path / "g.xlsx") == [["a", "b"], [1, "x"], [2, "y"]]


def test_f4_formula_no_se_inyecta(tmp_path):
    """Una celda que empieza por = se guardaría como fórmula en Excel."""
    build_document(tmp_path / "h.xlsx", "x,y\n=1+1,2")
    from openpyxl import load_workbook
    celda = load_workbook(str(tmp_path / "h.xlsx")).active["A2"]
    assert celda.data_type != "f"


# ── F7 ───────────────────────────────────────────────────────────────────────
@pytest.fixture
def ws(tmp_path):
    return Workspace(root=tmp_path.resolve())


def test_f7_copy_binario(ws):
    datos = bytes(range(256)) * 10
    (ws.root / "img.bin").write_bytes(datos)
    info = ws.copy("img.bin", "copias/img2.bin")
    assert (ws.root / "copias" / "img2.bin").read_bytes() == datos
    assert info.path == "copias/img2.bin"


def test_f7_copy_no_pisa_sin_guardar_version(ws):
    ws.write("a.txt", "A")
    ws.write("b.txt", "B original")
    ws.copy("a.txt", "b.txt")
    assert (ws.root / "b.txt").read_text() == "A"
    antes = [ws.versions.get(f["before"]).decode() for f in ws.versions.history("b.txt") if f["before"]]
    assert "B original" in antes


def test_f7_copy_de_carpeta(ws):
    ws.write("d/uno.txt", "1")
    ws.write("d/sub/dos.txt", "2")
    ws.copy("d", "d2")
    assert (ws.root / "d2" / "sub" / "dos.txt").read_text() == "2"


def test_f7_la_accion_copy_funciona_con_binarios(tmp_path):
    from app.core.file_actions import execute_actions
    ws = Workspace(root=tmp_path.resolve())
    binario = b"\x89PNG\r\n\x1a\n\x00\xff\xfe"
    (tmp_path / "foto.png").write_bytes(binario)
    res = execute_actions("```andromeda:copy src=\"foto.png\" dst=\"foto2.png\"\n```", ws)
    assert res and all(r.ok for r in res), [r.detail for r in res]
    assert (tmp_path / "foto2.png").read_bytes() == binario
