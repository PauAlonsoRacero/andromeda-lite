"""Panel Sistema (1.4): tipo de equipo, muestreo bajo demanda, degradación sin sensores y privacidad del informe."""
import getpass
import os
import socket
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core import sysmon as sm


@pytest.mark.parametrize("codes,kind", [([8], "laptop"), ([9], "laptop"), ([10], "laptop"), ([14], "laptop"), ([3], "tower"), ([4], "tower"), ([6], "tower"),
                                        ([7], "tower"), ([13], "aio"), ([35], "minipc"), ([17], "server"), ([], "generic"), (None, "generic"), (["x"], "generic"), ([2], "generic")])
def test_tabla_de_chasis(codes, kind):
    assert sm.classify_chassis(codes) == kind


@pytest.mark.parametrize("name,model,kind", [("MacBook Pro", None, "laptop"), ("Mac mini", None, "minipc"), ("Mac Studio", None, "minipc"), ("iMac", None, "aio"),
                                             (None, "Macmini9,1", "minipc"), (None, "MacBookAir10,1", "laptop"), (None, "Mac14,3", "generic")])
def test_mac(name, model, kind):
    assert sm.classify_mac(name, model) == kind


def test_sin_bateria_ni_sensores_no_falla(monkeypatch):
    ps = sm._psutil()
    monkeypatch.setattr(ps, "sensors_battery", lambda: None)
    monkeypatch.setattr(ps, "sensors_temperatures", lambda: (_ for _ in ()).throw(AttributeError("no existe en este sistema")), raising=False)
    s = sm.Sampler(gpu_sampler=lambda: None)
    s.sample(); out = s.sample()
    assert out["battery"] is None and out["temps"] == [] and out["gpus"] == []
    assert out["cpu"]["total_pct"] is not None and out["mem"]["total_gb"] > 0


def test_cero_muestreo_con_el_panel_cerrado_y_sin_nvml(monkeypatch):
    s = sm.Sampler(gpu_sampler=lambda: None)
    assert s.count == 0                                   # crear el muestreador no mide nada: no hay hilos ni temporizadores
    s.sample(); s.sample()
    assert s.count == 2
    assert "pynvml" not in sys.modules and "pyrsmi" not in sys.modules      # sin NVML ni ROCm cargados


def test_sin_gpu_no_se_reintenta_cada_muestra():
    llamadas = []
    t = [0.0]
    s = sm.Sampler(gpu_sampler=lambda: llamadas.append(1) or None, clock=lambda: t[0])
    for _ in range(5):
        s.sample()
    assert len(llamadas) == 1
    t[0] = 31.0
    s.sample()
    assert len(llamadas) == 2


def test_tasas_de_disco_y_red_salen_de_la_diferencia_de_contadores():
    t = [0.0]
    s = sm.Sampler(gpu_sampler=lambda: None, clock=lambda: t[0])
    s.sample()
    t[0] = 2.0
    out = s.sample()
    assert all(v is None or v >= 0 for v in out["io"].values())


def test_avisos_solo_con_datos_reales():
    base = {"swap": {"total_gb": 0, "used_pct": 0}, "mem": {"used_pct": 40}, "gpus": [{"vram_pct": None, "temp_c": None}], "temps": [], "battery": None}
    assert sm.alerts(base) == []
    hot = {"swap": {"total_gb": 8, "used_pct": 70}, "mem": {"used_pct": 95}, "gpus": [{"vram_pct": 96, "temp_c": 90}], "temps": [{"c": 97}],
           "battery": {"pct": 10, "plugged": False}}
    assert {a["code"] for a in sm.alerts(hot)} == {"swap_high", "ram_high", "vram_high", "gpu_hot", "cpu_hot", "battery_low"}


def test_monitor_externo_solo_loopback_y_puertos_sin_privilegios():
    assert sm.read_external(80)[1] == "port" and sm.read_external(70000)[1] == "port" and sm.read_external("8085")[1] == "port"
    usados = []
    tree = {"Text": "Sensor", "Children": [{"Text": "PC", "Children": [{"Text": "CPU", "Children": [{"Text": "Core #1", "Value": "54,5 °C", "Children": []},
            {"Text": "Load", "Value": "12 %", "Children": []}]}]}]}
    temps, err = sm.read_external(8085, fetch=lambda p: usados.append(p) or tree)
    assert err is None and temps[0]["c"] == 54.5 and "Core #1" in temps[0]["name"] and usados == [8085]
    assert sm.read_external(8085, fetch=lambda p: {"raro": 1})[1] == "no_temps"
    assert sm.read_external(8085, fetch=lambda p: (_ for _ in ()).throw(OSError()))[1] == "unreachable"


def test_el_informe_de_soporte_no_lleva_datos_personales():
    txt = sm.support_text({**sm.static_info(None, "0.5.0"), "app_version": "1.4"})
    for secreto in (socket.gethostname(), getpass.getuser(), str(Path.home()), os.environ.get("USERNAME", "")):
        if len(secreto) >= 4:                              # un nombre de 1-3 letras casaría con cualquier palabra
            assert secreto not in txt, secreto
    assert "Andromeda" in txt and "CPU" in txt


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "data")); monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "ws"))
    monkeypatch.setenv("ANDROMEDA_ENVIRONMENT", "test"); monkeypatch.setenv("ANDROMEDA_RATE_LIMIT", "0"); monkeypatch.setenv("ANDROMEDA_SECRETS_BACKEND", "file")
    (tmp_path / "ws").mkdir()
    from app import create_app
    with TestClient(create_app()) as c:
        yield c


def test_rutas_y_arranque_sin_medir(client):
    antes = sm.SAMPLER.count
    assert client.get("/api/system/info").json()["machine"]["kind"] in {"laptop", "tower", "aio", "minipc", "server", "generic"}
    assert sm.SAMPLER.count == antes                      # pedir información estática no es muestrear
    j = client.get("/api/system/sample").json()
    assert sm.SAMPLER.count == antes + 1 and "alerts" in j["sample"] and "reachable" in j["ollama"]
    assert client.get("/api/system/support-info").json()["text"].startswith("Andromeda")
    assert client.post("/api/system/external-test", json={"port": 22}).status_code == 400
    procs = client.get("/api/system/processes").json()["processes"]
    assert any(p["mine"] for p in procs) and all("cmdline" not in p for p in procs)


def test_el_flujo_se_cierra_y_hay_tope(client, monkeypatch):
    from starlette.requests import Request

    from app.routes import sysmon as rs
    # El TestClient de Starlette 1.x no envía http.disconnect al cerrar un stream (uvicorn sí): sin esto el generador no acaba
    # y la suite se cuelga. Se simula que el cliente se va tras dos muestras y se comprueba que el contador vuelve a cero.
    llamadas = {"n": 0}

    async def desconecta_tras_dos(self):
        llamadas["n"] += 1
        return llamadas["n"] > 2
    monkeypatch.setattr(Request, "is_disconnected", desconecta_tras_dos)
    with client.stream("GET", "/api/system/stream?interval=0.5") as r:
        assert r.status_code == 200
        eventos = sum(1 for line in r.iter_lines() if line.startswith("data:"))
    assert eventos == 2
    assert rs._streams == 0                                        # el flujo cerrado ya no cuenta
    rs._streams = rs.MAX_STREAMS
    try:
        assert client.get("/api/system/stream").status_code == 429
    finally:
        rs._streams = 0
