"""DBG W0 (maestro ver4.2 §7.1): cambios mecánicos de bajo riesgo. Cada prueba falla sin su cambio."""
import json
import subprocess
from pathlib import Path

import pytest
import yaml

RAIZ = Path(__file__).resolve().parents[1]


def _on(ci):
    return ci.get("on") or ci.get(True)


# ── DBG-015: cobertura y cachés fuera del repositorio ───────────────────────────────────────────────────────────
def test_dbg015_gitignore_cubre_cobertura_y_caches():
    gi = (RAIZ / ".gitignore").read_text(encoding="utf-8").splitlines()
    for patron in (".coverage", ".coverage.*", "coverage.xml", "htmlcov/", ".ruff_cache/", ".mypy_cache/"):
        assert patron in gi, patron


def test_dbg015_ningun_coverage_versionado():
    try:
        r = subprocess.run(["git", "ls-files"], cwd=RAIZ, capture_output=True, text=True, check=True).stdout.splitlines()
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("sin git")
    assert not [f for f in r if Path(f).name.startswith(".coverage") or f.startswith("htmlcov/")]


# ── DBG-005: disparadores del CI ────────────────────────────────────────────────────────────────────────────────
def test_dbg005_ci_en_release_y_etiquetas():
    on = _on(yaml.safe_load((RAIZ / ".github/workflows/ci.yml").read_text(encoding="utf-8")))
    assert {"main", "beta-*", "release/*"} <= set(on["push"]["branches"])
    assert "v*" in on["push"]["tags"]
    assert "workflow_dispatch" in on


# ── DBG-011: un único límite de cuerpo (BodyLimitMiddleware) ────────────────────────────────────────────────────
def test_dbg011_security_middleware_ya_no_duplica_el_limite():
    src = (RAIZ / "backend/app/middleware_security.py").read_text(encoding="utf-8")
    assert "_body_limit_for" not in src and "int(cl) >" not in src


def test_dbg011_body_limit_esta_registrado():
    src = (RAIZ / "backend/app/__init__.py").read_text(encoding="utf-8")
    assert "app.add_middleware(BodyLimitMiddleware)" in src


# ── DBG-020: .env.example seguro por defecto y marcador ignorado ────────────────────────────────────────────────
def test_dbg020_env_example_sin_development_ni_repo_marcador_activos():
    lineas = [ln.strip() for ln in (RAIZ / ".env.example").read_text(encoding="utf-8").splitlines()]
    assert not any(ln.startswith("ANDROMEDA_ENVIRONMENT=") for ln in lineas)
    assert not any(ln.startswith("ANDROMEDA_GITHUB_REPO=") for ln in lineas)


def test_dbg020_repo_marcador_se_ignora_con_aviso(monkeypatch, caplog):
    from app.routes import updates
    monkeypatch.setenv("ANDROMEDA_ENVIRONMENT", "development")            # incluso en desarrollo el marcador no vale
    monkeypatch.setenv("ANDROMEDA_GITHUB_REPO", "YOUR_USER/andromeda-lite")
    with caplog.at_level("WARNING", logger="andromeda.updates"):
        assert updates.repo() == updates.CANONICAL_REPO
    assert any("marcador" in r.getMessage() for r in caplog.records)
    monkeypatch.setenv("ANDROMEDA_GITHUB_REPO", "alguien/otro-repo")        # un repo real sí se respeta en desarrollo
    assert updates.repo() == "alguien/otro-repo"


# ── DBG-046: fetch_redist exige https y no deja el nombre final ante fallo ──────────────────────────────────────
def _lock(tmp_path, url, sha):
    f = tmp_path / "lock.json"
    f.write_text(json.dumps({"version": "1", "windows": {"url": url, "filename": "x.exe", "sha256": sha}}), encoding="utf-8")
    return f


class _Resp:
    def __init__(self, datos):
        self._d, self._pos = datos, 0

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self, n):
        r, self._pos = self._d[self._pos:self._pos + n], self._pos + n
        return r


def _fetch():
    import importlib.util
    spec = importlib.util.spec_from_file_location("fetch_redist", RAIZ / "scripts/fetch_redist.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_dbg046_rechaza_http(tmp_path):
    m = _fetch()
    with pytest.raises(SystemExit, match="https"):
        m.fetch(_lock(tmp_path, "http://x/y.exe", "ab" * 32), "windows", tmp_path / "out", opener=lambda *a, **k: _Resp(b"x"))


def test_dbg046_hash_malo_no_deja_ni_final_ni_parcial(tmp_path):
    m = _fetch()
    with pytest.raises(SystemExit, match="no coincide"):
        m.fetch(_lock(tmp_path, "https://x/y.exe", "ab" * 32), "windows", tmp_path / "out", opener=lambda *a, **k: _Resp(b"hola"))
    assert list((tmp_path / "out").iterdir()) == []


def test_dbg046_excepcion_en_la_descarga_borra_el_parcial(tmp_path):
    m = _fetch()

    class _Rota(_Resp):
        def read(self, n):
            if self._pos:
                raise OSError("corte")
            self._pos = 1
            return b"parcial"
    with pytest.raises(OSError):
        m.fetch(_lock(tmp_path, "https://x/y.exe", "ab" * 32), "windows", tmp_path / "out", opener=lambda *a, **k: _Rota(b""))
    assert list((tmp_path / "out").iterdir()) == []


def test_dbg046_hash_correcto_renombra_al_final(tmp_path):
    import hashlib
    m = _fetch()
    datos = b"contenido"
    r = m.fetch(_lock(tmp_path, "https://x/y.exe", hashlib.sha256(datos).hexdigest()), "windows", tmp_path / "out",
                opener=lambda *a, **k: _Resp(datos))
    assert r.read_bytes() == datos and [p.name for p in (tmp_path / "out").iterdir()] == ["x.exe"]


# ── DBG-047: script de modelos obsoleto retirado ────────────────────────────────────────────────────────────────
def test_dbg047_download_models_retirado_y_sin_referencias_vivas():
    codigo = "\n".join(ln for ln in (RAIZ / "scripts/download-models.sh").read_text(encoding="utf-8").splitlines()
                       if not ln.lstrip().startswith("#"))
    assert "ollama pull" not in codigo and "specialists.yaml" not in codigo and "exit 1" in codigo
    assert "download-models.sh" not in (RAIZ / "scripts/bootstrap.sh").read_text(encoding="utf-8")


# ── DBG-048: sin buildTime fijo en package.json (la fecha de build vive en version.js, sincronizada por sync_version.py) ──
def test_dbg048_package_json_sin_buildtime():
    assert "buildTime" not in json.loads((RAIZ / "frontend/package.json").read_text(encoding="utf-8"))


# ── DBG-018: raíz sin informes ni cuadernos sueltos ─────────────────────────────────────────────────────────────
def test_dbg018_raiz_limpia_y_destinos_existen():
    raiz = {p.name for p in RAIZ.iterdir()}
    assert not [n for n in raiz if n.endswith(".ipynb") or (n.startswith("andromeda-lite-1.2-IMPLEMENTADO-") and n.endswith(".md"))]
    assert "SUBIR-A-GITHUB.md" not in raiz
    assert len(list((RAIZ / "benchmarks/notebooks").glob("*.ipynb"))) == 2
