"""C2: el indexado de proyecto no recorre carpetas excluidas ni bloquea el bucle."""
import inspect

from app.routes import context as ctx


def test_walk_no_entra_en_carpetas_excluidas(tmp_path):
    (tmp_path / "node_modules" / "x").mkdir(parents=True)
    (tmp_path / "node_modules" / "x" / "a.js").write_text("1", encoding="utf-8")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "b.py").write_text("print(1)", encoding="utf-8")
    nombres = [p.name for p in ctx._walk_files(tmp_path)]
    assert nombres == ["b.py"]


def test_index_sync_devuelve_archivos(tmp_path):
    (tmp_path / "a.py").write_text("x = 1", encoding="utf-8")
    files, tokens, skipped = ctx._index_sync(tmp_path)
    assert [f["path"] for f in files] == ["a.py"] and tokens >= 0 and skipped == []


def test_handler_usa_hilo_y_no_rglob():
    src = inspect.getsource(ctx.index_project)
    assert "to_thread" in src and "rglob" not in src
