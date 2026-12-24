"""Casos de Windows que se pueden comprobar en cualquier sistema."""
import pytest
from app.control_plane.thread_worktree import _same_eol
from app.platform_support import cmdline


@pytest.mark.parametrize("texto,esperado", [
    ('python -c "print(1)"', ["python", "-c", "print(1)"]),
    (r"git -C C:\Users\p\repo status", ["git", "-C", r"C:\Users\p\repo", "status"]),
    (r'"C:\Program Files\x.exe" a', [r"C:\Program Files\x.exe", "a"]),
    (r'echo "di \"hola\""', ["echo", 'di "hola"']),
    ("echo 'a b' #c", ["echo", "a b", "#c"])])
def test_trocear_en_windows(texto, esperado):
    assert cmdline.split(texto, windows=True) == esperado


def test_trocear_en_el_resto_es_shlex():
    import shlex
    for x in ('a\\ b "c d"', "x 'y z' #n", 'a "b\\"c"'):
        assert cmdline.split(x, windows=False) == shlex.split(x)
    for w in (True, False):
        assert cmdline.split("cd x && ls", punct=";&|", windows=w) == ["cd", "x", "&&", "ls"]
        with pytest.raises(ValueError):
            cmdline.split('a "b', windows=w)


def test_finales_de_linea_no_son_un_cambio():
    assert _same_eol(b"a\r\nb\r\n", b"a\nb\n") == b"a\r\nb\r\n"
    assert _same_eol(b"a\nb\n", b"a\nb\n") == b"a\nb\n"
    assert _same_eol(b"a\r\n", b"\0\n") == b"\0\n" and _same_eol(None, b"a\n") == b"a\n" and _same_eol(b"a\r\n", None) is None


def test_ruta_para_ensenar(tmp_path):
    import os
    from app.platform_support.paths import display
    assert display(str(tmp_path / "a" / "b.py"), tmp_path) == "a/b.py"
    assert display(os.path.join(os.path.expanduser("~"), "x"), None) == "~/x"
    assert display("pytest -q", tmp_path) == "pytest -q" and display("", None) == ""


def test_tope_de_tamano_sin_dbstat(tmp_path):
    import sqlite3
    from app.data.db import table_storage_bytes

    class SinDbstat(sqlite3.Connection):
        def execute(self, sql, *a):
            if "dbstat" in sql:
                raise sqlite3.OperationalError("no such table: dbstat")
            return super().execute(sql, *a)
    c = sqlite3.connect(tmp_path / "x.db", factory=SinDbstat)
    c.execute("CREATE TABLE t (x)")
    c.execute("INSERT INTO t VALUES (?)", ("a" * 50_000,))
    lleno = table_storage_bytes(c, ("t",))
    c.execute("DELETE FROM t")
    assert lleno > 50_000 > table_storage_bytes(c, ("t",)) > 0


def test_skill_guardada_con_finales_de_windows(tmp_path):
    from app.skills.spec import parse_skill_file
    f = tmp_path / "s" / "SKILL.md"
    f.parent.mkdir()
    f.write_bytes("---\r\nname: s\r\ndescription: Hace algo. Úsala cuando quieras.\r\n---\r\nUno.\r\n\r\nDos.\r\n".encode())
    r = parse_skill_file(f)
    assert not r.errors and "\r" not in str(r)
