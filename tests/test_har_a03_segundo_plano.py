"""HAR-A03: run_command en segundo plano (start/poll/kill), sin huérfanos, permiso propio y launch.json."""
import json
import os
import sys
import time

import pytest

from app.agent import background
from app.agent.registry import build_registry
from app.agent.tools import ToolContext, ToolError
from app.core.workspace import Workspace

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="procesos POSIX")
PY = sys.executable


@pytest.fixture(autouse=True)
def _limpio():
    yield
    background.stop_all()


def _ctx(tmp_path):
    return ToolContext(workspace=Workspace(tmp_path))


def _reg():
    return build_registry(run_command=True, web=False, documents=False, memory=False, cli=False)


def _call(reg, name, args, ctx):
    return reg.call(name, args, ctx)


def _vivo(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    try:
        return os.waitpid(pid, os.WNOHANG)[0] == 0
    except ChildProcessError:
        return True


def test_arranca_lee_y_detiene_sin_huerfanos(tmp_path):
    reg, ctx = _reg(), _ctx(tmp_path)
    cmd = f"{PY} -u -c \"import time\nprint('hola-bg', flush=True)\nwhile True: time.sleep(0.1)\""
    out = _call(reg, "run_command", {"command": cmd, "background": True}, ctx)
    assert "En segundo plano: id " in str(out)
    bid = background.listing(str(tmp_path))[0]["id"]
    p = background.get(bid)
    time.sleep(0.3)
    leido = str(_call(reg, "command_output", {"id": bid}, ctx))
    assert "vivo" in leido
    assert "hola-bg" in str(out) + leido
    assert "(sin salida nueva)" in str(_call(reg, "command_output", {"id": bid}, ctx))   # el cursor avanza
    from app.core import processes
    assert any(c.owner == f"agentbg:{bid}" for c in processes.children())
    pid = p.proc.pid
    assert "Detenido" in str(_call(reg, "command_stop", {"id": bid}, ctx))
    assert not _vivo(pid) and background.get(bid) is None
    assert not any(c.owner == f"agentbg:{bid}" for c in processes.children())


def _sin_aislamiento(monkeypatch):
    from app.agent import sandbox
    info = sandbox.SandboxInfo("none", True, "unrestricted", False, "unrestricted", "sin aislamiento (test)")
    monkeypatch.setattr(sandbox, "detect", lambda *a, **k: info)
    monkeypatch.setenv("ANDROMEDA_SANDBOX", "off")   # AND-05: sin aislamiento solo con opt-in explícito


def test_espera_al_puerto_declarado(tmp_path, monkeypatch):
    _sin_aislamiento(monkeypatch)
    import socket
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    reg, ctx = _reg(), _ctx(tmp_path)
    # un servidor mínimo: `http.server` busca antes el nombre de la máquina, y en algunos equipos tarda más que la espera
    (tmp_path / "servidor.py").write_text(f"import socket, time\ns = socket.create_server(('127.0.0.1', {port}))\ntime.sleep(60)\n")
    cmd = f"{PY} servidor.py"
    out = str(_call(reg, "run_command", {"command": cmd, "background": True, "port": port}, ctx))
    assert f"escuchando en http://127.0.0.1:{port}" in out


def test_proceso_que_termina_informa_el_codigo(tmp_path):
    reg, ctx = _reg(), _ctx(tmp_path)
    out = str(_call(reg, "run_command", {"command": f"{PY} -c \"print('fin')\"", "background": True}, ctx))
    assert "ya terminó (código 0)" in out and "fin" in out


def test_solo_ve_los_de_su_carpeta_y_hay_tope(tmp_path, monkeypatch):
    otra = tmp_path / "otra"
    otra.mkdir()
    reg = _reg()
    cmd = f"{PY} -c \"import time; time.sleep(30)\""
    _call(reg, "run_command", {"command": cmd, "background": True}, _ctx(tmp_path))
    bid = background.listing(str(tmp_path))[0]["id"]
    with pytest.raises(ToolError):
        reg.get("command_stop").handler(_ctx(otra), {"id": bid})
    monkeypatch.setattr(background, "MAX_BG", 1)
    with pytest.raises(ToolError, match="segundo plano"):
        reg.get("run_command").handler(_ctx(tmp_path), {"command": cmd, "background": True})


def test_stop_session_y_stop_all(tmp_path):
    cmd = [PY, "-c", "import time; time.sleep(30)"]
    a = background.start(cmd, tmp_path, session="s1")
    background.start(cmd, tmp_path, session="s2")
    assert background.stop_session("s1") == 1 and background.get(a.id) is None
    assert background.stop_all() == 1 and background.listing() == []


def test_anillo_acotado_cuenta_lo_perdido(tmp_path, monkeypatch):
    monkeypatch.setattr(background, "RING_CAP", 1000)
    p = background.start([PY, "-c", "print('x' * 5000)"], tmp_path)
    p.proc.wait(5)
    time.sleep(0.2)
    txt, perdidos = background.read_new(p)
    assert len(txt) <= 1001 and perdidos >= 4000


def test_permisos_segundo_plano(tmp_path):
    from app.agent.permissions import PermissionEngine
    reg = _reg()
    eng = PermissionEngine(reg, Workspace(tmp_path), mode="accept_edits")
    d = eng.decide("run_command", {"command": "npm run dev", "background": True})
    assert d.action == "ask" and "SEGUNDO PLANO" in d.reason
    assert eng.decide("command_output", {"id": "x"}).action == "allow"
    assert eng.decide("command_stop", {"id": "x"}).action == "ask"
    assert PermissionEngine(reg, Workspace(tmp_path), mode="plan").decide("command_stop", {"id": "x"}).action == "deny"
    # aprobar en primer plano no cubre el segundo plano
    eng.session_allow("run_command", {"command": "npm run dev"})
    assert eng.session_covers("run_command", {"command": "npm run dev"})
    assert not eng.session_covers("run_command", {"command": "npm run dev", "background": True})


def test_solo_existen_con_run_command():
    reg = build_registry(run_command=False, web=False, documents=False, memory=False, cli=False)
    assert reg.get("command_output") is None and reg.get("command_stop") is None


def test_clasificacion_y_manifiesto():
    from app.core.permissions import classify
    from pathlib import Path
    assert classify("command_output") == "read" and classify("command_stop") == "execute"
    m = json.loads((Path(__file__).resolve().parents[1] / "tests/manifests/riesgo_herramientas.json").read_text(encoding="utf-8"))
    assert m["command_output"]["risk"] == "read" and m["command_stop"]["risk"] == "modify"


def test_launch_json(tmp_path):
    from app.code import launch
    assert launch.load(tmp_path) == []
    (tmp_path / ".andromeda").mkdir()
    f = tmp_path / ".andromeda" / "launch.json"
    f.write_text(json.dumps({"configurations": [{"name": "web", "command": "npm run dev", "port": 5173}]}), encoding="utf-8")
    assert launch.load(tmp_path) == [{"name": "web", "command": "npm run dev", "port": 5173}]
    for malo in ("{", json.dumps({"configurations": [{"name": "x"}]}),
                 json.dumps({"configurations": [{"name": "x", "command": "a", "port": 70000}]}),
                 json.dumps({"configurations": [{"name": "x", "command": "a"}, {"name": "x", "command": "b"}]})):
        f.write_text(malo, encoding="utf-8")
        with pytest.raises(launch.LaunchError):
            launch.load(tmp_path)


def test_el_apagado_cierra_los_de_segundo_plano():
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "backend/app/__init__.py").read_text(encoding="utf-8")
    assert "_bg.stop_all()" in src


def test_con_red_aislada_lo_dice_y_no_espera(tmp_path, monkeypatch):
    from app.agent import sandbox
    info = sandbox.SandboxInfo("none", True, "unrestricted", True, "unrestricted", "red bloqueada (test)")
    monkeypatch.setattr(sandbox, "detect", lambda *a, **k: info)
    monkeypatch.setenv("ANDROMEDA_SANDBOX", "off")   # AND-05
    t0 = time.time()
    out = str(_reg().call("run_command", {"command": f"{PY} -c \"import time; time.sleep(30)\"", "background": True, "port": 9},
                          _ctx(tmp_path)))
    assert "bloquea la red" in out and time.time() - t0 < 8


def test_rutas_de_segundo_plano_y_launch(tmp_path, monkeypatch):
    """HAR-A03: el panel lista, lee y detiene los procesos en segundo plano y lee .andromeda/launch.json por HTTP."""
    import sys as _sys
    from app.agent import background
    from tests.test_agent_loop import _client
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    proyecto = tmp_path / "proyecto"
    proyecto.mkdir()
    (proyecto / ".andromeda").mkdir()
    (proyecto / ".andromeda" / "launch.json").write_text("{}", encoding="utf-8")
    with _client(tmp_path, monkeypatch) as c:
        fid = c.post("/api/code/folders", json={"path": str(proyecto)}).json()["id"]
        assert c.get(f"/api/code/folders/{fid}/launch").status_code in (200, 422)
        p = background.start([_sys.executable, "-u", "-c", "print('hola-bg'); import time; time.sleep(30)"], proyecto)
        try:
            assert any(x["id"] == p.id for x in c.get("/api/code/background").json()["processes"])
            for _ in range(50):
                if "hola-bg" in c.get(f"/api/code/background/{p.id}").json()["output"]:
                    break
                time.sleep(0.1)
            assert "hola-bg" in c.get(f"/api/code/background/{p.id}").json()["output"]
            assert c.delete(f"/api/code/background/{p.id}").status_code == 200
            assert c.get("/api/code/background/nope").status_code == 404
            assert c.delete("/api/code/background/nope").status_code == 404
        finally:
            background.stop(p.id)
