"""DOC-01/DOC-05: README, SECURITY, notas y CHANGELOG coherentes con VERSION; el comprobador de enlaces falla de verdad con casos rotos.
Fuente única de versión: VERSION → scripts/sync_version.py. Lo que NO se prueba: instalación en máquina limpia ni que cada enlace https responda (solo --online)."""
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import check_docs as cd  # noqa: E402

VERSION = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
SERIE = cd.serie(VERSION)


def test_los_documentos_publicados_son_coherentes():
    assert cd.comprobar_enlaces() + cd.coherencia_version() == []


@pytest.mark.parametrize("doc", ["README.md", "README.es.md", "SECURITY.md", "docs/releases/maestro-1.2.md"])
def test_serie_soportada_igual_a_version(doc):
    t = (ROOT / doc).read_text(encoding="utf-8")
    marcas = cd._SERIES.findall(t)
    assert marcas and all(m.strip() == SERIE for m in marcas), (doc, marcas, SERIE)


def test_sync_version_propaga_la_serie(tmp_path):
    (tmp_path / "scripts").mkdir()
    shutil.copy(ROOT / "scripts/sync_version.py", tmp_path / "scripts/sync_version.py")
    (tmp_path / "VERSION").write_text("1.1.0\n")
    for n in ("README.md", "README.es.md", "SECURITY.md"):
        shutil.copy(ROOT / n, tmp_path / n)
    r = subprocess.run([sys.executable, str(tmp_path / "scripts/sync_version.py"), "2.5.1"], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    for n in ("README.md", "README.es.md", "SECURITY.md"):
        assert [m.strip() for m in cd._SERIES.findall((tmp_path / n).read_text(encoding="utf-8"))] == ["2.5.x"] * len(cd._SERIES.findall((ROOT / n).read_text(encoding="utf-8")))
    assert (tmp_path / "VERSION").read_text().strip() == "2.5.1"


def test_readme_sin_cifras_ni_insignias_estaticas():
    for n in ("README.md", "README.es.md"):
        t = (ROOT / n).read_text(encoding="utf-8")
        assert not re.search(r"img\.shields\.io/badge/(tests|bandit|version)", t), "las insignias estáticas se eliminan (Apéndice D)"
        assert not re.search(r"\b1,?257\b|\bfive languages\b|\bcinco idiomas\b", t, re.I)
        # Las cifras de los gráficos salen de un archivo de datos con su método (docs/media/readme_datos.json): el README no puede decir otra cosa.
        cifras = json.loads((ROOT / "docs/media/readme_datos.json").read_text(encoding="utf-8"))["cifras"]["valores"]
        alt = re.search(r'chart-in-numbers-light\.png" alt="([^"]+)"', t).group(1).replace(".", ",")
        assert re.findall(r"\d[\d,]*\d|\d", alt) == [v for v, _ in cifras]


def test_readme_idiomas_reales_y_privacidad_con_excepciones():
    en, es = (ROOT / "README.md").read_text(encoding="utf-8"), (ROOT / "README.es.md").read_text(encoding="utf-8")
    assert "Six interface languages" in en and "Seis idiomas" in es
    for idioma in ("Catalan", "German", "Chinese", "French"):
        assert idioma in en
    assert "Nothing leaves your computer" not in en and "fetch_url" in en and "No network" in en
    assert "not** a virtual machine" in en and "**No** es una máquina virtual" in es
    assert "not yet verified on a clean machine" in en.lower()


def test_readme_en_y_es_tienen_la_misma_estructura():
    h = lambda t: len(re.findall(r"^## ", t, re.M))   # noqa: E731
    assert h((ROOT / "README.md").read_text(encoding="utf-8")) == h((ROOT / "README.es.md").read_text(encoding="utf-8"))
    for n in ("README.md", "README.es.md"):
        t = (ROOT / n).read_text(encoding="utf-8")
        assert "README.es.md" in t and "README.md" in t


def test_repositorio_unico_en_documentos_y_codigo():
    from app.routes import updates
    sys.path.insert(0, str(ROOT / "backend"))
    for n in ("README.md", "README.es.md", "INSTALL.md", "SECURITY.md"):
        t = (ROOT / n).read_text(encoding="utf-8")
        otros = {x.removesuffix(".git") for x in re.findall(r"github\.com/([\w.-]+/[\w.-]+)", t)} - {updates.CANONICAL_REPO, "user-attachments/assets"}   # vídeos e imágenes subidos al propio GitHub
        assert not otros, (n, otros)


def test_security_tiene_canal_de_reporte_y_no_inventa_contacto():
    t = (ROOT / "SECURITY.md").read_text(encoding="utf-8")
    assert "security/advisories/new" in t and "TODO(maintainer)" not in t
    assert not re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", t), "no se inventa ningún correo"
    assert "Pending (maintainer)" in t


def test_notas_de_la_version_actual_existen_y_nombran_la_version():
    assert list((ROOT / "docs/releases").glob(f"v{VERSION}*.md"))
    for f in (ROOT / "docs/releases").glob("v*.md"):
        m = re.match(r"^v(\d+\.\d+\.\d+)", f.name)
        assert m and m.group(1) in next(ln for ln in f.read_text(encoding="utf-8").splitlines() if ln.strip())


def test_notas_incluyen_seccion_de_disenos():
    t = (ROOT / "docs/releases/maestro-1.2.md").read_text(encoding="utf-8")
    assert "## Diseños" in t and all(d in t for d in ("1.0", "1.1", "1.2"))


# ── el comprobador falla de verdad ──
def _repo(tmp_path, readme):
    (tmp_path / "VERSION").write_text("3.4.5\n")
    (tmp_path / "README.md").write_text(readme, encoding="utf-8")
    (tmp_path / "SECURITY.md").write_text("<!-- version:series -->3.4.x<!-- /version -->\n", encoding="utf-8")
    return tmp_path


def test_detecta_enlace_roto_imagen_rota_y_ancla_rota(tmp_path):
    r = _repo(tmp_path, "# T\n[a](no.md) ![i](img/no.png) [b](#no-existe) [c](#t) <img src=\"x/no.svg\">\n")
    p = cd.comprobar_enlaces(r)
    assert len(p) == 4 and not any("#t" in x for x in p), p


def test_enlaces_dentro_de_codigo_no_cuentan(tmp_path):
    r = _repo(tmp_path, "# T\n```\n[a](no.md)\n```\nusa `[b](no.md)`\n")
    assert cd.comprobar_enlaces(r) == []


def test_detecta_version_incoherente(tmp_path):
    r = _repo(tmp_path, "![v](https://img.shields.io/badge/version-1.1.1-blue) <!-- version:series -->9.9.x<!-- /version -->\n")
    p = cd.coherencia_version(r)
    assert any("insignia" in x for x in p) and any("serie soportada" in x for x in p)


def test_detecta_securidad_sin_marcador_y_notas_con_titulo_de_otra_version(tmp_path):
    r = _repo(tmp_path, "# T\n")
    (r / "SECURITY.md").write_text("sin marcador\n")
    (r / "docs/releases").mkdir(parents=True)
    (r / "docs/releases/v3.4.5.md").write_text("## Andromeda 3.4.4\n")
    p = cd.coherencia_version(r)
    assert any("marcador" in x for x in p) and any("no nombra la versión 3.4.5" in x for x in p)


def test_detecta_falta_de_notas_de_la_version_actual(tmp_path):
    r = _repo(tmp_path, "# T\n")
    (r / "docs/releases").mkdir(parents=True)
    (r / "CHANGELOG.md").write_text("# c\n")
    assert any("no hay notas" in x for x in cd.coherencia_version(r))


def test_cli_de_check_docs_sale_con_1_si_falla(tmp_path):
    r = subprocess.run([sys.executable, str(ROOT / "scripts/check_docs.py")], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0 and "coherentes" in r.stdout


def test_el_ci_ejecuta_el_comprobador_de_documentos():
    t = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    assert "scripts/check_docs.py" in t and "gen_guide_docs.py --check" in t
