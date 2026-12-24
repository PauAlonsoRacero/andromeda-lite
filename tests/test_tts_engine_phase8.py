import ast
from pathlib import Path

import pytest

from app.media import tts_engine as te
from app.media import tts_neural as t


def test_every_engine_declares_license_and_runs_external():
    for e in te.ENGINES.values():
        assert e.id and e.license
    assert te.ENGINES["piper"].external_process is True


def test_pick_falls_back_to_system_without_engine(tmp_path):
    assert te.pick(tmp_path).id == "system"


def test_piper_engine_uses_installed_binary(tmp_path):
    exe = t.engine_dir(tmp_path) / ("piper.exe" if __import__("sys").platform == "win32" else "piper")
    exe.parent.mkdir(parents=True)
    exe.write_text("#!/bin/sh\n")
    assert te.pick(tmp_path).id == "piper"


def test_system_engine_never_synthesizes_on_server(tmp_path):
    with pytest.raises(RuntimeError):
        te.ENGINES["system"].synthesize(tmp_path, "x", "hola")


def test_no_gpl_python_package_is_imported_by_the_tts_code():
    """Piper va como proceso externo: ningún módulo de voz importa paquetes enlazados con espeak/piper."""
    for f in ("tts_neural.py", "tts_engine.py"):
        tree = ast.parse((Path(te.__file__).parent / f).read_text())
        mods = {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)} | {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        assert not [m for m in mods if "piper" in m.lower() or "espeak" in m.lower() or "phonemizer" in m.lower()], mods


def test_non_commercial_voices_are_flagged_in_catalog():
    """La voz inglesa por defecto tiene una licencia de uso NO comercial según la ficha: debe constar para mostrarla (hallazgo 8.4)."""
    nc = [v for v, d in t.CATALOG.items() if "no comercial" in d["license"].lower() or "non-commercial" in d["license"].lower()]
    assert nc == ["en_US-lessac-medium"]
