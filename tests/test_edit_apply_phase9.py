"""Fase 9.7.1 · banco de edición: 30 casos (espacios, tabuladores, CRLF, líneas repetidas, archivo cambiado entre lectura y
escritura) contra el aplicador tolerante. Cada caso declara qué estrategia debe usarse o que debe FALLAR (nunca adivinar)."""
import pytest

from app.agent.edit_apply import EditError, apply_blocks, apply_edit, parse_search_replace

PY = "def a():\n    x = 1\n    return x\n\n\ndef b():\n    x = 1\n    return x + 1\n"
TABS = "def a():\n\tx = 1\n\tif x:\n\t\treturn x\n\treturn 0\n"
CRLF = "uno\r\ndos\r\ntres\r\n"

# (id, texto, find, repl, kwargs, esperado)   esperado = (estrategia, texto_resultante) | ("error", fragmento_del_mensaje)
CASES = [
    ("01 exacto", PY, "return x + 1", "return x + 2", {}, ("exact", PY.replace("return x + 1", "return x + 2"))),
    ("02 exacto multilinea", PY, "def a():\n    x = 1\n", "def a():\n    x = 2\n", {}, ("exact", PY.replace("def a():\n    x = 1\n", "def a():\n    x = 2\n"))),
    ("03 espacios al final de línea en el archivo", "a = 1   \nb = 2\n", "a = 1\nb = 2", "a = 9\nb = 2", {}, ("ws", "a = 9\nb = 2\n")),
    ("04 espacios al final en el find", "a = 1\nb = 2\n", "a = 1  \nb = 2  ", "a = 9\nb = 2", {}, ("ws", "a = 9\nb = 2\n")),
    ("05 el modelo usa 4 espacios y el archivo tabuladores", TABS, "    x = 1\n    if x:", "    x = 5\n    if x:", {}, ("ws", TABS.replace("\tx = 1", "\tx = 5"))),
    ("06 el modelo usa tabuladores y el archivo 4 espacios", PY, "\tx = 1\n\treturn x\n\n\ndef b():", "\tx = 7\n\treturn x\n\n\ndef b():", {},
     ("ws", PY.replace("    x = 1\n    return x\n\n\ndef b", "    x = 7\n    return x\n\n\ndef b"))),
    ("07 sangría de más en el find", PY, "        x = 1\n        return x\n\n\ndef b():", "        x = 3\n        return x\n\n\ndef b():", {},
     ("ws", PY.replace("    x = 1\n    return x\n\n\ndef b", "    x = 3\n    return x\n\n\ndef b"))),
    ("08 CRLF en el archivo, LF en el find", CRLF, "uno\ndos", "uno\nDOS", {}, ("eol", "uno\r\nDOS\r\ntres\r\n")),
    ("09 LF en el archivo, CRLF en el find", "uno\ndos\ntres\n", "uno\r\ndos", "uno\r\nDOS", {}, ("eol", "uno\nDOS\ntres\n")),
    ("10 CRLF conservado en todo el archivo", CRLF, "tres", "TRES", {}, ("exact", "uno\r\ndos\r\nTRES\r\n")),
    ("11 línea repetida sin contexto → error", PY, "x = 1", "x = 2", {}, ("error", "2 veces")),
    ("12 línea repetida + all", PY, "x = 1", "x = 2", {"all": True}, ("exact", PY.replace("x = 1", "x = 2"))),
    ("13 repetida desambiguada con before", PY, "x = 1", "x = 2", {"before": "def b():"}, ("exact", PY.replace("def b():\n    x = 1", "def b():\n    x = 2"))),
    ("14 repetida desambiguada con after", PY, "return x", "return -x", {"after": "def b():"}, ("exact", PY.replace("return x\n\n\ndef b", "return -x\n\n\ndef b"))),
    ("15 repetida (sin espacios) → error", "  a = 1\nb\n\ta = 1\n", "a = 1", "a = 2", {}, ("error", "veces")),
    ("16 no existe → error con pista", PY, "def c():\n    y = 1", "def c():\n    y = 2", {}, ("error", "no se encontró")),
    ("17 find vacío", PY, "", "x", {}, ("error", "vacío")),
    ("18 find igual a replace", PY, "x = 1", "x = 1", {}, ("error", "iguales")),
    ("19 solo espacios en blanco", PY, "   \n  ", "x", {}, ("error", "")),
    ("20 aproximado: una palabra distinta", "def total(items):\n    suma = sum(items)\n    return suma\n", "def total(items):\n    suma = sum(item)\n    return suma",
     "def total(items):\n    return sum(items)", {}, ("fuzzy", "def total(items):\n    return sum(items)\n")),
    ("21 aproximado: dos trozos casi iguales → error", "if a:\n    foo(1)\n    bar(2)\n\nif b:\n    foo(1)\n    bar(2)\n", "if q:\n    foo(1)\n    bar(2)", "x", {}, ("error", "")),
    ("22 aproximado no se aplica con una sola línea", "alpha = 1\n", "alpha = 2", "alpha = 3", {}, ("error", "no se encontró")),
    ("23 aproximado: demasiado distinto → error", "def f():\n    return 1\n", "def g(x, y):\n    return x * y", "x", {}, ("error", "")),
    ("24 conserva la falta de salto final", "a\nb", "a\nb", "A\nB", {}, ("exact", "A\nB")),
    ("25 conserva el salto final en modo tolerante", "  a\n  b\n", "a\nb", "A\nB", {}, ("ws", "  A\n  B\n")),
    ("26 sustitución multilínea re-sangrada", PY, "x = 1\n    return x\n\n\ndef b", "x = 10\n    y = 2\n    return x + y\n\n\ndef b", {},
     ("exact", PY.replace("x = 1\n    return x\n\n\ndef b", "x = 10\n    y = 2\n    return x + y\n\n\ndef b"))),
    ("27 borrar un trozo (replace vacío)", "a\nb\nc\n", "b\n", "", {}, ("exact", "a\nc\n")),
    ("28 acentos y unicode", "título = 'ñandú'\nprint(título)\n", "título = 'ñandú'", "título = 'ñu'", {}, ("exact", "título = 'ñu'\nprint(título)\n")),
    ("29 sangría mixta en una sola línea del archivo", "if x:\n \tfoo()\n", "if x:\n    foo()", "if x:\n    bar()", {}, ("ws", "if x:\n \tbar()\n")),     # conserva la sangría REAL del archivo, rara o no
    ("30 dos bloques idénticos con all en modo tolerante", "  a = 1  \nz\n  a = 1\n", "a = 1", "a = 2", {"all": True}, ("exact", "  a = 2  \nz\n  a = 2\n")),
]


@pytest.mark.parametrize("cid,texto,find,repl,kw,esperado", CASES, ids=[c[0] for c in CASES])
def test_banco_de_edicion(cid, texto, find, repl, kw, esperado):
    kind, valor = esperado
    if kind == "error":
        with pytest.raises(EditError) as ei:
            apply_edit(texto, find, repl, **kw)
        assert valor in str(ei.value)
        return
    r = apply_edit(texto, find, repl, **kw)
    assert r.strategy == kind, (cid, r.strategy)
    assert r.text == valor, (cid, repr(r.text))


def test_resumen_del_banco():
    ok = 0
    for _cid, texto, find, repl, kw, esperado in CASES:
        try:
            r = apply_edit(texto, find, repl, **kw)
            ok += esperado[0] != "error" and r.strategy == esperado[0] and r.text == esperado[1]
        except EditError:
            ok += esperado[0] == "error"
    assert len(CASES) == 30 and ok == 30


def test_la_pista_aparece_al_fallar():
    with pytest.raises(EditError) as ei:
        apply_edit("def a():\n    x = 1\n    return x\n", "def a():\n    x = 1\n    return y + zzz + qqq", "z")
    assert "Lo más parecido" in str(ei.value)


def test_aproximado_informa_de_la_similitud_y_la_herramienta_lo_dice():
    r = apply_edit("def total(items):\n    suma = sum(items)\n    return suma\n", "def total(items):\n    suma = sum(item)\n    return suma", "x\ny")
    assert r.strategy == "fuzzy" and 0.9 <= r.similarity < 1.0 and r.tolerant


def test_bloques_search_replace_se_parsean_y_se_aplican_todo_o_nada():
    resp = ("Cambio:\n<<<<<<< SEARCH\nx = 1\n=======\nx = 2\n>>>>>>> REPLACE\n"
            "y luego\n<<<<<<< SEARCH\nreturn x + 1\n=======\nreturn x * 2\n>>>>>>> REPLACE\n")
    bl = parse_search_replace(resp)
    assert bl == [("x = 1", "x = 2"), ("return x + 1", "return x * 2")]
    nuevo, rs = apply_blocks(PY.replace("x = 1\n    return x\n\n\ndef b():\n    x = 1", "x = 1\n    return x\n\n\ndef b():\n    z = 1"), bl)
    assert "x = 2" in nuevo and "return x * 2" in nuevo and len(rs) == 2
    with pytest.raises(EditError):                      # el segundo bloque no existe → no se aplica ninguno (el original queda intacto)
        apply_blocks(PY, [("x = 1", "x = 2"), ("no existe en absoluto aqui", "q")])


def test_parse_search_replace_ignora_basura():
    assert parse_search_replace("") == [] and parse_search_replace("solo texto") == []
    assert parse_search_replace("<<<<<<< SEARCH\nsin cierre") == []


# ── la herramienta edit_file usa el aplicador y avisa de lo que hizo ─────────────────────────────────
def _ctx(tmp_path):
    from app.agent.tools import ToolContext
    from app.core.workspace import Workspace
    return ToolContext(workspace=Workspace(tmp_path))


def _run(tmp_path, **a):
    from app.agent.registry import build_registry
    reg = build_registry(memory=False)
    return reg.run("edit_file", a, _ctx(tmp_path)) if hasattr(reg, "run") else reg.get("edit_file").handler(_ctx(tmp_path), a)


def test_tool_edit_file_tolerante_lo_dice(tmp_path):
    (tmp_path / "a.py").write_text("def f():\n\treturn 1\n")
    out = _run(tmp_path, path="a.py", find="def f():\n    return 1", replace="def f():\n    return 2")
    assert "coincidencia tolerante: ws" in out
    assert (tmp_path / "a.py").read_text() == "def f():\n\treturn 2\n"


def test_tool_edit_file_exacto_no_anade_aviso(tmp_path):
    (tmp_path / "a.txt").write_text("hola mundo\n")
    out = _run(tmp_path, path="a.txt", find="mundo", replace="Pau")
    assert "tolerante" not in out and (tmp_path / "a.txt").read_text() == "hola Pau\n"


def test_tool_edit_file_ambiguo_falla_y_no_toca_el_archivo(tmp_path):
    from app.agent.tools import ToolError
    (tmp_path / "a.txt").write_text("x\nx\n")
    with pytest.raises(ToolError, match="2 veces"):
        _run(tmp_path, path="a.txt", find="x", replace="y")
    assert (tmp_path / "a.txt").read_text() == "x\nx\n"


def test_tool_edit_file_archivo_cambiado_entre_lectura_y_escritura(tmp_path):
    from app.agent.tools import ToolError, _edit_file
    (tmp_path / "a.txt").write_text("uno\n")
    ctx = _ctx(tmp_path)
    ws = ctx.workspace
    real_read, n = ws.read, {"k": 0}

    def read_con_carrera(path, *a, **k):
        v = real_read(path, *a, **k)
        n["k"] += 1
        if n["k"] == 1:                                         # justo después de la primera lectura otro proceso escribe
            (tmp_path / "a.txt").write_text("uno\ncolado por otro\n")
        return v
    ws.read = read_con_carrera
    with pytest.raises(ToolError, match="cambió"):
        _edit_file(ctx, {"path": "a.txt", "find": "uno", "replace": "dos"})
    assert (tmp_path / "a.txt").read_text() == "uno\ncolado por otro\n"          # no se pisó lo del otro proceso
