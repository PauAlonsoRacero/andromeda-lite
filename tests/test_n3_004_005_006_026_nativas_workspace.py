"""N3-004/005/006/026 — herramientas nativas: una sola raíz (la central), lectura mediada e incremental, borrado de carpeta
reversible y copia de carpetas sin seguir enlaces."""
import asyncio
import os
import sys

import pytest

from app.core.workspace import Workspace, WorkspaceError
from app.mcp import builtin_tools as bt


@pytest.fixture
def entorno(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    monkeypatch.delenv("ANDROMEDA_WORKSPACE", raising=False)
    home = tmp_path / "home"
    (home / "Desktop").mkdir(parents=True)
    monkeypatch.setattr("pathlib.Path.home", classmethod(lambda cls: home))
    return tmp_path, home


def run(coro):
    return asyncio.run(coro)


# ── N3-004 ──────────────────────────────────────────────────────────────────
def test_raiz_nativa_es_la_central_y_no_home_ni_desktop(entorno):
    from app.core.workspace import get_workspace_root
    _, home = entorno
    raiz = bt._root()
    assert raiz == get_workspace_root()
    assert raiz != home and raiz != home / "Desktop"          # nunca se amplía en silencio a HOME/Desktop


def test_raiz_nativa_respeta_la_carpeta_elegida(entorno, monkeypatch):
    tmp, home = entorno
    elegida = home / "Proyectos"
    elegida.mkdir()
    from app.core import workspace as w
    w.set_workspace_choice(str(elegida))
    assert bt._root() == elegida.resolve()
    run(bt.call_builtin("write_file", {"path": "x.txt", "content": "hola"}))
    assert (elegida / "x.txt").read_text() == "hola"


def test_sin_desktop_no_cae_a_home(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "d"))
    monkeypatch.delenv("ANDROMEDA_WORKSPACE", raising=False)
    home = tmp_path / "h"
    home.mkdir()
    monkeypatch.setattr("pathlib.Path.home", classmethod(lambda cls: home))
    assert bt._root() != home.resolve()


# ── N3-005 ──────────────────────────────────────────────────────────────────
def test_read_file_no_lee_historial_ni_papelera(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "w"))
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "d"))
    w = tmp_path / "w"
    for d in (".andromeda_history", ".andromeda_trash"):
        (w / d).mkdir(parents=True)
        (w / d / "canario.txt").write_text("CANARIO-SECRETO")
        r = run(bt.call_builtin("read_file", {"path": f"{d}/canario.txt"}))
        assert r.is_error and "CANARIO" not in r.text + r.error_msg


def test_read_file_no_lee_zona_sensible_desde_raiz_amplia(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / ".ssh").mkdir(parents=True)
    (home / ".ssh" / "id_x").write_text("CANARIO-SSH")
    monkeypatch.setattr("pathlib.Path.home", classmethod(lambda cls: home))
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(home))       # raíz amplia (la carpeta personal)
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "d"))
    r = run(bt.call_builtin("read_file", {"path": ".ssh/id_x"}))
    assert r.is_error and "CANARIO" not in r.text + r.error_msg


def test_read_file_grande_no_se_carga_entero_y_rangos_son_incrementales(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "w"))
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "d"))
    (tmp_path / "w").mkdir()
    f = tmp_path / "w" / "grande.txt"
    f.write_text("".join(f"linea {i}\n" for i in range(1, 50001)), encoding="utf-8")
    llamadas = []
    orig = type(f).read_text
    monkeypatch.setattr(type(f), "read_text", lambda self, *a, **k: (llamadas.append(self), orig(self, *a, **k))[1])
    r = run(bt.call_builtin("read_file", {"path": "grande.txt"}))
    assert not r.is_error and len(r.text) <= 10000 and r.text.startswith("linea 1\n")
    r = run(bt.call_builtin("read_file", {"path": "grande.txt", "offset": 49990, "limit": 5}))
    assert r.text.splitlines()[0] == "[líneas 49990-49994 de 50000]" and "linea 49990" in r.text and "linea 49995" not in r.text
    assert not llamadas                                          # ninguna lectura completa con read_text


def test_read_file_supera_cuota_por_archivo(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "w"))
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "d"))
    (tmp_path / "w").mkdir()
    monkeypatch.setattr("app.core.workspace._MAX_FILE_BYTES", 100)
    (tmp_path / "w" / "g.txt").write_text("x" * 500)
    r = run(bt.call_builtin("read_file", {"path": "g.txt"}))
    assert r.is_error and "demasiado grande" in r.error_msg


def test_read_file_inexistente_y_fuera_de_raiz_siguen_dando_error(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "w"))
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "d"))
    (tmp_path / "w").mkdir()
    assert run(bt.call_builtin("read_file", {"path": "no.txt"})).error_msg.startswith("Not found")
    assert run(bt.call_builtin("read_file", {"path": "../fuera.txt"})).is_error


def test_list_files_no_anuncia_papelera_ni_historial(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "w"))
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "d"))
    (tmp_path / "w" / ".andromeda_trash").mkdir(parents=True)
    (tmp_path / "w" / ".andromeda_history").mkdir()
    (tmp_path / "w" / "a.txt").write_text("a")
    assert run(bt.call_builtin("list_files", {})).text == "a.txt"


# ── N3-006 ──────────────────────────────────────────────────────────────────
def test_borrar_carpeta_vacia_va_a_la_papelera_y_se_restaura(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "w"))
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "d"))
    (tmp_path / "w" / "vacia").mkdir(parents=True)
    r = run(bt.call_builtin("delete_file", {"path": "vacia"}))
    assert not r.is_error and "trash_id=" in r.text and not (tmp_path / "w" / "vacia").exists()
    tid = r.text.split("trash_id=")[1].rstrip("]")
    Workspace(root=tmp_path / "w").restore(tid)
    assert (tmp_path / "w" / "vacia").is_dir()


def test_borrar_archivo_devuelve_trash_id_y_carpeta_con_contenido_se_rechaza_sin_efecto(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "w"))
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "d"))
    (tmp_path / "w" / "c").mkdir(parents=True)
    (tmp_path / "w" / "c" / "f.txt").write_text("x")
    (tmp_path / "w" / "a.txt").write_text("a")
    assert "trash_id=" in run(bt.call_builtin("delete_file", {"path": "a.txt"})).text
    r = run(bt.call_builtin("delete_file", {"path": "c"}))
    assert r.is_error and (tmp_path / "w" / "c" / "f.txt").exists()


# ── N3-026 ──────────────────────────────────────────────────────────────────
@pytest.fixture
def ws(tmp_path):
    (tmp_path / "w").mkdir()
    return Workspace(root=tmp_path / "w", versions=False), tmp_path


def test_copiar_carpeta_con_enlace_externo_no_copia_el_canario(ws):
    w, tmp = ws
    (tmp / "fuera.txt").write_text("CANARIO-EXTERNO")
    (tmp / "w" / "src").mkdir()
    (tmp / "w" / "src" / "ok.txt").write_text("ok")
    os.symlink(tmp / "fuera.txt", tmp / "w" / "src" / "enlace.txt")
    with pytest.raises(WorkspaceError):
        w.copy("src", "dst")
    assert not (tmp / "w" / "dst").exists()                      # staging descartado, nada a medias
    assert [p.name for p in (tmp / "w").iterdir()] == ["src"]


def test_copiar_carpeta_con_enlace_a_directorio_externo(ws):
    w, tmp = ws
    (tmp / "ext").mkdir()
    (tmp / "ext" / "s.txt").write_text("CANARIO")
    (tmp / "w" / "src").mkdir()
    os.symlink(tmp / "ext", tmp / "w" / "src" / "dirlink")
    with pytest.raises(WorkspaceError):
        w.copy("src", "dst")
    assert not (tmp / "w" / "dst").exists()


def test_copiar_carpeta_normal_sigue_funcionando(ws):
    w, tmp = ws
    (tmp / "w" / "src" / "sub").mkdir(parents=True)
    (tmp / "w" / "src" / "sub" / "a.txt").write_text("a")
    (tmp / "w" / "src" / "b.bin").write_bytes(b"\x00\x01")
    (tmp / "w" / "src" / ".andromeda_trash").mkdir()
    w.copy("src", "dst")
    assert (tmp / "w" / "dst" / "sub" / "a.txt").read_text() == "a"
    assert (tmp / "w" / "dst" / "b.bin").read_bytes() == b"\x00\x01"
    assert not (tmp / "w" / "dst" / ".andromeda_trash").exists()
    assert [p.name for p in (tmp / "w").iterdir() if p.name.startswith(".")] == []


@pytest.mark.parametrize("limite,valor,pasos", [("_MAX_COPY_ENTRIES", 3, 6), ("_MAX_COPY_BYTES", 5, 3), ("_MAX_COPY_DEPTH", 2, 5)])
def test_copiar_carpeta_respeta_topes_y_limpia(ws, monkeypatch, limite, valor, pasos):
    w, tmp = ws
    d = tmp / "w" / "src"
    for i in range(pasos):
        d = d / f"n{i}"
    d.mkdir(parents=True)
    for i in range(pasos):
        (tmp / "w" / "src" / f"f{i}.txt").write_text("123456")
    monkeypatch.setattr(f"app.core.workspace.{limite}", valor)
    with pytest.raises(WorkspaceError):
        w.copy("src", "dst")
    assert not (tmp / "w" / "dst").exists() and not [p for p in (tmp / "w").iterdir() if p.name.startswith(".")]
