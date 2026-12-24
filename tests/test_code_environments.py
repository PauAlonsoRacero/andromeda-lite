"""Entornos de Andromeda Code: detección (con subprocess y shutil.which simulados), acciones y rutas HTTP reales."""
import json
import subprocess
from types import SimpleNamespace

import pytest

from app.code import environments as E

UDID = "11111111-2222-3333-4444-555555555555"
PNG = b"\x89PNG\r\n\x1a\nfake"


class Falso:
    """Sustituto de subprocess.run: responde por prefijo del comando y apunta todo lo que se ejecuta."""

    def __init__(self, respuestas):
        self.respuestas, self.llamadas = respuestas, []

    def __call__(self, argv, **kw):
        assert isinstance(argv, list), "nunca con shell"
        assert kw.get("timeout"), "siempre con tiempo máximo"
        self.llamadas.append(list(argv))
        for pref, r in self.respuestas.items():
            if " ".join(argv).startswith(pref):
                if isinstance(r, Exception):
                    raise r
                rc, out = r if isinstance(r, tuple) else (0, r)
                return SimpleNamespace(returncode=rc, stdout=out if isinstance(out, bytes) else out.encode(), stderr=b"")
        return SimpleNamespace(returncode=1, stdout=b"", stderr=b"")


@pytest.fixture
def sim(monkeypatch):
    def montar(herramientas, respuestas, mac=True):
        monkeypatch.setattr(E, "IS_MAC", mac)
        monkeypatch.setattr(E.shutil, "which", lambda n: f"/usr/bin/{n}" if n in herramientas else None)
        monkeypatch.setattr(E, "_android_tool", lambda n: f"/sdk/{n}" if n in herramientas else None)
        f = Falso(respuestas)
        monkeypatch.setattr(E.subprocess, "run", f)
        E.clear_cache()
        return f
    yield montar
    E.clear_cache()


SIMCTL = json.dumps({"devices": {
    "com.apple.CoreSimulator.SimRuntime.iOS-18-2": [
        {"udid": UDID, "name": "iPhone 16", "state": "Booted"},
        {"udid": "bad; rm -rf /", "name": "malo", "state": "Shutdown"}],
    "com.apple.CoreSimulator.SimRuntime.watchOS-11-0": [
        {"udid": "99999999-2222-3333-4444-555555555555", "name": "Watch", "state": "Shutdown"}]}})


def test_ios_detecta_simuladores_y_descarta_lo_raro(sim):
    sim({"xcrun"}, {"xcrun simctl list": SIMCTL})
    envs = E.detect_ios()
    assert [e.id for e in envs] == [f"ios:{UDID}"]          # sin el udid inyectado ni el reloj
    assert envs[0].state == "booted" and envs[0].can_screen and envs[0].detail == "iOS 18.2"


def test_ios_fuera_de_mac_o_sin_xcode(sim):
    sim(set(), {}, mac=False)
    assert E.detect_ios()[0].reason == "mac_only"
    sim(set(), {}, mac=True)
    assert E.detect_ios()[0].reason == "need_xcode"


def test_android_avds_y_emulador_vivo(sim):
    sim({"emulator", "adb"}, {"/sdk/emulator -list-avds": "Pixel_8_API_35\n", "/sdk/adb devices": "List of devices attached\nemulator-5554\tdevice\n"})
    (e,) = E.detect_android()
    assert e.id == "android:Pixel_8_API_35" and e.state == "booted" and e.extra["serial"] == "emulator-5554"
    assert e.can_exec and e.can_screen


def test_android_sin_sdk(sim):
    sim(set(), {})
    assert E.detect_android()[0].reason == "need_android_sdk"


def test_vms_tart_utm_parallels_vbox(sim):
    sim({"tart", "utmctl", "prlctl", "VBoxManage"}, {
        "tart list": json.dumps([{"Name": "sequoia", "OS": "darwin", "State": "running", "Source": "local"},
                                 {"Name": "ghcr.io/x", "Source": "oci"}]),
        "utmctl list": "UUID Status Name\naaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee started Windows 11\n",
        "prlctl list": json.dumps([{"uuid": "{bbbbbbbb-bbbb-cccc-dddd-eeeeeeeeeeee}", "name": "Ubuntu", "status": "stopped"}]),
        "/usr/bin/VBoxManage list vms": '"Fedora" {cccccccc-bbbb-cccc-dddd-eeeeeeeeeeee}\n',
        "/usr/bin/VBoxManage list runningvms": "",
    })
    por_id = {e.id: e for e in E.detect_vms()}
    assert por_id["tart:sequoia"].kind == "macos" and por_id["tart:sequoia"].state == "booted"
    assert "tart:ghcr.io/x" not in por_id
    assert por_id["utm:aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"].kind == "windows"
    assert por_id["parallels:bbbbbbbb-bbbb-cccc-dddd-eeeeeeeeeeee"].kind == "linux"
    assert por_id["vbox:cccccccc-bbbb-cccc-dddd-eeeeeeeeeeee"].state == "stopped"


def test_contenedor_docker(sim):
    sim({"docker"}, {"/usr/bin/docker info": "27.0", "/usr/bin/docker version": "27.0", "/usr/bin/docker inspect": "true"})
    (e,) = E.detect_container()
    assert e.id == "docker:linux" and e.state == "booted" and e.can_exec


def test_contenedor_con_motor_parado(sim):
    sim({"docker"}, {"/usr/bin/docker version": (1, "")})
    assert E.detect_container()[0].reason == "engine_stopped"


def test_lista_completa_siempre_tiene_los_cinco_sistemas(sim):
    sim(set(), {}, mac=False)
    kinds = {e.kind for e in E.detect_all(force=True)}
    assert kinds == {"local", "ios", "android", "macos", "windows", "linux"}


def test_un_detector_que_revienta_no_tumba_la_lista(sim, monkeypatch):
    sim(set(), {})
    monkeypatch.setattr(E, "detect_vms", lambda: 1 / 0)
    assert any(e.id == "local" for e in E.detect_all(force=True))


def test_herramienta_colgada_no_bloquea(sim):
    sim({"xcrun"}, {"xcrun simctl": subprocess.TimeoutExpired("xcrun", 4)})
    assert E.detect_ios()[0].reason == "no_simulators"


def test_arrancar_y_capturar_simulador(sim):
    f = sim({"xcrun"}, {"xcrun simctl list": SIMCTL, "xcrun simctl boot": "", "open -a Simulator": "",
                        "xcrun simctl io": PNG})
    e = E.find(f"ios:{UDID}")
    E.start(e)
    assert ["xcrun", "simctl", "boot", UDID] in f.llamadas
    assert E.screen(e) == PNG


def test_exec_solo_en_contenedor_y_android(sim):
    sim({"docker"}, {"/usr/bin/docker info": "1", "/usr/bin/docker version": "1", "/usr/bin/docker inspect": "true"})
    e = E.find("docker:linux")
    assert E.exec_argv(e, ["ls", "-la"]) == ["/usr/bin/docker", "exec", E.CONTAINER, "ls", "-la"]
    with pytest.raises(E.EnvError):
        E.exec_argv(E.find("local"), ["ls"])


# ── rutas HTTP reales ─────────────────────────────────────────────────────────

@pytest.fixture
def cliente(tmp_path, monkeypatch, sim):
    from tests.test_agent_loop import _client
    sim({"xcrun", "docker"}, {"xcrun simctl list": SIMCTL, "xcrun simctl boot": "", "xcrun simctl shutdown": "",
                              "open -a Simulator": "", "xcrun simctl io": PNG,
                              "/usr/bin/docker info": "1", "/usr/bin/docker version": "1",
                              "/usr/bin/docker inspect": "true", "/usr/bin/docker exec": "hola\n"})
    with _client(tmp_path, monkeypatch) as c:
        yield c


def test_rutas_de_entornos(cliente):
    """Entornos de Code por HTTP: lista, arrancar/apagar con confirmación, pantalla y exec."""
    c = cliente
    r = c.get("/api/code/environments?refresh=1")
    assert r.status_code == 200
    ids = {e["id"] for e in r.json()["environments"]}
    assert {"local", f"ios:{UDID}", "docker:linux"} <= ids
    assert c.post(f"/api/code/environments/ios:{UDID}/start", json={}).status_code == 428
    assert c.post(f"/api/code/environments/ios:{UDID}/start", json={"confirm": True}).status_code == 200
    assert c.post(f"/api/code/environments/ios:{UDID}/stop", json={"confirm": True}).status_code == 200
    s = c.get(f"/api/code/environments/ios:{UDID}/screen")
    assert s.status_code == 200 and s.headers["content-type"] == "image/png" and s.content == PNG
    assert c.get("/api/code/environments/local/screen").status_code == 404
    assert c.post("/api/code/environments/nope/start", json={"confirm": True}).status_code == 404
    assert c.post("/api/code/environments/docker:linux/exec", json={"confirm": True, "argv": ["echo", "hola"]}).status_code == 428   # AME-030: sin recibo no se ejecuta
    rec = c.post("/api/code/environments/docker:linux/receipt", json={"confirm": True, "action": "exec", "argv": ["echo", "hola"]}).json()["receipt"]
    x = c.post("/api/code/environments/docker:linux/exec", json={"confirm": True, "argv": ["echo", "hola"], "receipt": rec})
    assert x.status_code == 200 and x.json()["output"] == "hola\n"
    assert c.post("/api/code/environments/docker:linux/exec", json={"confirm": True, "argv": "echo"}).status_code == 422
    assert c.post("/api/code/environments/local/exec", json={"confirm": True, "argv": ["ls"]}).status_code == 400
