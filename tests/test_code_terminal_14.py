"""1.4 §7 — Code: terminal no interactivo dentro de la carpeta registrada."""
import sys

import pytest

from app.agent import sandbox
from tests.test_agent_loop import _client

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="comandos POSIX")


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setattr(sandbox, "detect", lambda: sandbox.SandboxInfo("none", False, "none", False, "none", "sin aislamiento (prueba)"))
    monkeypatch.setenv("ANDROMEDA_SANDBOX", "off")  # AND-05: sin aislamiento solo con opt-in explícito
    p = tmp_path / "proyecto"
    (p / "sub").mkdir(parents=True)
    (p / "a.txt").write_text("hola\n")
    with _client(tmp_path, monkeypatch) as c:
        fid = c.post("/api/code/folders", json={"path": str(p)}).json()["id"]
        yield c, fid, p


def T(c, fid, **b):
    return c.post(f"/api/code/folders/{fid}/terminal", json=b)


def test_ejecuta_en_la_carpeta(api):
    c, fid, p = api
    r = T(c, fid, command="ls").json()
    assert r["code"] == 0 and "a.txt" in r["output"] and r["timed_out"] is False
    assert T(c, fid, command="pwd", cwd="sub").json()["output"].strip().endswith("proyecto/sub")


def test_codigo_de_salida_y_stderr(api):
    c, fid, _ = api
    r = T(c, fid, command="ls no-existe").json()
    assert r["code"] != 0 and "no-existe" in r["output"]


def test_sin_shell_no_interpreta_tuberias(api):
    c, fid, _ = api
    r = T(c, fid, command="echo hola | wc -c").json()
    assert r["output"].strip() == "hola | wc -c"                 # los argumentos son literales
    r = T(c, fid, command="echo hola | tr a-z A-Z", shell=True).json()
    assert r["output"].strip() == "HOLA"


def test_timeout(api):
    c, fid, _ = api
    r = T(c, fid, command="sleep 5", timeout=1).json()
    assert r["timed_out"] is True and r["code"] is None


def test_validaciones(api):
    c, fid, p = api
    assert T(c, fid, command="  ").status_code == 400
    assert T(c, fid, command="x" * 5000).status_code == 413
    assert T(c, fid, command="ls", cwd="../..").status_code == 400
    assert T(c, fid, command="ls", cwd="/etc").status_code == 400
    assert T(c, fid, command="ls", cwd="a.txt").status_code == 400
    assert T(c, fid, command="ls", timeout="x").status_code == 400
    assert T(c, fid, command="echo 'sin cerrar").status_code == 400
    assert c.post("/api/code/folders/nope/terminal", json={"command": "ls"}).status_code == 404
    assert T(c, fid, command="programa-que-no-existe-xyz").status_code in (400, 200)


def test_salida_recortada(api):
    c, fid, _ = api
    r = T(c, fid, command="yes hola | head -c 50000", shell=True).json()
    assert len(r["output"]) < 8500 and "recortada" in r["output"]


def test_entorno_minimo_sin_secretos(api, monkeypatch):
    c, fid, _ = api
    monkeypatch.setenv("ANDROMEDA_FAKE_SECRET", "no-debe-verse")
    assert "no-debe-verse" not in T(c, fid, command="env").json()["output"]


def test_respeta_la_politica_de_aislamiento_requerido(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_SANDBOX", "required")
    monkeypatch.setattr(sandbox, "detect", lambda: sandbox.SandboxInfo("none", False, "none", False, "none", "nada"))
    p = tmp_path / "p"
    p.mkdir()
    with _client(tmp_path, monkeypatch) as c:
        fid = c.post("/api/code/folders", json={"path": str(p)}).json()["id"]
        r = T(c, fid, command="ls")
        assert r.status_code == 400 and "required" in r.json()["detail"]


def test_el_agente_no_tiene_una_herramienta_terminal():
    from app.agent.registry import build_registry
    nombres = set(build_registry(run_command=True, memory=True, memory_write=True).names())
    assert "run_command" in nombres and not any("terminal" in n for n in nombres)
