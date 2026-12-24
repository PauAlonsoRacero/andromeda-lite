"""UI-B: entornos de Code que FUNCIONAN — estados claros (no instalado → cómo instalarlo; motor parado → arrancarlo; arrancando),
abrir URL e instalar app en el simulador, ejecutar comandos en simulador/Parallels, errores con código estable y error_key.
Con subprocess y shutil.which simulados (tests/test_code_environments.py)."""
import pytest

from app.code import environments as E
from tests.test_code_environments import PNG, SIMCTL, UDID, sim  # noqa: F401 — fixture


def _by(envs):
    return {e.id: e for e in envs}


def test_no_instalado_trae_como_instalarlo_con_el_asistente(sim):  # noqa: F811
    sim(set(), {}, mac=True)
    d = _by(E.detect_all(force=True))
    assert d["ios"].reason == "need_xcode" and d["ios"].install["cmd"] == "xcode-select --install"
    assert d["android"].install == {"pm": "brew", "pkg": "android-studio"}
    assert d["linux"].install == {"pm": "brew", "pkg": "orbstack"}
    assert d["windows"].install["pkg"] == "utm"
    assert "install" in d["linux"].public()                      # llega a la interfaz


def test_no_instalado_fuera_de_mac_no_ofrece_brew(sim):  # noqa: F811
    sim(set(), {}, mac=False)
    d = _by(E.detect_all(force=True))
    assert d["ios"].reason == "mac_only" and d["ios"].install == {}
    assert d["linux"].install.get("pm") != "brew"


def test_motor_parado_se_arranca_abriendo_el_motor(sim, monkeypatch):  # noqa: F811
    f = sim({"docker", "orb"}, {"/usr/bin/docker info": (1, ""), "open -a": ""}, mac=True)
    e = E.find("docker:linux")
    assert e.reason == "engine_stopped" and e.detail == "OrbStack"
    E.start(e)
    assert ["open", "-a", "OrbStack"] in f.llamadas
    assert E.find("docker:linux").state == "starting"               # estado intermedio claro hasta que la detección lo vea


def test_arrancando_hasta_que_esta_encendido(sim):  # noqa: F811
    apagado = SIMCTL.replace('"Booted"', '"Shutdown"')
    f = sim({"xcrun"}, {"xcrun simctl list": apagado, "xcrun simctl boot": "", "open -a Simulator": ""})
    E.start(E.find(f"ios:{UDID}"))
    assert E.find(f"ios:{UDID}").state == "starting"
    f.respuestas["xcrun simctl list"] = SIMCTL
    E.clear_cache()
    assert E.find(f"ios:{UDID}").state == "booted"
    E.clear_cache()
    assert E.find(f"ios:{UDID}").state == "booted"                  # ya no vuelve a «arrancando»


def test_abrir_url_e_instalar_app_en_simulador(sim, tmp_path):  # noqa: F811
    f = sim({"xcrun"}, {"xcrun simctl list": SIMCTL, "xcrun simctl openurl": "", "xcrun simctl install": ""})
    e = E.find(f"ios:{UDID}")
    assert e.can_open_url and e.can_install and e.can_exec
    E.open_url(e, "http://localhost:5173/")
    assert ["xcrun", "simctl", "openurl", UDID, "http://localhost:5173/"] in f.llamadas
    for malo in ("file:///etc/passwd", "javascript:alert(1)", "http://x y", ""):
        with pytest.raises(E.EnvError):
            E.open_url(e, malo)
    app = tmp_path / "Demo.app"
    app.mkdir()
    E.install_app(e, app)
    assert ["xcrun", "simctl", "install", UDID, str(app)] in f.llamadas
    with pytest.raises(E.EnvError):
        E.install_app(e, tmp_path)                                  # no es .app
    assert E.exec_argv(e, ["ls"]) == ["xcrun", "simctl", "spawn", UDID, "ls"]


@pytest.fixture
def cli(tmp_path, monkeypatch, sim):  # noqa: F811
    from tests.test_agent_loop import _client
    sim({"xcrun"}, {"xcrun simctl list": SIMCTL, "xcrun simctl openurl": "", "xcrun simctl install": "", "xcrun simctl spawn": "ok\n"})
    with _client(tmp_path, monkeypatch) as c:
        yield c, tmp_path


def test_rutas_abrir_url_instalar_y_ejecutar(cli):
    c, tmp = cli
    base = f"/api/code/environments/ios:{UDID}"
    assert c.post(base + "/open-url", json={"url": "https://example.com"}).status_code == 428
    assert c.post(base + "/open-url", json={"confirm": True, "url": "https://example.com"}).status_code == 200
    r = c.post(base + "/open-url", json={"confirm": True, "url": "file:///etc/passwd"})
    assert r.status_code == 422 and r.json()["reason"] == "bad_url" and r.json()["error_key"] == "err.env_action"
    assert c.post("/api/code/environments/local/open-url", json={"confirm": True, "url": "https://a.b"}).status_code == 400
    proj = tmp / "proj"
    (proj / "build" / "Demo.app").mkdir(parents=True)
    fid = c.post("/api/code/folders", json={"path": str(proj)}).json()["id"]
    assert c.post(base + "/install", json={"confirm": True, "folder": fid, "path": "build/Demo.app"}).status_code == 428   # AME-029: sin recibo
    rec = c.post(base + "/receipt", json={"confirm": True, "action": "install", "folder": fid, "path": "build/Demo.app"}).json()["receipt"]
    assert c.post(base + "/install", json={"confirm": True, "folder": fid, "path": "build/Demo.app", "receipt": rec}).status_code == 200
    r = c.post(base + "/install", json={"confirm": True, "folder": fid, "path": "../../etc"})
    assert r.status_code == 422 and r.json()["reason"] == "bad_app"
    rec = c.post(base + "/receipt", json={"confirm": True, "action": "exec", "argv": ["echo", "ok"]}).json()["receipt"]
    x = c.post(base + "/exec", json={"confirm": True, "argv": ["echo", "ok"], "receipt": rec})
    assert x.status_code == 200 and x.json()["output"] == "ok\n"
    lst = {e["id"]: e for e in c.get("/api/code/environments?refresh=1").json()["environments"]}
    assert lst[f"ios:{UDID}"]["can_open_url"] and "install" in lst["android"]
