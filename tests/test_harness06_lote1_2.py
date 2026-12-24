"""Mejoras harness 06/11, lotes 1–2: N6, F1, R1, F2, F3/U5, E5. Cada test falla con el código anterior."""
import asyncio
import importlib
import inspect
import sys
import time

import pytest


# ── N6: el snapshot no duerme dentro del bucle ────────────────────────────────
def test_n6_recursos_no_bloquea_100ms():
    from app.routes import diagnostics as d
    d._recursos()                                   # primera lectura (calentamiento)
    t0 = time.perf_counter()
    for _ in range(5):
        r = d._recursos()
    assert (time.perf_counter() - t0) < 0.1, "cada llamada dormía 2×100 ms (interval=0.1)"
    assert "cpu_proceso_pct" in r and "cpu_sistema_pct" in r


def test_n6_sin_interval_bloqueante_en_rutas_async():
    import pathlib
    raiz = pathlib.Path(inspect.getfile(importlib.import_module("app.routes.diagnostics"))).parent
    malos = [p.name for p in raiz.glob("*.py") if "cpu_percent(interval=0" in p.read_text(encoding="utf-8")]
    assert malos == []


# ── F1: Workspace.list poda y no usa rglob ────────────────────────────────────
def test_f1_list_no_entra_en_carpetas_ignoradas(tmp_path, monkeypatch):
    from app.core import workspace as w
    (tmp_path / "node_modules" / "pkg").mkdir(parents=True)
    (tmp_path / "node_modules" / "pkg" / "x.js").write_text("1", encoding="utf-8")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.py").write_text("1", encoding="utf-8")
    (tmp_path / "b.txt").write_text("1", encoding="utf-8")
    vistos = []
    real = w.os.scandir
    monkeypatch.setattr(w.os, "scandir", lambda p: (vistos.append(str(p)), real(p))[1])
    rutas = [f.path for f in w.Workspace(root=tmp_path).list()]
    assert rutas == ["b.txt", "src", "src/a.py"]
    assert not any("node_modules" in v for v in vistos), "no debe ni abrir node_modules"


def test_f1_orden_igual_que_sorted_rglob(tmp_path):
    from pathlib import Path

    from app.core import workspace as w
    for r in ("a/x.txt", "a-b/y.txt", "a.txt", "Z/q.md", "a/b/c.txt"):
        p = tmp_path / r
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("1", encoding="utf-8")
    esperado = [str(p.relative_to(tmp_path)).replace("\\", "/") for p in sorted(Path(tmp_path).rglob("*"))]
    assert [f.path for f in w.Workspace(root=tmp_path).list()] == esperado


def test_f1_ruta_list_en_hilo():
    from app.routes import files
    src = inspect.getsource(files.list_files)
    assert "to_thread" in src


def test_f1_no_sigue_enlaces_a_carpetas(tmp_path):
    from app.core import workspace as w
    fuera = tmp_path / "fuera"
    (fuera / "secreto").mkdir(parents=True)
    (fuera / "secreto" / "k.txt").write_text("1", encoding="utf-8")
    raiz = tmp_path / "ws"
    raiz.mkdir()
    try:
        (raiz / "enlace").symlink_to(fuera, target_is_directory=True)
    except OSError:
        pytest.skip("sin permiso para crear enlaces")
    rutas = [f.path for f in w.Workspace(root=raiz).list()]
    assert not any("k.txt" in r for r in rutas)


# ── R1: voz sin importar faster_whisper/av para saber si está ─────────────────
def test_r1_comprobar_voz_no_importa_el_paquete(monkeypatch, tmp_path):
    for m in [m for m in sys.modules if m.split(".")[0] in ("faster_whisper", "av")]:
        monkeypatch.delitem(sys.modules, m)
    from app.media import voice, voice_install
    voice_install.package_available()
    voice.FasterWhisper(tmp_path).available()
    assert "faster_whisper" not in sys.modules and "av" not in sys.modules


# ── F2: datos de Andromeda, Ollama y archivos de arranque de la shell ─────────
@pytest.mark.parametrize("ruta", [".andromeda", ".ollama", "Library/Application Support/Slack",
                                  "Library/Application Support/discord", "Library/Group Containers"])
def test_f2_rutas_sin_lectura_ni_escritura(ruta):
    from app.agent import sandbox
    assert ruta in sandbox.SENSITIVE_HOME
    assert f'(deny file-read* file-write* (subpath "/Users/pau/{ruta}"))' in sandbox.seatbelt_profile(
        __import__("pathlib").Path("/tmp/proy"), home="/Users/pau")


@pytest.mark.parametrize("ruta", [".zshrc", ".zprofile", ".bash_profile", ".bashrc", ".profile", ".gitconfig"])
def test_f2_arranque_de_shell_no_se_puede_escribir(ruta):
    from pathlib import Path

    from app.agent import sandbox
    assert ruta in sandbox.SENSITIVE_HOME_WRITE
    prof = sandbox.seatbelt_profile(Path("/tmp/proy"), home="/Users/pau")
    assert f'(deny file-write* (literal "/Users/pau/{ruta}"))' in prof


def test_f2_proyecto_dentro_de_ruta_sensible_se_rechaza(tmp_path):
    """AME-028: ya no se exceptúa la denegación; un proyecto dentro de datos/credenciales se rechaza (fallo cerrado)."""
    import pytest
    from app.agent import sandbox
    home = tmp_path
    proy = home / ".andromeda" / "proyectos" / "p"
    proy.mkdir(parents=True)
    with pytest.raises(sandbox.SandboxRootRefused):
        sandbox.seatbelt_profile(proy, home=str(home))


def test_f2_la_prueba_ya_no_avisa():
    from app.observability import selftest_seguridad as s
    r = asyncio.run(s._sandbox_protege_datos(None))
    assert r["sin_proteger"] == [], r


# ── F3/U5: PBKDF2 ≥ 600.000 con migración ─────────────────────────────────────
def test_f3_iteraciones_y_formato_versionado():
    from app.routes import auth
    assert auth._ITER >= 600_000
    sal = b"s" * 16
    h = auth._hash("clave-de-prueba", sal)
    assert auth._verify("clave-de-prueba", sal, h) and not auth._verify("otra", sal, h)
    assert auth._needs_rehash(h) is False


def test_f3_hash_antiguo_se_verifica_y_pide_migrar():
    import hashlib

    from app.routes import auth
    sal = b"x" * 16
    viejo = hashlib.pbkdf2_hmac("sha256", b"pw", sal, 210_000)       # formato guardado hasta hoy
    assert auth._verify("pw", sal, viejo) and not auth._verify("no", sal, viejo)
    assert auth._needs_rehash(viejo) is True


def test_f3_login_migra_el_hash_antiguo(tmp_path, monkeypatch):
    import hashlib
    import sqlite3

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.routes import auth
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    app = FastAPI()
    app.include_router(auth.router)
    with TestClient(app) as c:
        assert c.post("/api/auth/register", json={"username": "pau", "password": "contrasena1"}).status_code == 200
        db = sqlite3.connect(tmp_path / "users.db")
        sal = b"y" * 16
        db.execute("UPDATE users SET salt=?, pwhash=? WHERE username='pau'",
                   (sal, hashlib.pbkdf2_hmac("sha256", b"contrasena1", sal, 210_000)))
        db.commit()
        assert c.post("/api/auth/login", json={"username": "pau", "password": "mala-clave"}).status_code == 401
        assert c.post("/api/auth/login", json={"username": "nadie", "password": "contrasena1"}).status_code == 401
        assert c.post("/api/auth/login", json={"username": "pau", "password": "contrasena1"}).status_code == 200
        nuevo = db.execute("SELECT pwhash FROM users WHERE username='pau'").fetchone()[0]
        assert bytes(nuevo).startswith(b"pbkdf2-sha256$600000$")
        assert c.post("/api/auth/login", json={"username": "pau", "password": "contrasena1"}).status_code == 200
        db.close()


# ── E5: check_internet respeta «Sin red» ──────────────────────────────────────
def test_e5_check_internet_no_toca_la_red_sin_red(monkeypatch):
    import httpx

    from app.core import web_search as ws
    from app.core.netpolicy import policy
    llamado = []

    class _NoRed:
        def __init__(self, *a, **k):
            llamado.append(1)
            raise AssertionError("no debe abrir conexión con «Sin red»")
    monkeypatch.setattr(httpx, "AsyncClient", _NoRed)
    policy.set_offline(True)
    try:
        assert asyncio.run(ws.check_internet()) is False
    finally:
        policy.set_offline(None)
    assert llamado == []
