"""NEW-48 — modo servicio local sin interfaz: loopback por defecto, exposición solo con activación explícita, confirmación,
TLS, origen https y sesión obligatoria; sin token se rechaza; cerrar el servicio cancela sus tareas.

La orden CLI que ejecuta una tarea con los mismos permisos que la GUI (`andromeda run`) ya está cubierta en
tests/test_p16_cli.py (test_run_ok_y_cuerpo_con_permisos_de_la_gui, test_run_accion_denegada_da_2)."""
import asyncio
import importlib.util
import os
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _cli():
    spec = importlib.util.spec_from_file_location("andromeda_cli_new48", ROOT / "cli" / "andromeda_cli.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


@pytest.fixture
def tls(tmp_path):
    c, k = tmp_path / "c.pem", tmp_path / "k.pem"
    c.write_text("x"), k.write_text("x")
    return str(c), str(k)


def test_loopback_por_defecto_sin_requisitos():
    cli = _cli()
    for h in ("127.0.0.1", "localhost", "::1", ""):
        r = cli.plan_bind(h, env={})
        assert r["ok"] and not r["remote"] and r["env"] == {} and r["ssl"] == {}


def test_fuera_de_loopback_exige_cada_requisito(tls):
    cli = _cli()
    cert, key = tls
    env_ok = {"ANDROMEDA_AUTH_REQUIRED": "1"}
    base = dict(expose=True, confirmed=True, certfile=cert, keyfile=key, origins=["https://andro.lan"], env=env_ok)
    assert cli.plan_bind("0.0.0.0", **{**base, "expose": False})["error"] == "expose_required"
    assert cli.plan_bind("0.0.0.0", **{**base, "confirmed": False})["error"] == "confirm_required"
    assert cli.plan_bind("0.0.0.0", **{**base, "certfile": ""})["error"] == "tls_required"
    assert cli.plan_bind("0.0.0.0", **{**base, "keyfile": "/no/existe.pem"})["error"] == "tls_missing"
    assert cli.plan_bind("0.0.0.0", **{**base, "origins": []})["error"] == "origin_required"
    assert cli.plan_bind("0.0.0.0", **{**base, "origins": ["http://andro.lan"]})["error"] == "origin_insecure"
    assert cli.plan_bind("0.0.0.0", **{**base, "origins": ["https://*.lan"]})["error"] == "origin_insecure"
    assert cli.plan_bind("0.0.0.0", **{**base, "env": {}})["error"] == "auth_required"
    ok = cli.plan_bind("192.168.1.5", **base)
    assert ok["ok"] and ok["remote"]
    assert ok["ssl"] == {"ssl_certfile": cert, "ssl_keyfile": key}
    assert ok["env"]["ANDROMEDA_ALLOW_REMOTE"] == "1"
    assert ok["env"]["ANDROMEDA_ALLOWED_ORIGINS"] == "https://andro.lan"
    assert set(ok["env"]["ANDROMEDA_ALLOWED_HOSTS"].split(",")) == {"192.168.1.5", "andro.lan"}


def test_serve_fuera_de_loopback_sin_confirmar_no_arranca(monkeypatch, tmp_path, tls):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ANDROMEDA_AUTH_REQUIRED", "1")
    cli = _cli()
    cert, key = tls
    lanzado = []
    argv = ["--host", "0.0.0.0", "--expose", "--tls-cert", cert, "--tls-key", key, "--allow-origin", "https://a.lan"]
    # respuesta distinta de la palabra de confirmación: no arranca nada
    assert cli.cmd_serve(argv, ask=lambda q: "si", run=lambda *a, **k: lanzado.append(k)) == cli.EXIT_USAGE
    # sin --expose tampoco, aunque confirme
    assert cli.cmd_serve(["--host", "0.0.0.0", "--yes"], run=lambda *a, **k: lanzado.append(k)) == cli.EXIT_USAGE
    assert lanzado == []
    assert os.environ.get("ANDROMEDA_ALLOW_REMOTE") != "1"


def test_serve_confirmado_arranca_con_tls_y_origen(monkeypatch, tmp_path, tls):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ANDROMEDA_AUTH_REQUIRED", "1")
    for k in ("ANDROMEDA_ALLOW_REMOTE", "ANDROMEDA_ALLOWED_ORIGINS", "ANDROMEDA_ALLOWED_HOSTS", "ANDROMEDA_MODE", "ANDROMEDA_PORT"):
        monkeypatch.setenv(k, "")                   # setenv registra el valor previo: cmd_serve escribe en os.environ
    cli = _cli()
    cli._backend_dir = lambda: ROOT / "backend"
    cert, key = tls
    lanzado = []
    argv = ["--host", "0.0.0.0", "--port", "8799", "--expose", "--tls-cert", cert, "--tls-key", key,
            "--allow-origin", "https://a.lan"]
    rc = cli.cmd_serve(argv, ask=lambda q: cli.EXPOSE_WORD, run=lambda app, **k: lanzado.append(k))
    assert rc == 0 and len(lanzado) == 1
    k = lanzado[0]
    assert k["host"] == "0.0.0.0" and k["ssl_certfile"] == cert and k["ssl_keyfile"] == key
    assert os.environ["ANDROMEDA_ALLOWED_ORIGINS"] == "https://a.lan"


def test_serve_por_defecto_solo_loopback(monkeypatch, tmp_path):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    for k in ("ANDROMEDA_MODE", "ANDROMEDA_PORT"):
        monkeypatch.setenv(k, "")
    cli = _cli()
    cli._backend_dir = lambda: ROOT / "backend"
    lanzado = []
    assert cli.cmd_serve(["--port", "8798"], run=lambda app, **k: lanzado.append(k)) == 0
    assert lanzado[0]["host"] == "127.0.0.1" and "ssl_certfile" not in lanzado[0]


def test_sin_token_la_api_rechaza(app):
    from fastapi.testclient import TestClient
    sin = TestClient(app, headers={"X-Andromeda-Token": ""})
    r = sin.post("/api/emergency/stop", json={})
    assert r.status_code == 403
    malo = TestClient(app, headers={"X-Andromeda-Token": "no-es-el-token"})
    assert malo.post("/api/emergency/stop", json={}).status_code == 403


def test_cerrar_el_servicio_cancela_sus_tareas():
    from app.agent.jobs import JobManager

    async def escenario():
        jm = JobManager()
        empezado = asyncio.Event()

        async def lenta(job):
            empezado.set()
            await asyncio.sleep(3600)

        jobs = [jm.start(lenta) for _ in range(2)]
        await empezado.wait()
        n = jm.shutdown()
        await asyncio.sleep(0)
        await asyncio.gather(*(j.task for j in jobs), return_exceptions=True)
        return n, jobs, jm

    n, jobs, jm = asyncio.run(escenario())
    assert n == 2
    assert all(j.status == "cancelled" and j.task.cancelled() for j in jobs)
    assert jm.shutdown() == 0                       # idempotente


def test_lifespan_llama_al_cierre_de_tareas():
    src = (ROOT / "backend" / "app" / "__init__.py").read_text(encoding="utf-8")
    cierre = src[src.index("Andromeda apagándose"):]
    assert "_jm.shutdown()" in cierre
