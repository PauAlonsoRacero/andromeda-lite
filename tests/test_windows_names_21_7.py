"""21.7 — nombres especiales de Windows en el validador de rutas (la función es pura; el efecto real solo se valida en un Windows real)."""
import pytest

from app.core.workspace import windows_name_problem


@pytest.mark.parametrize("n", ["CON", "con.txt", "NUL", "aux.log", "COM1", "lpt9.dat", "a.txt ", "informe.", "a.txt:secreto", "C:x"])
def test_rechaza(n):
    assert windows_name_problem(n)


@pytest.mark.parametrize("n", ["console.txt", "notas.md", "com10.txt", "icono", "my.file.txt", "lpt0", ".gitignore"])
def test_acepta(n):
    assert windows_name_problem(n) is None
