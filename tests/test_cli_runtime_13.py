"""F69 — runtime.json: el CLI encuentra el backend sin adivinar, ignora procesos muertos y no pisa a otro dueño."""
import importlib.util
import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))
from app import cli_session as cs  # noqa: E402


def _cli():
    spec = importlib.util.spec_from_file_location("andromeda_cli_rt", ROOT / "cli" / "andromeda_cli.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def _muerto() -> int:
    p = subprocess.Popen([sys.executable, "-c", "pass"])  # noqa: S603
    p.wait()
    return p.pid


def test_runtime_campos_y_permisos(tmp_path):
    ruta = cs.write_runtime_file("tok", 8772, version="1.2.0", instance_id="abc", mode="headless", data_dir=tmp_path)
    d = json.loads(ruta.read_text())
    assert d["port"] == 8772 and d["url"] == "http://127.0.0.1:8772" and d["token"] == "tok"
    assert d["pid"] == os.getpid() and d["mode"] == "headless" and d["api_version"] == cs.API_VERSION
    assert d["version"] == "1.2.0" and d["instance_id"] == "abc" and d["started_at"]
    assert (tmp_path / "session.json").exists()               # compatibilidad con el CLI anterior
    if os.name == "posix":
        assert stat.S_IMODE(ruta.stat().st_mode) == 0o600


def test_runtime_de_proceso_muerto_se_ignora(tmp_path):
    cs.write_runtime_file("tok", 8771, data_dir=tmp_path)
    p = tmp_path / cs.RUNTIME_FILE
    d = json.loads(p.read_text()); d["pid"] = _muerto(); p.write_text(json.dumps(d))
    assert cs.read_runtime(tmp_path) is None
    assert cs.read_runtime(tmp_path, require_alive=False)["port"] == 8771
    (tmp_path / cs.RUNTIME_FILE).write_text("{no json")
    assert cs.read_runtime(tmp_path) is None


def test_backend_owner_solo_otro_proceso_vivo(tmp_path):
    cs.write_runtime_file("tok", 8771, data_dir=tmp_path)
    assert cs.backend_owner(tmp_path) is None                 # el dueño soy yo
    p = tmp_path / cs.RUNTIME_FILE
    d = json.loads(p.read_text()); d["pid"] = os.getppid(); p.write_text(json.dumps(d))
    assert cs.backend_owner(tmp_path)["pid"] == os.getppid()


def test_remove_solo_borra_los_propios(tmp_path):
    cs.write_runtime_file("tok", 8771, data_dir=tmp_path)
    cs.remove_runtime_files(tmp_path)
    assert not (tmp_path / cs.RUNTIME_FILE).exists() and not (tmp_path / "session.json").exists()
    cs.write_runtime_file("tok", 8771, data_dir=tmp_path)
    for n in (cs.RUNTIME_FILE, "session.json"):
        p = tmp_path / n
        d = json.loads(p.read_text()); d["pid"] = os.getppid(); p.write_text(json.dumps(d))
    cs.remove_runtime_files(tmp_path)                          # son de otro backend: no se tocan
    assert (tmp_path / cs.RUNTIME_FILE).exists() and (tmp_path / "session.json").exists()


def test_cli_prefiere_runtime_a_session(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("ANDROMEDA_TOKEN", raising=False)
    monkeypatch.delenv("ANDROMEDA_URL", raising=False)
    cli = _cli()
    (tmp_path / "session.json").write_text(json.dumps({"token": "viejo", "port": 8771, "url": "http://127.0.0.1:8771", "pid": os.getpid()}))
    cs.write_runtime_file("nuevo", 8774, data_dir=tmp_path)
    assert cli.load_token() == "nuevo" and cli.default_url().endswith(":8774")


def test_cli_ignora_session_de_proceso_muerto(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("ANDROMEDA_TOKEN", raising=False)
    monkeypatch.delenv("ANDROMEDA_URL", raising=False)
    cli = _cli()
    (tmp_path / "session.json").write_text(json.dumps({"token": "x", "port": 9999, "url": "http://127.0.0.1:9999", "pid": _muerto()}))
    assert cli.load_token() == "" and cli.default_url() == cli.DEFAULT_URL


def test_ensure_backend_no_arranca_con_url_explicita_ni_con_no_autostart(monkeypatch, tmp_path):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    cli = _cli()
    llamadas = []
    spawn = lambda *a, **k: llamadas.append(a)  # noqa: E731
    base = "http://127.0.0.1:1"
    assert cli.ensure_backend(base, explicit_url=True, spawn=spawn) == (base, None)
    assert cli.ensure_backend(base, explicit_url=False, autostart=False, spawn=spawn) == (base, None)
    monkeypatch.setenv("ANDROMEDA_NO_AUTOSTART", "1")
    assert cli.ensure_backend(base, explicit_url=False, spawn=spawn) == (base, None)
    assert llamadas == []


def test_ensure_backend_arranca_y_espera_a_runtime(monkeypatch, tmp_path):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("ANDROMEDA_NO_AUTOSTART", raising=False)
    cli = _cli()
    cli._backend_dir = lambda: ROOT / "backend"
    class Proc:
        def poll(self): return None
        def terminate(self): self.cerrado = True
    proc = Proc(); args = {}
    def spawn(cmd, **kw):
        args["cmd"] = cmd
        cs.write_runtime_file("t", 8775, data_dir=tmp_path)    # «el backend publica su runtime.json»
        return proc
    sanos = iter([False, True])
    cli.backend_healthy = lambda url, timeout=2.0: next(sanos)
    url, p = cli.ensure_backend("http://127.0.0.1:8771", explicit_url=False, spawn=spawn, timeout=5, sleep=lambda s: None)
    assert url.endswith(":8775") and p is proc and "serve" in args["cmd"]


def test_ensure_backend_si_muere_al_arrancar_no_cuelga(monkeypatch, tmp_path):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("ANDROMEDA_NO_AUTOSTART", raising=False)
    cli = _cli()
    cli._backend_dir = lambda: ROOT / "backend"
    class Muerto:
        def poll(self): return 1
        def terminate(self): pass
    cli.backend_healthy = lambda url, timeout=2.0: False
    base = "http://127.0.0.1:8771"
    assert cli.ensure_backend(base, explicit_url=False, spawn=lambda *a, **k: Muerto(), timeout=5, sleep=lambda s: None) == (base, None)


def test_serve_respeta_al_dueno_vivo(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    cli = _cli()
    cs.write_runtime_file("t", 8773, mode="desktop", data_dir=tmp_path)
    assert cli.cmd_serve([]) == 0
    assert "8773" in capsys.readouterr().out
