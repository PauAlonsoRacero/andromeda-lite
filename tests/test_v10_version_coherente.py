"""Renumeración 1.3.0 → 1.2.0: VERSION es la fuente única y todos los sitios que la copian coinciden con ella.

Los sitios: frontend/src/version.js, backend/app/config.py, frontend/package.json y su package-lock (raíz), vscode-extension/package.json,
cli/andromeda_cli.py, la serie de README/SECURITY y las notas de docs/releases. Si cambias VERSION, ejecuta `python scripts/sync_version.py`.
"""
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERSION = (ROOT / "VERSION").read_text(encoding="utf-8").strip()


def _t(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def test_version_con_formato_semver():
    assert re.fullmatch(r"\d+\.\d+\.\d+", VERSION), VERSION


def test_la_primera_release_publicada_es_la_1_2_0():
    """La 1.2 no se había publicado: lo que se numeró 1.3.0 es la 1.2.0. Una subida posterior es decisión consciente (cambia esta línea)."""
    assert VERSION == "1.2.0"


def test_todos_los_sitios_coinciden_con_VERSION():
    assert re.search(r"APP_VERSION = '([^']*)'", _t("frontend/src/version.js")).group(1) == VERSION
    assert re.search(r'app_version: str = Field\(default="([^"]*)"', _t("backend/app/config.py")).group(1) == VERSION
    assert json.loads(_t("frontend/package.json"))["version"] == VERSION
    assert json.loads(_t("vscode-extension/package.json"))["version"] == VERSION
    assert re.search(r'^VERSION\s*= "([^"]*)"', _t("cli/andromeda_cli.py"), re.M).group(1) == VERSION
    lock = json.loads(_t("frontend/package-lock.json"))
    assert lock["version"] == VERSION and lock["packages"][""]["version"] == VERSION


def test_la_app_en_ejecucion_reporta_VERSION():
    sys.path.insert(0, str(ROOT / "backend"))
    from app.config import Settings
    assert Settings().app_version == VERSION


def test_serie_de_readme_y_security():
    serie = ".".join(VERSION.split(".")[:2]) + ".x"
    for n in ("README.md", "README.es.md", "SECURITY.md"):
        marcas = re.findall(r"<!--\s*version:series\s*-->(.*?)<!--\s*/version\s*-->", _t(n), re.S)
        assert marcas and all(m.strip() == serie for m in marcas), (n, marcas)


def test_notas_de_la_release_con_el_nombre_del_tag():
    """El workflow publica docs/releases/v<VERSION>.md (más v<VERSION>-*.md): deben existir y nombrar la versión; ninguna nombra otra serie sin publicar."""
    principal = ROOT / "docs/releases" / f"v{VERSION}.md"
    assert principal.is_file()
    for f in sorted((ROOT / "docs/releases").glob(f"v{VERSION}*.md")):
        titulo = next(ln for ln in f.read_text(encoding="utf-8").splitlines() if ln.strip())
        assert VERSION in titulo, (f.name, titulo)
    assert not list((ROOT / "docs/releases").glob("v1.3*.md")), "quedan notas con la numeración antigua (1.3.x)"
    wf = _t(".github/workflows/release.yml")
    assert 'docs/releases/${GITHUB_REF_NAME}.md' in wf and 'docs/releases/"${GITHUB_REF_NAME}"-*.md' in wf


def test_no_quedan_rastros_de_la_numeracion_antigua_en_los_sitios_versionados():
    for rel in ("VERSION", "frontend/src/version.js", "frontend/package.json", "vscode-extension/package.json", "cli/andromeda_cli.py",
                "backend/app/config.py", "README.md", "README.es.md", "SECURITY.md"):
        assert not re.search(r"(?<![\d.])1\.3\.[0-9x]", _t(rel)), rel
    assert not re.search(r'"version": "1\.3\.0"', "\n".join(_t("frontend/package-lock.json").splitlines()[:12]))
    claude = _t("CLAUDE.md")
    assert "`VERSION` dice 1.3.0" not in claude


def test_evidencias_de_empaquetado_nombran_su_version():
    for f in (ROOT / "release_evidence" / "qa09").glob("*.json"):
        assert json.loads(f.read_text(encoding="utf-8"))["version"] == f.name.split("-")[0], f.name


def test_sync_version_propaga_a_todos_incluido_el_lock(tmp_path):
    for rel in ("scripts/sync_version.py", "frontend/src/version.js", "backend/app/config.py", "frontend/package.json",
                "frontend/package-lock.json", "vscode-extension/package.json", "cli/andromeda_cli.py", "README.md", "README.es.md", "SECURITY.md"):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / rel, tmp_path / rel)
    (tmp_path / "VERSION").write_text("1.0.0\n")
    r = subprocess.run([sys.executable, str(tmp_path / "scripts/sync_version.py"), "7.8.9"], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    t = lambda rel: (tmp_path / rel).read_text(encoding="utf-8")  # noqa: E731
    assert "APP_VERSION = '7.8.9'" in t("frontend/src/version.js")
    assert 'default="7.8.9"' in t("backend/app/config.py")
    assert json.loads(t("frontend/package.json"))["version"] == "7.8.9"
    assert json.loads(t("vscode-extension/package.json"))["version"] == "7.8.9"
    assert 'VERSION     = "7.8.9"' in t("cli/andromeda_cli.py") or re.search(r'^VERSION\s*= "7\.8\.9"', t("cli/andromeda_cli.py"), re.M)
    lock = json.loads(t("frontend/package-lock.json"))
    assert lock["version"] == "7.8.9" and lock["packages"][""]["version"] == "7.8.9"
    # sin argumento: vuelve a leer VERSION (regresión: `re` quedaba como variable local y fallaba)
    r2 = subprocess.run([sys.executable, str(tmp_path / "scripts/sync_version.py")], capture_output=True, text=True, timeout=30)
    assert r2.returncode == 0, r2.stderr
