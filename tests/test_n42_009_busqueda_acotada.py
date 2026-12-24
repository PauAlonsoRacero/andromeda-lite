"""N42-009 — el recorrido de find_files/search_files poda directorios ignorados ANTES de entrar y corta el TRABAJO (no solo el
retorno) con cuotas de entradas/profundidad/tiempo, avisando de que el resultado es incompleto."""
import os

import pytest

from app.agent import tools as T
from app.agent.tools import ToolContext, _find_files, _iter_files, _search_files
from app.core.workspace import Workspace


@pytest.fixture
def ws(tmp_path):
    return Workspace(root=tmp_path.resolve())


def _arbol(root, n_ignorado=30):
    for d in ("src", "docs"):
        (root / d).mkdir()
        for i in range(3):
            (root / d / f"f{i}.txt").write_text(f"contenido {d} {i}")
    nm = root / "node_modules"
    for i in range(n_ignorado):
        (nm / f"pkg{i}").mkdir(parents=True)
        (nm / f"pkg{i}" / "index.js").write_text("x")
    (root / ".git").mkdir()
    (root / ".git" / "HEAD").write_text("ref")


def test_no_entra_en_directorios_ignorados(ws, monkeypatch):
    _arbol(ws.root)
    escaneados = []
    real = os.scandir

    def espia(p):
        escaneados.append(str(p))
        return real(p)
    monkeypatch.setattr(T.os, "scandir", espia)
    rels = sorted(p.relative_to(ws.root).as_posix() for p in _iter_files(ws, ""))
    assert rels == [f"{d}/f{i}.txt" for d in ("docs", "src") for i in range(3)]
    assert not any("node_modules" in e or ".git" in e for e in escaneados)


def test_orden_estable_y_sin_enlaces(ws):
    (ws.root / "b").mkdir(); (ws.root / "a").mkdir()
    (ws.root / "b" / "x.txt").write_text("1"); (ws.root / "a" / "y.txt").write_text("2"); (ws.root / "a.txt").write_text("3")
    os.symlink(ws.root / "a", ws.root / "enlace")
    rels = [p.relative_to(ws.root).as_posix() for p in _iter_files(ws, "")]
    assert rels == ["a/y.txt", "a.txt", "b/x.txt"]


def test_base_dentro_de_un_ignorado_no_devuelve_nada(ws):
    _arbol(ws.root)
    assert list(_iter_files(ws, "node_modules/pkg1")) == []


def test_cuota_de_entradas_corta_el_trabajo_y_avisa(ws, monkeypatch):
    for i in range(200):
        (ws.root / f"f{i:03}.txt").write_text("x")
    monkeypatch.setattr(T, "_WALK_MAX_ENTRIES", 20)
    visitas = []
    real = os.DirEntry
    estado = T._Recorrido()
    n = sum(1 for _ in _iter_files(ws, "", estado))
    assert n <= 20 and estado.visitadas <= 21 and estado.incompleto
    out = _find_files(ToolContext(ws), {"pattern": "*.txt"})
    assert "incompleto" in out.lower()


def test_cuota_de_profundidad(ws, monkeypatch):
    p = ws.root
    for i in range(6):
        p = p / f"d{i}"
        p.mkdir()
        (p / "f.txt").write_text("x")
    monkeypatch.setattr(T, "_WALK_MAX_DEPTH", 2)
    estado = T._Recorrido()
    rels = [q.relative_to(ws.root).as_posix() for q in _iter_files(ws, "", estado)]
    assert rels == ["d0/d1/f.txt", "d0/f.txt"] and estado.incompleto


def test_cuota_de_tiempo(ws, monkeypatch):
    for i in range(50):
        (ws.root / f"f{i}.txt").write_text("x")
    t = iter(range(0, 10_000))
    monkeypatch.setattr(T, "_WALK_MAX_SECONDS", 5)
    monkeypatch.setattr(T.time, "monotonic", lambda: next(t))
    estado = T._Recorrido()
    n = sum(1 for _ in _iter_files(ws, "", estado))
    assert n < 50 and estado.incompleto


def test_find_y_search_siguen_funcionando(ws):
    _arbol(ws.root)
    assert _find_files(ToolContext(ws), {"pattern": "f1.txt"}).splitlines() == ["docs/f1.txt", "src/f1.txt"]
    assert "docs/f2.txt" in _search_files(ToolContext(ws), {"query": "contenido docs 2"})
    assert "incompleto" not in _find_files(ToolContext(ws), {"pattern": "f1.txt"}).lower()
