"""Lote TELEMETRÍA · eval/monitor.py con fakes de ioreg/pmset/sysctl/ps/powermetrics/psutil (sin macOS, sin sudo, sin red).

Comprueba: análisis de las salidas reales de macOS (incluidos los mA en complemento a dos de ioreg), W = V·I solo en batería,
SystemLoad con cargador, powermetrics (plist separados por NUL), que NUNCA se pide contraseña (siempre `sudo -n`), energía integrada
en J/Wh por tramo, extrapolación marcada como «estimado», grupos de procesos (ollama/runner/andromeda) y degradación sin batería."""
import io
import plistlib
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))

from eval import monitor as mo  # noqa: E402

IOREG_BATERIA = """+-o AppleSmartBattery  <class AppleSmartBattery, id 0x100000a1b, registered, matched, active, busy 0 (0 ms), retain 7>
    {
      "ExternalConnected" = No
      "Voltage" = 12000
      "Amperage" = 18446744073709549616
      "InstantAmperage" = 18446744073709549616
      "CurrentCapacity" = 85
      "MaxCapacity" = 100
      "IsCharging" = No
      "PowerTelemetryData" = {"SystemLoad"=23500,"SystemPowerIn"=0,"BatteryPower"=24000,"SystemVoltageIn"=0}
      "AdapterDetails" = {"FamilyCode"=0}
    }
"""
IOREG_CARGADOR = IOREG_BATERIA.replace('"ExternalConnected" = No', '"ExternalConnected" = Yes').replace(
    "18446744073709549616", "1500").replace('"IsCharging" = No', '"IsCharging" = Yes').replace(
    '"AdapterDetails" = {"FamilyCode"=0}', '"AdapterDetails" = {"Watts"=96,"FamilyCode"=1}')
PMSET_THERM = """Note: No thermal warning level has been recorded
Note: No performance warning level has been recorded
2026-11-24 10:00:00 +0100 CPU Power notify
	CPU_Scheduler_Limit 	= 100
	CPU_Available_CPUs 	= 16
	CPU_Speed_Limit 	= 80
"""
PS = """    1     0   0.0   1000 /sbin/launchd
  500     1  50.0 204800 /usr/local/bin/ollama serve
  501   500 300.0 8388608 /Applications/Ollama.app/Contents/Resources/ollama runner --model /x --port 5000
  900     1  10.0  51200 /usr/bin/python3 -m pytest
  901   900  20.0 102400 /usr/bin/python3 -m uvicorn main:app --port 8000
  777     1  99.0  10000 /Applications/Safari.app/Contents/MacOS/Safari
"""


def plist_pm(cpu=4000.0, gpu=12000.0, ane=0.0, idle=0.25, termico="Nominal"):
    return plistlib.dumps({"processor": {"cpu_power": cpu, "gpu_power": gpu, "ane_power": ane, "combined_power": cpu + gpu + ane},
                           "gpu": {"idle_ratio": idle, "freq_hz": 1398000000.0}, "thermal_pressure": termico})


class Run:
    """`run(cmd, timeout)` falso: responde por prefijo de orden y apunta las órdenes que se lanzaron."""

    def __init__(self, tabla: dict):
        self.tabla, self.ordenes = tabla, []

    def __call__(self, cmd, timeout=3.0):
        self.ordenes.append(list(cmd))
        clave = " ".join(cmd)
        for k, v in self.tabla.items():
            if clave.startswith(k):
                return v
        return 1, ""


def mac_run(bateria=IOREG_BATERIA, sudo_ok=False, gpu=None):
    return Run({"ioreg -rn AppleSmartBattery": (0, bateria), "pmset -g ac": (0, "No adapter attached.\n"), "pmset -g therm": (0, PMSET_THERM),
                "sysctl vm.swapusage": (0, "vm.swapusage: total = 2048.00M  used = 512.50M  free = 1535.50M  (encrypted)\n"),
                "sysctl -n kern.memorystatus_vm_pressure_level": (0, "1\n"), "ps -A": (0, PS),
                "ioreg -r -d 1 -c IOAccelerator": (0, gpu or ""), "sudo -n true": (0 if sudo_ok else 1, ""),
                "sw_vers -productVersion": (0, "27.0\n"), "sysctl -n machdep.cpu.brand_string": (0, "Apple M4 Max\n"),
                "sysctl -n hw.memsize": (0, str(48 * 2**30) + "\n"), "sysctl -n hw.perflevel0.physicalcpu": (0, "12\n"),
                "sysctl -n hw.perflevel1.physicalcpu": (0, "4\n"), "system_profiler SPDisplaysDataType": (0, "  Total Number of Cores: 40\n")})


def sondas_mac(**kw):
    run = kw.pop("run", None) or mac_run(**kw)
    s = mo.Sondas(run=run, psutil_mod=None, plataforma="Darwin", which=lambda n: "/usr/bin/" + n, euid=501, pid_propio=900)
    s.ncpu = 16
    return s, run


class Reloj:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


# ── analizadores ─────────────────────────────────────────────────────────────────────────────────────────────────────
def test_ioreg_bateria_complemento_a_dos_y_potencia_en_bateria():
    b = mo.parse_ioreg_bateria(IOREG_BATERIA)
    assert b["voltaje_mv"] == 12000 and b["amperaje_ma"] == -2000 and b["externa"] is False and b["carga_pct"] == 85
    w, fuente = mo.potencia_bateria(b)
    assert w == 24.0 and fuente == "medido (ioreg batería V·I)"


def test_ioreg_con_cargador_usa_systemload_y_sin_el_no_inventa():
    b = mo.parse_ioreg_bateria(IOREG_CARGADOR)
    assert b["externa"] is True and b["amperaje_ma"] == 1500 and b["adaptador_w"] == 96
    assert mo.potencia_bateria(b) == (23.5, "medido (ioreg PowerTelemetryData.SystemLoad)")
    sin_tel = mo.parse_ioreg_bateria(IOREG_CARGADOR.replace('"PowerTelemetryData" = {"SystemLoad"=23500,"SystemPowerIn"=0,"BatteryPower"=24000,"SystemVoltageIn"=0}', ""))
    w, fuente = mo.potencia_bateria(sin_tel)
    assert w is None and fuente.startswith("no disponible") and "powermetrics" in fuente
    assert mo.potencia_bateria(None)[1].startswith("no disponible (sin batería")
    assert mo.parse_ioreg_bateria("") is None


def test_pmset_sysctl_y_gpu_ioreg():
    t = mo.parse_pmset_therm(PMSET_THERM)
    assert t == {"limite_velocidad_pct": 80, "limite_planificador_pct": 100, "cpus_disponibles": 16}
    assert mo.parse_pmset_ac("Wattage = 96W\nFamily Code = 0x1\n") == {"conectado": True, "vatios": 96}
    assert mo.parse_pmset_ac("No adapter attached.\n") == {"conectado": False, "vatios": None}
    assert mo.parse_vm_swap("vm.swapusage: total = 2048.00M  used = 1.50G  free = 0.5G") == 1536.0
    g = mo.parse_ioreg_gpu('"PerformanceStatistics" = {"In use system memory"=2147483648,"Device Utilization %"=73,"Renderer Utilization %"=70}')
    assert g == {"gpu_uso_pct": 73.0, "gpu_mem_mb": 2048.0}
    assert mo.parse_ioreg_gpu("nada") is None


def test_powermetrics_plist_separados_por_nul_y_resto_pendiente():
    buf = plist_pm() + b"\x00" + plist_pm(cpu=1000, gpu=0, idle=1.0, termico="Serious") + b"\x00" + plist_pm()[:40]
    muestras, resto = mo.trocear_plists(buf)
    assert len(muestras) == 2 and resto == plist_pm()[:40]
    a, b = (mo.parse_powermetrics(d) for d in muestras)
    assert a == {"cpu_mw": 4000.0, "gpu_mw": 12000.0, "ane_mw": 0.0, "combinado_mw": 16000.0, "gpu_uso_pct": 75.0, "gpu_mhz": 1398.0, "termico": "Nominal"}
    assert b["gpu_uso_pct"] == 0.0 and b["termico"] == "Serious"


def test_percentil():
    assert mo.percentil([1, 2, 3, 4], 0.5) == 2.5 and mo.percentil([10], 0.95) == 10 and mo.percentil([None], 0.5) is None
    assert mo.percentil(list(range(1, 101)), 0.95) == 95.05


# ── permisos: nunca pedir contraseña ──────────────────────────────────────────────────────────────────────────────────
def test_powermetrics_sin_permiso_no_pide_contrasena_y_degrada():
    s, run = sondas_mac(sudo_ok=False)
    ok, motivo = s.powermetrics_estado("auto")
    assert not ok and motivo.startswith("no disponible") and "sudo" in motivo
    assert all(o[:2] == ["sudo", "-n"] for o in run.ordenes if o[0] == "sudo")      # -n: falla al instante en vez de preguntar
    m = mo.Monitor(1.0, sondas=s, powermetrics="auto")
    assert m.pm is None and m.pm_motivo == motivo


@pytest.mark.parametrize("plataforma,which,euid,sudo,esperado", [
    ("Linux", "x", 501, True, (False, "no disponible (no es macOS)")),
    ("Darwin", None, 501, True, (False, "no disponible (no se encuentra powermetrics)")),
    ("Darwin", "x", 0, False, (True, "medido (powermetrics como root)")),
    ("Darwin", "x", 501, True, (True, "medido (sudo -n powermetrics)")),
])
def test_powermetrics_estado(plataforma, which, euid, sudo, esperado):
    s = mo.Sondas(run=mac_run(sudo_ok=sudo), psutil_mod=None, plataforma=plataforma, which=lambda n: which, euid=euid)
    assert s.powermetrics_estado("auto") == esperado
    assert s.powermetrics_estado("no")[0] is False


def test_powermetrics_lector_con_popen_falso():
    datos = plist_pm() + b"\x00" + plist_pm(cpu=6000, gpu=10000) + b"\x00"
    lanzadas = []

    def popen(cmd, **kw):
        lanzadas.append(cmd)
        return SimpleNamespace(stdout=io.BytesIO(datos), stderr=io.BytesIO(b""), terminate=lambda: None, wait=lambda t=None: 0, kill=lambda: None)
    pm = mo.Powermetrics(popen=popen, intervalo_ms=500)
    assert pm.iniciar()
    pm._hilo.join(5)
    assert lanzadas[0][:3] == ["sudo", "-n", "powermetrics"] and "-f" in lanzadas[0] and "plist" in lanzadas[0]
    assert pm.muestras == 2 and pm.ultima["combinado_mw"] == 16000.0 and pm.ultima["cpu_mw"] == 6000.0


def test_powermetrics_que_falla_deja_motivo():
    def popen(cmd, **kw):
        return SimpleNamespace(stdout=io.BytesIO(b""), stderr=io.BytesIO(b"powermetrics must be invoked as the superuser"),
                               terminate=lambda: None, wait=lambda t=None: 0, kill=lambda: None)
    pm = mo.Powermetrics(popen=popen)
    pm.iniciar()
    pm._hilo.join(5)
    assert pm.muestras == 0 and "superuser" in pm.error


# ── procesos ─────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_procesos_por_ps_agrupa_ollama_runner_y_andromeda():
    s, _ = sondas_mac()
    g = s.procesos()
    assert g["_fuente"] == "medido (ps: media móvil de macOS)"
    assert g["ollama"]["n"] == 2 and g["ollama"]["rss_mb"] == round((204800 + 8388608) / 1024, 2)
    assert g["ollama"]["runner_rss_mb"] == 8192.0 and g["ollama"]["cpu_pct"] == round(350 / 16, 2)    # % del equipo entero
    assert g["andromeda"]["n"] == 2                     # este proceso (900) y su hijo uvicorn (901); Safari no cuenta
    assert "Safari" not in str(g)


def test_procesos_con_psutil_falso():
    class P:
        def __init__(self, pid, ppid, name, cmd, cpu, rss):
            self.info = {"pid": pid, "ppid": ppid, "name": name, "cmdline": cmd.split()}
            self._cpu, self._rss = cpu, rss

        def cpu_percent(self, _):
            return self._cpu

        def memory_info(self):
            return SimpleNamespace(rss=self._rss)
    procs = [P(10, 1, "ollama", "ollama serve", 80, 2**30), P(11, 10, "ollama", "ollama runner --model x", 400, 8 * 2**30), P(5, 1, "python3", "python3 x", 20, 2**28)]
    ps = SimpleNamespace(process_iter=lambda attrs: procs, cpu_percent=lambda _: 42.0,
                         virtual_memory=lambda: SimpleNamespace(total=48 * 2**30, available=16 * 2**30, percent=66.7),
                         swap_memory=lambda: SimpleNamespace(used=512 * 2**20))
    s = mo.Sondas(run=Run({}), psutil_mod=ps, plataforma="Linux", pid_propio=5)
    s.ncpu = 16
    g = s.procesos()
    assert g["_fuente"] == "medido (psutil)" and g["ollama"]["cpu_pct"] == 30.0 and g["ollama"]["runner_rss_mb"] == 8192.0
    assert g["andromeda"]["rss_mb"] == 256.0
    assert s.memoria() == {"ram_total_mb": 49152, "ram_usada_mb": 32768, "ram_pct": 66.7, "swap_usada_mb": 512.0}
    assert s.cpu_total() == 42.0


# ── monitor: energía por tramo ───────────────────────────────────────────────────────────────────────────────────────
def test_monitor_energia_en_bateria_j_wh_y_picos():
    s, _ = sondas_mac()
    reloj = Reloj()
    m = mo.Monitor(1.0, sondas=s, powermetrics="no", reloj=reloj)
    for _ in range(11):                                  # 11 muestras en 10 s, todas a 24 W
        m.muestrear()
        reloj.t += 1.0
    r = m.resumen(100.0, 110.0)
    assert r["n_muestras"] == 11 and r["potencia_media_w"] == 24.0 and r["potencia_pico_w"] == 24.0
    assert r["energia_j"] == 240.0 and r["energia_wh"] == round(240 / 3600, 6)
    assert r["energia_fuente"] == "medido (ioreg batería V·I) [sistema completo]" and r["extrapolado"] is False
    assert r["cpu_limite_velocidad_min_pct"] == 80 and r["termico_peor"] == "limitado"           # pmset: CPU_Speed_Limit 80 = throttling
    assert r["swap_pico_mb"] == 512.5 and r["presion_memoria_peor"] == "normal"
    assert r["rss_ollama_runner_pico_mb"] == 8192.0 and r["gpu_fuente"].startswith("no disponible")


def test_monitor_sin_muestras_en_el_tramo_extrapola_y_lo_marca():
    s, _ = sondas_mac()
    reloj = Reloj()
    m = mo.Monitor(1.0, sondas=s, powermetrics="no", reloj=reloj)
    m.muestrear()
    r = m.resumen(100.5, 100.9)                          # tramo de 0,4 s sin ninguna muestra dentro
    assert r["extrapolado"] and r["n_muestras"] == 0 and r["energia_j"] == round(24 * 0.4, 3)
    assert r["energia_fuente"].startswith("estimado (1 muestra extrapolada")


def test_monitor_powermetrics_y_bateria_prefiere_sistema_y_guarda_soc():
    s, _ = sondas_mac(sudo_ok=True)
    datos = (plist_pm() + b"\x00") * 3

    def popen(cmd, **kw):
        return SimpleNamespace(stdout=io.BytesIO(datos), stderr=io.BytesIO(b""), terminate=lambda: None, wait=lambda t=None: 0, kill=lambda: None)
    m = mo.Monitor(0.5, sondas=s, powermetrics="auto", popen=popen)
    assert m.pm is not None and m.pm_motivo == "medido (sudo -n powermetrics)"
    m.pm.iniciar()
    m.pm._hilo.join(5)
    t0 = m.ahora()
    m.muestrear()
    time.sleep(0.01)
    m.muestrear()
    r = m.resumen(t0, m.ahora())
    assert r["soc"]["potencia_media_w"] == 16.0 and r["soc"]["fuente"] == "medido (powermetrics CPU+GPU+ANE)"
    assert r["sistema"]["potencia_media_w"] == 24.0 and r["energia_fuente"].endswith("[sistema completo]")
    assert r["gpu_uso_media_pct"] == 75.0 and r["gpu_fuente"] == "medido (powermetrics)" and r["termico_peor"] == "Nominal"
    assert r["gpu_potencia_media_w"] == 12.0


def test_monitor_sin_bateria_ni_powermetrics_no_inventa_energia_y_usa_gpu_ioreg():
    s, _ = sondas_mac(bateria="", gpu='"Device Utilization %"=40')
    reloj = Reloj()
    m = mo.Monitor(1.0, sondas=s, powermetrics="auto", reloj=reloj)
    m.muestrear()
    reloj.t += 1
    m.muestrear()
    r = m.resumen(100, 101)
    assert r["energia_j"] is None and r["potencia_media_w"] is None
    assert "sin batería" in r["energia_fuente"] and "powermetrics" in r["energia_fuente"]
    assert r["gpu_uso_media_pct"] == 40.0 and r["gpu_fuente"] == "medido (ioreg IOAccelerator)"


def test_linux_bateria_sysfs_y_sin_bateria(tmp_path):
    bat = tmp_path / "class" / "power_supply" / "BAT0"
    bat.mkdir(parents=True)
    for k, v in {"voltage_now": "11500000", "current_now": "1000000", "power_now": "11500000", "status": "Discharging", "capacity": "70"}.items():
        (bat / k).write_text(v)
    s = mo.Sondas(run=Run({}), psutil_mod=None, plataforma="Linux", sys_root=str(tmp_path))
    m = mo.Monitor(1.0, sondas=s, powermetrics="auto", reloj=Reloj())
    x = m.muestrear()
    assert x["sistema_w"] == 11.5 and x["sistema_fuente"] == "medido (sysfs batería V·I)"
    s2 = mo.Sondas(run=Run({}), psutil_mod=None, plataforma="Linux", sys_root=str(tmp_path / "nada"))
    assert s2.bateria() is None and mo.Monitor(1.0, sondas=s2).pm_motivo == "no disponible (no es macOS)"


def test_tramo_hilo_y_equipo_mac():
    s, _ = sondas_mac()
    m = mo.Monitor(0.2, sondas=s, powermetrics="no").iniciar()
    with m.tramo("unidad") as d:
        time.sleep(0.5)
    m.parar()
    assert len(m.muestras) >= 2 and m.tramos[0]["nombre"] == "unidad" and m.tramos[0]["recursos"]["n_muestras"] >= 1
    assert d["recursos"]["energia_j"] is not None
    e = s.equipo()
    assert e["chip"] == "Apple M4 Max" and e["version_so"] == "27.0" and e["ram_gb"] == 48.0 and e["nucleos_p"] == 12 and e["gpu_nucleos"] == 40
    i = m.info()
    assert i["potencia_sistema"] == "medido (ioreg batería V·I)" and i["powermetrics"].startswith("desactivado")
