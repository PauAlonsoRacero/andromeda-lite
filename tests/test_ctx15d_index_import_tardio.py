"""CTX-15D-4: el índice de código (IX-02) ve las llamadas a nombres importados DENTRO de una función (imports tardíos)."""
from app.code import index_py
from app.code.index_store import CodeIndex


def _proyecto(tmp_path):
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "__init__.py").write_text("")
    (tmp_path / "app" / "iva.py").write_text("def calcular_iva(base):\n    return base * 0.21\n")
    (tmp_path / "app" / "factura.py").write_text(
        "def tardio(x):\n    from app.iva import calcular_iva\n    return calcular_iva(x)\n\n\n"
        "def con_alias(x):\n    from app.iva import calcular_iva as civa\n    return civa(x)\n\n\n"
        "def modulo(x):\n    import app.iva\n    return app.iva.calcular_iva(x)\n\n\n"
        "def local_de_verdad(x):\n    calcular_iva = lambda b: b\n    return calcular_iva(x)\n")
    return tmp_path


def test_el_extractor_emite_la_llamada_tras_import_tardio():
    p = index_py.parse("def f(x):\n    from app.iva import calcular_iva\n    return calcular_iva(x)\n")
    assert any(r.name == "calcular_iva" and r.kind == "call" and r.encl == "f" for r in p.refs)


def test_un_nombre_local_asignado_sigue_siendo_local():
    p = index_py.parse("def f(x):\n    calcular_iva = lambda b: b\n    return calcular_iva(x)\n")
    assert not any(r.name == "calcular_iva" for r in p.refs)


def test_llamadores_incluye_imports_tardios_y_alias(tmp_path):
    root = _proyecto(tmp_path)
    ix = CodeIndex(root, db_path=tmp_path / "ix.db")
    try:
        ix.update()
        quien = {(c["in"], c["target"], c["conf"]) for c in ix.callers("calcular_iva")}
        assert ("tardio", "app/iva.py::calcular_iva", "extraida") in quien
        assert ("modulo", "app/iva.py::calcular_iva", "extraida") in quien or any(c[0] == "modulo" for c in quien)
        assert not any(c[0] == "local_de_verdad" for c in quien)
        alias = {(c["in"], c["target"]) for c in ix.callers("civa")}
        assert ("con_alias", "app/iva.py::calcular_iva") in alias
    finally:
        ix.close()
