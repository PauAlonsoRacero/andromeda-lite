"""Ola 5 (L4): arranque sin esperas, suministro (CVE lxml-html-clean, CI, imágenes) y E/S de proyectos acotada."""
from __future__ import annotations

import asyncio
import importlib
import re
import sys
import threading
import time
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]


# ── suministro ────────────────────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("lock", sorted(p.name for p in (RAIZ / "backend/locks").glob("*-*.txt")
                                        if p.name.split("-")[0] in ("server", "desktop", "dev")))
def test_lxml_html_clean_corregido_en_todos_los_locks(lock):
    """CVE-2026-141555: corregido en 0.4.7."""
    m = re.search(r"^lxml-html-clean==([\d.]+)", (RAIZ / "backend/locks" / lock).read_text(encoding="utf-8"), re.M)
    assert m, lock
    assert tuple(int(x) for x in m.group(1).split(".")) >= (0, 4, 7), (lock, m.group(1))


def test_requirements_fijan_el_suelo_y_pytest_timeout():
    assert "lxml-html-clean~=0.4.7" in (RAIZ / "backend/requirements.txt").read_text(encoding="utf-8")
    assert "pytest-timeout" in (RAIZ / "backend/requirements-dev.txt").read_text(encoding="utf-8")
    assert re.search(r"^timeout\s*=\s*\d+", (RAIZ / "pytest.ini").read_text(encoding="utf-8"), re.M)


def test_release_yml_minimo_privilegio_y_sin_instalaciones_sueltas():
    y = (RAIZ / ".github/workflows/release.yml").read_text(encoding="utf-8")
    assert re.search(r"^permissions:\n  contents: read\n", y, re.M), "falta permissions a nivel de workflow"
    assert "pip install bandit" not in y and 'pip install "cyclonedx-bom' not in y
    pips = [ln.strip() for ln in y.splitlines() if ln.strip().removeprefix("python -m ").startswith("pip install") and "--upgrade pip" not in ln]
    assert pips and all("--require-hashes" in ln for ln in pips), pips
    assert "11d5960a326750d5838078e36cf38b85af677262" not in y, "un único SHA de checkout"
    pub = y[y.index("  publish:"):]
    assert "persist-credentials: false" in pub


def test_sin_latest_en_imagenes():
    for f in ("docker-compose.yml", "docker-compose.dev.yml", "deploy/mlflow/docker-compose.mlflow.yml",
              "deploy/monitoring/docker-compose.monitoring.yml", "deploy/k8s/30-backend.yaml", "deploy/k8s/40-frontend.yaml"):
        for ln in (RAIZ / f).read_text(encoding="utf-8").splitlines():
            if ln.strip().startswith("image:"):
                assert ":latest" not in ln and ":" in ln.split("image:")[1], (f, ln)


# ── arranque ──────────────────────────────────────────────────────────────────────────────────────────────────────
def _desktop():
    sys.path.insert(0, str(RAIZ))
    return importlib.import_module("desktop")


def test_wake_ollama_async_no_bloquea(monkeypatch):
    d = _desktop()
    liberar = threading.Event()
    monkeypatch.setattr(d, "wake_ollama", lambda: liberar.wait(5))
    t0 = time.monotonic()
    hilo = d.wake_ollama_async()
    assert time.monotonic() - t0 < 3 and hilo.daemon                    # sin hilo serían 5 s
    liberar.set()
    hilo.join(2)


def test_boot_monitor_sin_esperas_fijas_ni_wake_sincrono():
    src = (RAIZ / "desktop.py").read_text(encoding="utf-8")
    boot = src[src.index("    def boot_monitor():"):src.index("    def _load_app():")]
    assert "wake_ollama()" not in boot and "wake_ollama_async()" in boot
    assert not re.search(r"time\.sleep\((0\.6|0\.4|0\.18|0\.35)\)", boot)


def test_lifespan_no_espera_api_show_antes_de_servir():
    src = (RAIZ / "backend/app/core/ollama_boot.py").read_text(encoding="utf-8")        # 4-dic: el sondeo se extrajo de __init__.py
    ini = src.index("_refinar_modelos")
    assert "spawn(_refinar_modelos()" in src
    # la llamada a filter_chat_models del camino principal vive DENTRO de la tarea de fondo
    assert src.index("filter_chat_models", ini - 200) > ini


def test_yaml_rapido_equivale_a_safe_load():
    import yaml

    from app.core.fastyaml import safe_load
    doc = "a: 1\nb: [x, y]\nc: {d: é}\n"
    assert safe_load(doc) == yaml.safe_load(doc)
    with pytest.raises(yaml.YAMLError):
        safe_load("a: [1, 2")


# ── proyectos ─────────────────────────────────────────────────────────────────────────────────────────────────────
@pytest.fixture()
def proyecto(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    from app.core import projects
    return projects, "proyecto-test-1"


def test_list_files_no_recorre_carpetas_ignoradas(proyecto, monkeypatch):
    pj, pid = proyecto
    pj.save_file(pid, "a.txt", b"1")
    pj.save_file(pid, "sub/b.py", b"22")
    root = pj.project_root(pid)
    for carpeta in ("node_modules/x", ".git/y", "dist", "build"):
        (root / carpeta).mkdir(parents=True)
        (root / carpeta / "f.js").write_text("z")
    visitadas = []
    import os
    real = os.scandir

    def espia(p):
        visitadas.append(Path(p).name)
        return real(p)
    monkeypatch.setattr(pj.os, "scandir", espia)
    res = pj.list_files(pid)
    assert [r["path"] for r in res] == ["a.txt", "sub/b.py"]
    assert not {"node_modules", ".git", "dist", "build"} & set(visitadas)


def test_save_file_tope_y_sobrescritura(proyecto, monkeypatch):
    pj, pid = proyecto
    monkeypatch.setattr(pj, "_MAX_PROJECT_FILES", 3)
    for i in range(3):
        pj.save_file(pid, f"f{i}.txt", b"x")
    with pytest.raises(pj.ProjectError):
        pj.save_file(pid, "nuevo.txt", b"x")
    assert pj.save_file(pid, "f0.txt", b"yy")["size"] == 2          # sobrescribir no cuenta como archivo nuevo
    assert len(pj.list_files(pid, limit=2)) == 2


def test_codefiles_search_no_bloquea_el_bucle(monkeypatch):
    from app.routes import codefiles
    llamadas = []
    real = asyncio.to_thread

    async def espia(fn, *a, **k):
        llamadas.append(fn.__name__)
        return await real(fn, *a, **k)
    monkeypatch.setattr(codefiles.asyncio, "to_thread", espia)
    monkeypatch.setattr(codefiles, "_inside", lambda fid, p: (RAIZ / "tests" / "__no_existe__", None))
    r = asyncio.run(codefiles.search("x", "zzz"))
    assert llamadas == ["_search_sync"] and r.status_code == 200


# ── sondeo de volumen ─────────────────────────────────────────────────────────────────────────────────────────────
def test_sondeo_de_volumen_no_escribe_en_la_raiz(tmp_path, monkeypatch):
    import app.core.volume_probe as vp
    datos = tmp_path / "datos"
    raiz = tmp_path / "proyecto"
    raiz.mkdir()
    monkeypatch.setattr(vp._paths, "data_dir", lambda: datos)
    res = vp._probe_volume_uncached(raiz)
    assert all(isinstance(x, bool) for x in res)
    assert list(raiz.iterdir()) == []
    assert list(datos.iterdir()) == []                                # y la subcarpeta temporal se limpia (try/finally)
