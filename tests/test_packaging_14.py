"""El instalable de escritorio incluye python-pptx de serie y DuckDB solo como extra opcional (decisión del 30/10): dependencias, spec y locks."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_requirements_de_escritorio_incluyen_pptx_y_no_duckdb():
    reqs = (ROOT / "backend/requirements-desktop.txt").read_text(encoding="utf-8").lower()
    assert re.search(r"^python-pptx~=", reqs, re.M) and not re.search(r"^duckdb~=", reqs, re.M)
    assert re.search(r"^duckdb~=", (ROOT / "backend/requirements-extras.txt").read_text(encoding="utf-8").lower(), re.M)


def test_el_spec_recoge_pptx_y_duckdb_solo_si_se_pide():
    spec = (ROOT / "build_desktop.spec").read_text(encoding="utf-8")
    assert 'for _pkg in ("pptx", "lxml", "xlsxwriter") + _web_packages + _OPT_PKGS:' in spec
    assert 'BUILD_WITH_DUCKDB' in spec and '("duckdb",) if' in spec


def test_los_locks_de_escritorio_fijan_pptx_y_no_duckdb():
    for plat in ("linux", "macos", "windows"):
        lock = (ROOT / f"backend/locks/desktop-{plat}.txt").read_text(encoding="utf-8").lower()
        assert re.search(r"^python-pptx==", lock, re.M) and not re.search(r"^duckdb==", lock, re.M), plat


def test_macos_onnxruntime_se_instala_aparte():
    """onnxruntime 1.23 no tiene wheel para Python 3.14 y 1.24+ pide macOS 14: el lock de macOS no lo fija y el script lo instala aparte."""
    root = Path(__file__).resolve().parent.parent
    lock = (root / "backend/locks/desktop-macos.txt").read_text(encoding="utf-8")
    assert "\nonnxruntime==" not in "\n" + lock
    script = (root / "build_macos_app.command").read_text(encoding="utf-8")
    assert "--no-deps" in script and "--require-hashes" in script and "packaging/onnxruntime-macos.txt" in script
