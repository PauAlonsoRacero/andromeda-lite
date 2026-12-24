"""Fuga de descriptores (24 nov): cada carpeta que usaba un Workspace dejaba abierta su base de versiones (3 fds) para siempre.
En macOS (256 por proceso) la batería y el banco de modelos acababan en «OSError: Too many open files»."""
import os
from pathlib import Path

import pytest

from app.core import version_store as vs


def _fds() -> int:
    d = "/proc/self/fd" if Path("/proc/self/fd").exists() else "/dev/fd"
    return len(os.listdir(d))


def test_muchas_carpetas_no_agotan_descriptores(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    antes = _fds()
    for i in range(80):
        r = tmp_path / f"ws{i}"
        r.mkdir()
        st = vs.store_for(r)
        st.begin("t", str(i), "x")
    assert _fds() - antes <= vs.MAX_ABIERTOS * 3 + 6


def test_un_almacen_cerrado_se_reabre_solo(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    r = tmp_path / "ws"
    r.mkdir()
    st = vs.store_for(r)
    cp = st.begin("t", "1", "x")
    st.close()
    assert st.begin("t", "2", "y") != cp           # sigue funcionando tras cerrarse


@pytest.mark.parametrize("n", [1])
def test_el_banco_de_code_no_escribe_en_los_datos_del_usuario(tmp_path, monkeypatch, n):
    import asyncio
    import json
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    from eval import code_bench as cb
    t = json.loads((Path(__file__).resolve().parents[1] / "eval" / "code_bench_tasks.json").read_text(encoding="utf-8"))
    t = (t.get("tareas", t) if isinstance(t, dict) else t)[0]
    asyncio.run(cb.ejecutar_tarea(t, cb.proveedor_oraculo(t)))
    assert not (tmp_path / "datos" / "versions").exists()
