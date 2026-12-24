"""Límites de entrada, robustez de disco y cobertura del CI."""
import logging
import os
import stat
import tempfile
from pathlib import Path

logging.disable(logging.CRITICAL)

ROOT = Path(__file__).resolve().parent.parent


# ── Límites de entrada ─────────────────────────────────────────────────────

def test_prompt_has_a_maximum_length():
    """Sin tope, un pegado accidental de 50 MB cuelga la aplicación."""
    from app.models.schemas import ChatRequest
    campo = ChatRequest.model_fields["prompt"]
    limites = [m for m in campo.metadata if hasattr(m, "max_length")]
    assert limites, "el prompt no tiene límite máximo"


def test_oversized_prompt_is_rejected(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    from fastapi.testclient import TestClient
    from app import create_app
    with TestClient(create_app()) as c:
        r = c.post("/api/chat", json={"prompt": "x" * 150_000, "stream": False})
        assert r.status_code == 422
        # y un prompt normal sigue funcionando
        assert c.post("/api/chat",
                      json={"prompt": "hola", "stream": False}).status_code == 200


# ── Robustez de disco ──────────────────────────────────────────────────────

def _readonly_dir():
    d = tempfile.mkdtemp()
    os.chmod(d, stat.S_IRUSR | stat.S_IXUSR)
    return d


def test_rag_survives_unwritable_disk():
    """Perder la persistencia es molesto; perder la petición del usuario, peor."""
    from app.rag.bm25 import BM25Index
    d = _readonly_dir()
    try:
        idx = BM25Index(os.path.join(d, "sub", "rag.json"))
        idx.add_document("x", "contenido de prueba indexable")
        assert idx.query("contenido prueba"), "el índice quedó inutilizable"
    finally:
        os.chmod(d, stat.S_IRWXU)


def test_memory_profile_survives_unwritable_disk():
    from app.memory.profile import MemoryProfile
    d = _readonly_dir()
    try:
        p = MemoryProfile(os.path.join(d, "sub", "perfil.json"))
        p.set_manual("dato de prueba")          # no debe lanzar
    finally:
        os.chmod(d, stat.S_IRWXU)


# ── Cobertura del CI ───────────────────────────────────────────────────────

def _ci(archivo="ci.yml"):
    import yaml
    return yaml.safe_load((ROOT / ".github/workflows" / archivo).read_text(encoding="utf-8"))


def _sistemas(trabajo):
    """Dónde se ejecuta: la matriz de ci.yml más ci-macos.yml, que va aparte porque GitHub lo deja a menudo sin máquina."""
    return [i["os"] for i in _ci()["jobs"][trabajo]["strategy"]["matrix"]["include"]] + [_ci("ci-macos.yml")["jobs"][trabajo]["runs-on"]]


def test_ci_tests_on_all_three_platforms():
    """El producto es una app de escritorio para macOS y Windows, pero el CI
    solo probaba en Linux. Todos los fallos de empaquetado aparecieron en la
    máquina del usuario porque en Linux ni siquiera existen."""
    sistemas = _sistemas("test-backend")
    for s in ("ubuntu-latest", "macos-latest", "windows-latest"):
        assert s in sistemas, f"el CI no prueba en {s}"


def test_ci_verifies_the_desktop_build():
    sistemas = _sistemas("build-desktop")
    assert "macos-latest" in sistemas and "windows-latest" in sistemas


def test_ci_checks_pyobjc_on_macos():
    """Sin pyobjc la app se genera pero no abre, y falla en silencio."""
    ci = (ROOT / ".github/workflows/ci-macos.yml").read_text(encoding="utf-8")
    assert "pyobjc" in ci
    assert "import objc" in ci


def test_macos_se_comprueba_en_los_mismos_casos_y_sin_perdonar_fallos():
    ci, mac = _ci(), _ci("ci-macos.yml")
    assert mac[True] == ci[True]                                       # YAML lee `on` como True
    assert "continue-on-error" not in (ROOT / ".github/workflows/ci-macos.yml").read_text(encoding="utf-8")
    for f in ("README.md", "README.es.md"):
        assert "workflows/ci-macos.yml" in (ROOT / f).read_text(encoding="utf-8"), f"{f} no dice que la insignia no cubre macOS"


def test_ci_fails_when_desktop_build_fails():
    """El empaquetado es el producto principal: no puede quedar en informativo."""
    ci = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    # V2-CI-01: el resumen depende de build-desktop y scripts/ci_summary.py falla con cualquier resultado distinto de «success»
    import re
    m = re.search(r"summary:.*?needs:\s*\[([^\]]*)\]", ci, re.S)
    assert m and "build-desktop" in m.group(1)
    assert "ci_summary.py" in ci and "toJSON(needs)" in ci
