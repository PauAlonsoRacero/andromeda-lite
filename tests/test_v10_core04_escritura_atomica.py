"""CORE-04 (Plan Maestro v10): los almacenes JSON no se corrompen si la escritura se interrumpe."""
import json
import os
import re
import threading
from pathlib import Path

import pytest

from app.core import fsutil

RAIZ = Path(__file__).resolve().parents[1]


def test_interrupcion_antes_del_renombrado_no_corrompe(tmp_path, monkeypatch):
    f = tmp_path / "ui_state.json"
    fsutil.atomic_write_json(f, {"tema": "oscuro"})

    def _corte(*a, **k):
        raise KeyboardInterrupt("la app se cierra aquí")
    monkeypatch.setattr(fsutil.os, "replace", _corte)
    with pytest.raises(KeyboardInterrupt):
        fsutil.atomic_write_json(f, {"tema": "claro", "x": "y" * 100_000})
    assert json.loads(f.read_text()) == {"tema": "oscuro"}                   # el contenido anterior sigue entero
    assert [p.name for p in tmp_path.iterdir()] == ["ui_state.json"]         # y no queda basura .tmp


def test_fallo_al_volcar_a_disco_no_corrompe(tmp_path, monkeypatch):
    f = tmp_path / "mcp_state.json"
    fsutil.atomic_write_json(f, {"enabled": {"git": True}})
    monkeypatch.setattr(fsutil.os, "fsync", lambda fd: (_ for _ in ()).throw(OSError("disco lleno")))
    with pytest.raises(OSError):
        fsutil.atomic_write_json(f, {"enabled": {}})
    assert json.loads(f.read_text()) == {"enabled": {"git": True}}
    assert len(list(tmp_path.iterdir())) == 1


def test_objeto_no_serializable_no_toca_el_archivo(tmp_path):
    f = tmp_path / "a.json"
    fsutil.atomic_write_json(f, {"ok": 1})
    with pytest.raises(TypeError):
        fsutil.atomic_write_json(f, {"mal": object()})
    assert json.loads(f.read_text()) == {"ok": 1}


def test_escrituras_simultaneas_no_se_pisan(tmp_path):
    f = tmp_path / "s.json"
    errores = []

    def _w(i):
        try:
            for j in range(30):
                fsutil.atomic_write_json(f, {"hilo": i, "n": j, "relleno": "x" * 5000})
        except Exception as exc:                                              # noqa: BLE001
            errores.append(exc)
    hs = [threading.Thread(target=_w, args=(i,)) for i in range(8)]
    for h in hs:
        h.start()
    for h in hs:
        h.join()
    assert errores == []
    d = json.loads(f.read_text())                                             # siempre un JSON entero y válido
    assert d["n"] == 29 and len(d["relleno"]) == 5000
    assert [p.name for p in tmp_path.iterdir()] == ["s.json"]


def test_leer_modificar_escribir_con_candado_no_pierde_actualizaciones(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    from app.mcp import state
    hs = [threading.Thread(target=state.set_enabled, args=(f"s{i}", True)) for i in range(40)]
    for h in hs:
        h.start()
    for h in hs:
        h.join()
    assert len(state.overrides()) == 40


@pytest.mark.skipif(os.name == "nt", reason="permisos POSIX")
def test_permisos_privados_desde_el_primer_byte(tmp_path):
    f = tmp_path / "cloud_session.json"
    fsutil.atomic_write_json(f, {"token": "t"})
    assert (f.stat().st_mode & 0o777) == 0o600


# Inventario: ningún almacén persistente del usuario vuelve a escribirse con write_text/json.dump directo.
_PERMITIDOS = {
    "backend/app/platform_support/fsutil.py",
    "backend/app/skills/evaluate.py",             # informe de evaluación (se regenera)
    "backend/app/diagnostics/selftest_report.py",   # informe de autoprueba (se regenera)
    "backend/app/media/image_gen.py",             # metadatos junto a una imagen recién generada
    "backend/app/routes/plugins.py",              # se escribe dentro de un plugin recién copiado (instalación entera)
    "backend/app/agent/plan.py",                  # ya usaba mkstemp + replace
    "backend/app/core/first_run.py",              # BOOT-02: solo stdlib (desktop.py lo carga antes que app), mkstemp + fsync + replace
}


def test_sin_escrituras_json_directas_fuera_de_fsutil():
    malos = []
    for f in RAIZ.glob("backend/app/**/*.py"):
        rel = f.relative_to(RAIZ).as_posix()
        if rel in _PERMITIDOS:
            continue
        for n, linea in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            if re.search(r"\.write_text\(json\.dumps\(|json\.dump\(", linea):
                malos.append(f"{rel}:{n}")
    assert malos == [], malos


def test_el_indice_rag_se_guarda_atomico(tmp_path, monkeypatch):
    from app.rag.bm25 import BM25Index
    ix = BM25Index(tmp_path / "rag.json")
    ix.add_document("a", "uno dos tres " * 200)
    antes = (tmp_path / "rag.json").read_bytes()
    monkeypatch.setattr(fsutil.os, "replace", lambda *a: (_ for _ in ()).throw(OSError("corte")))
    ix.add_document("b", "cuatro cinco " * 200)                               # _save captura OSError y avisa
    assert (tmp_path / "rag.json").read_bytes() == antes
    assert BM25Index(tmp_path / "rag.json").stats()
