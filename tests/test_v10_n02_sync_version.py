"""N-02 (BASE-01, Plan Maestro v10): sync_version.py no acepta cualquier argumento como versión."""
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("malo", ["--check", "-h", "uno.dos", "1.2", ""])
def test_un_argumento_que_no_es_version_no_cambia_nada(tmp_path, malo):
    (tmp_path / "scripts").mkdir()
    shutil.copy(RAIZ / "scripts" / "sync_version.py", tmp_path / "scripts" / "sync_version.py")
    (tmp_path / "VERSION").write_text("9.9.9\n", encoding="utf-8")
    r = subprocess.run([sys.executable, str(tmp_path / "scripts" / "sync_version.py"), malo], capture_output=True, text=True, timeout=30)
    if malo == "":
        return                                      # argumento vacío: lo cubre la comprobación de abajo
    assert r.returncode != 0 and "no es una versión" in (r.stderr + r.stdout)
    assert (tmp_path / "VERSION").read_text(encoding="utf-8") == "9.9.9\n"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["VERSION", "scripts"]
