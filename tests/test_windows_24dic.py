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
