#!/usr/bin/env python3
"""Monitor de recursos y energía para los bancos (lote TELEMETRÍA). Muestrea en un hilo cada 0,5–1 s y resume por tramos.

Qué mide, y de dónde sale cada cifra (cada valor lleva su FUENTE: «medido (…)», «estimado (…)» o «no disponible (motivo)»):
  · CPU total y por grupo de procesos (andromeda = este proceso, sus hijos y el backend; ollama = `ollama serve`, `ollama runner`,
    `llama-server`, `ollama_llama_server`, runners MLX y cualquier hijo de ollama; se anotan los nombres vistos y el «footprint» si psutil lo da):
    psutil si está instalado; si no, `ps` (en macOS `ps` da una media móvil: se marca).
  · RAM del sistema, RSS por grupo, swap y presión de memoria (`sysctl kern.memorystatus_vm_pressure_level` en macOS).
  · Estado térmico: `pmset -g therm` (límite de velocidad de CPU) y, con powermetrics, la presión térmica (Nominal/Fair/Serious/Critical).
  · Carga media (os.getloadavg).
  · Energía en macOS:
      - batería: `ioreg -rn AppleSmartBattery` → Voltage (mV) · InstantAmperage/Amperage (mA) → W = V·I cuando está EN BATERÍA;
        con cargador, si el Mac publica `PowerTelemetryData.SystemLoad` (mW) se usa como potencia del sistema (medido);
      - cargador: `pmset -g ac` (vatios) — solo informativo;
      - SoC: SOLO si `sudo -n powermetrics` funciona sin contraseña (o el proceso ya es root): potencia CPU/GPU/ANE (mW) y uso de GPU.
        NUNCA se pide contraseña desde Python: el script de doble clic puede preguntar (s/N) y dejar sudo activo.
  · GPU (Apple Silicon): powermetrics (uso = 1 − idle_ratio); si no, `ioreg -r -d 1 -c IOAccelerator` («Device Utilization %»).
  · Linux (para pruebas/servidores): /sys/class/power_supply (batería), /proc/meminfo; nada de lo de macOS es obligatorio.
Energía de un tramo = potencia media × duración (J; también Wh). Con una sola muestra en el tramo se extrapola y se marca «estimado».

Sin dependencias nuevas obligatorias. Todo lo externo pasa por `Sondas(run=…, psutil_mod=…)` para poder probarlo con fakes.

  python -m eval.monitor --segundos 10            # muestra 10 s y escribe un resumen (útil para comprobar fuentes en el Mac)
"""
from __future__ import annotations

import argparse
import json
import math
import os
import platform
import plistlib
import re
import shutil
import subprocess  # nosec B404 — solo órdenes fijas de solo lectura (ioreg, pmset, sysctl, ps, powermetrics)
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Callable

_AUTO = object()
TERMICO_ORDEN = {"nominal": 0, "fair": 1, "moderate": 1, "serious": 2, "heavy": 2, "critical": 3, "trapping": 3, "sleeping": 3}
PM_SAMPLERS = "cpu_power,gpu_power,ane_power,thermal"


# ── utilidades ─────────────────────────────────────────────────────────────────────────────────────────────────────────
def percentil(xs, p: float):
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return None
    k = (len(xs) - 1) * p
    lo, hi = math.floor(k), math.ceil(k)
    return round(xs[lo] + (xs[hi] - xs[lo]) * (k - lo), 3)


def _media(xs):
    xs = [x for x in xs if x is not None]
    return round(sum(xs) / len(xs), 3) if xs else None


def _max(xs):
    xs = [x for x in xs if x is not None]
    return round(max(xs), 3) if xs else None


def _run_real(cmd: list[str], timeout: float = 3.0) -> tuple[int, str]:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)  # nosec B603
        return r.returncode, r.stdout
    except (OSError, subprocess.SubprocessError):
        return 127, ""


def _firmado64(v: int) -> int:
    """ioreg escribe los mA negativos como enteros sin signo de 64 bits (p. ej. 18446744073709550000)."""
    return v - 2**64 if v >= 2**63 else v


# ── analizadores (puros: se prueban con texto de ejemplo) ──────────────────────────────────────────────────────────────
def parse_ioreg_bateria(texto: str) -> dict | None:
    """Salida de `ioreg -rn AppleSmartBattery` → mV, mA (con signo), externa, carga %, potencia del sistema (mW) si la hay."""
    if not texto or "Voltage" not in texto:
        return None
    def entero(clave):
        m = re.search(rf'^\s*"{clave}"\s*=\s*(-?\d+)\s*$', texto, re.M)
        return _firmado64(int(m.group(1))) if m else None

    def booleano(clave):
        m = re.search(rf'^\s*"{clave}"\s*=\s*(Yes|No)\s*$', texto, re.M)
        return None if not m else m.group(1) == "Yes"

    def anidado(clave):
        m = re.search(rf'"{clave}"\s*=\s*(-?\d+)', texto)
        return _firmado64(int(m.group(1))) if m else None
    amper = entero("InstantAmperage")
    if amper is None:
        amper = entero("Amperage")
    actual, maxima = entero("CurrentCapacity"), entero("MaxCapacity")
    pct = actual if (maxima in (None, 100) and actual is not None and actual <= 100) else (
        round(100 * actual / maxima, 1) if actual is not None and maxima else None)
    out = {"voltaje_mv": entero("Voltage"), "amperaje_ma": amper, "externa": booleano("ExternalConnected"),
           "cargando": booleano("IsCharging"), "carga_pct": pct,
           "sistema_mw": anidado("SystemLoad"), "entrada_mw": anidado("SystemPowerIn"), "bateria_mw": anidado("BatteryPower")}
    m = re.search(r'"AdapterDetails"\s*=\s*\{[^}]*"Watts"\s*=\s*(\d+)', texto)
    out["adaptador_w"] = int(m.group(1)) if m else None
    return out


def potencia_bateria(b: dict | None) -> tuple[float | None, str]:
    """Potencia del SISTEMA a partir de la batería. En batería: V·I (descargando). Con cargador: SystemLoad si existe."""
    if not b:
        return None, "no disponible (sin batería: equipo de sobremesa o sin datos de ioreg)"
    if b.get("externa") is False and b.get("voltaje_mv") and b.get("amperaje_ma") is not None and b["amperaje_ma"] < 0:
        return round(b["voltaje_mv"] / 1000 * abs(b["amperaje_ma"]) / 1000, 3), f"medido ({b.get('origen', 'ioreg')} batería V·I)"
    if b.get("sistema_mw"):
        return round(b["sistema_mw"] / 1000, 3), "medido (ioreg PowerTelemetryData.SystemLoad)"
    if b.get("externa"):
        return None, "no disponible (con cargador la batería no da la potencia del sistema; usa powermetrics)"
    return None, "no disponible (la batería no informa de corriente de descarga)"


def parse_pmset_ac(texto: str) -> dict:
    if not texto or "No adapter attached" in texto:
        return {"conectado": False if texto else None, "vatios": None}
    m = re.search(r"Wattage\s*=\s*(\d+)\s*W", texto)
    return {"conectado": True, "vatios": int(m.group(1)) if m else None}


def parse_pmset_therm(texto: str) -> dict:
    """`pmset -g therm`: CPU_Speed_Limit < 100 = la CPU está limitada (throttling)."""
    out: dict = {}
    for clave, k in (("CPU_Speed_Limit", "limite_velocidad_pct"), ("CPU_Scheduler_Limit", "limite_planificador_pct"),
                     ("CPU_Available_CPUs", "cpus_disponibles")):
        m = re.search(rf"{clave}\s*=\s*(\d+)", texto or "")
        if m:
            out[k] = int(m.group(1))
    m = re.search(r"thermal warning level.*?(\d+|has been recorded)", texto or "", re.I)
    if m and m.group(1).isdigit():
        out["aviso_termico"] = int(m.group(1))
    return out


def parse_vm_swap(texto: str) -> float | None:
    """`sysctl vm.swapusage` → MB usados."""
    m = re.search(r"used\s*=\s*([\d.]+)([MG])", texto or "")
    if not m:
        return None
    v = float(m.group(1))
    return round(v * 1024 if m.group(2) == "G" else v, 1)


def parse_ioreg_gpu(texto: str) -> dict | None:
    m = re.search(r'"Device Utilization %"\s*=\s*(\d+)', texto or "")
    if not m:
        return None
    mem = re.search(r'"In use system memory"\s*=\s*(\d+)', texto or "")
    return {"gpu_uso_pct": float(m.group(1)), "gpu_mem_mb": round(int(mem.group(1)) / 2**20, 1) if mem else None}


def _buscar(d, clave):
    if isinstance(d, dict):
        if clave in d:
            return d[clave]
        for v in d.values():
            r = _buscar(v, clave)
            if r is not None:
                return r
    return None


def parse_powermetrics(d: dict) -> dict:
    """Una muestra plist de powermetrics → mW de CPU/GPU/ANE, combinado, uso de GPU y presión térmica."""
    out: dict = {}
    for k, dst in (("cpu_power", "cpu_mw"), ("gpu_power", "gpu_mw"), ("ane_power", "ane_mw"), ("combined_power", "combinado_mw")):
        v = _buscar(d.get("processor") or {}, k)
        if v is None:
            v = _buscar(d, k)
        if isinstance(v, (int, float)):
            out[dst] = float(v)
    if "combinado_mw" not in out and any(k in out for k in ("cpu_mw", "gpu_mw", "ane_mw")):
        out["combinado_mw"] = sum(out.get(k, 0.0) for k in ("cpu_mw", "gpu_mw", "ane_mw"))
    gpu = d.get("gpu") or {}
    if isinstance(gpu.get("idle_ratio"), (int, float)):
        out["gpu_uso_pct"] = round((1 - float(gpu["idle_ratio"])) * 100, 1)
    if isinstance(gpu.get("freq_hz"), (int, float)):
        out["gpu_mhz"] = round(float(gpu["freq_hz"]) / (1e6 if gpu["freq_hz"] > 1e5 else 1), 0)
    tp = d.get("thermal_pressure")
    if isinstance(tp, str):
        out["termico"] = tp
    return out


def trocear_plists(buf: bytes) -> tuple[list[dict], bytes]:
    """powermetrics -f plist separa las muestras con NUL. Devuelve las completas y el resto pendiente."""
    partes = buf.split(b"\x00")
    completas, resto = partes[:-1], partes[-1]
    out = []
    for p in completas:
        p = p.strip()
        if not p:
            continue
        try:
            out.append(plistlib.loads(p))
        except Exception:                             # noqa: BLE001 — una muestra cortada se ignora
            continue
    return out, resto


# ── procesos de inferencia ─────────────────────────────────────────────────────────────────────────────────────────────
# Ollama cambia el nombre del proceso que carga el modelo según la versión: `ollama runner` (≤0.5), `ollama_llama_server`,
# `llama-server` (0.40 en el Mac de la evidencia del 24-nov: el monitor daba rss del runner = 0) y runners MLX en Apple Silicon.
NOMBRES_RUNNER = ("llama-server", "ollama_llama_server", "llama_server")
_MLX_RE = re.compile(r"(?:^|[\s/])((?:ollama[-_])?mlx(?:[-_.](?:lm|runner|server|engine)[\w.]*)?)(?=\s|$)", re.I)


def _base(nombre: str, cmd: str) -> str:
    return os.path.basename((cmd.split() or [nombre])[0]).lower() if cmd else (nombre or "").lower()


def rol_inferencia(nombre: str, cmd: str) -> str | None:
    """«servidor» (`ollama serve` / app), «runner» (el que carga el modelo y tiene la RAM) o None, por nombre o línea de órdenes."""
    base, n = _base(nombre, cmd), (nombre or "").lower()
    if base in NOMBRES_RUNNER or n in NOMBRES_RUNNER:
        return "runner"
    m = _MLX_RE.search(cmd or "")
    if m and (m.group(1).lower() != "mlx" or "server" in (cmd or "").lower() or "runner" in (cmd or "").lower()):
        return "runner"
    if base.startswith("ollama") or n.startswith("ollama"):
        return "runner" if " runner" in f" {cmd or ''}" else "servidor"
    return None


def nombre_inferencia(nombre: str, cmd: str) -> str:
    """Nombre corto para el informe («qué procesos se vieron»): llama-server, ollama, mlx_lm.server…"""
    m = _MLX_RE.search(cmd or "")
    if m and rol_inferencia(nombre, cmd) == "runner" and _base(nombre, cmd) not in NOMBRES_RUNNER and not _base(nombre, cmd).startswith("ollama"):
        return m.group(1)
    return _base(nombre, cmd) or (nombre or "?")


# ── sondas del sistema ─────────────────────────────────────────────────────────────────────────────────────────────────
def _psutil_auto():
    try:
        import psutil
        return psutil
    except Exception:                                 # noqa: BLE001
        return None


class Sondas:
    """Lecturas del sistema. Inyectables para las pruebas: `run(cmd, timeout) -> (rc, stdout)`, `psutil_mod`, `plataforma`."""

    def __init__(self, run: Callable | None = None, psutil_mod=_AUTO, plataforma: str | None = None, sys_root: str = "/sys",
                 proc_root: str = "/proc", which: Callable | None = None, euid: int | None = None, pid_propio: int | None = None):
        self.run = run or _run_real
        self.ps = _psutil_auto() if psutil_mod is _AUTO else psutil_mod
        self.plataforma = plataforma or platform.system()
        self.sys_root, self.proc_root = Path(sys_root), Path(proc_root)
        self.which = which or shutil.which
        self.euid = os.geteuid() if euid is None and hasattr(os, "geteuid") else euid
        self.pid = pid_propio or os.getpid()
        self.pids_extra: dict[int, str] = {}
        self._procs: dict = {}
        self._cpu_prev = None
        self.ncpu = os.cpu_count() or 1
        if self.ps is not None:
            try:
                self.ps.cpu_percent(None)
            except Exception:                         # noqa: BLE001
                pass

    @property
    def mac(self) -> bool:
        return self.plataforma == "Darwin"

    # batería / cargador
    def bateria(self) -> dict | None:
        if self.mac:
            rc, out = self.run(["ioreg", "-rn", "AppleSmartBattery"], 3.0)
            return parse_ioreg_bateria(out) if rc == 0 else None
        base = self.sys_root / "class" / "power_supply"
        try:
            bats = sorted(p for p in base.iterdir() if p.name.startswith("BAT"))
        except OSError:
            return None
        if not bats:
            return None
        b = bats[0]

        def leer(n):
            try:
                return (b / n).read_text().strip()
            except OSError:
                return None
        v, i, p = leer("voltage_now"), leer("current_now"), leer("power_now")
        st = (leer("status") or "").lower()
        ext = st in ("charging", "full", "not charging")
        out = {"voltaje_mv": int(v) / 1000 if v and v.lstrip("-").isdigit() else None,
               "amperaje_ma": (-abs(int(i)) / 1000 if st == "discharging" else int(i) / 1000) if i and i.lstrip("-").isdigit() else None,
               "externa": ext, "cargando": st == "charging", "carga_pct": float(leer("capacity")) if (leer("capacity") or "").isdigit() else None,
               "sistema_mw": None, "adaptador_w": None, "origen": "sysfs"}
        if p and p.isdigit() and not ext:
            out["potencia_linux_w"] = int(p) / 1e6
        return out

    def adaptador(self) -> dict:
        if not self.mac:
            return {"conectado": None, "vatios": None, "fuente": "no disponible (no es macOS)"}
        rc, out = self.run(["pmset", "-g", "ac"], 3.0)
        d = parse_pmset_ac(out if rc == 0 else "")
        d["fuente"] = "medido (pmset -g ac)" if rc == 0 else "no disponible (pmset falló)"
        return d

    def termico(self) -> dict:
        if not self.mac:
            out: dict = {}
            if self.ps is not None and hasattr(self.ps, "sensors_temperatures"):
                try:
                    temps = [t.current for v in (self.ps.sensors_temperatures() or {}).values() for t in v if t.current]
                    if temps:
                        out["temperatura_c_max"] = max(temps)
                except Exception:                     # noqa: BLE001
                    pass
            return out
        rc, out = self.run(["pmset", "-g", "therm"], 3.0)
        return parse_pmset_therm(out) if rc == 0 else {}

    def memoria(self) -> dict:
        out: dict = {}
        if self.ps is not None:
            try:
                vm = self.ps.virtual_memory()
                out.update(ram_total_mb=round(vm.total / 2**20), ram_usada_mb=round((vm.total - vm.available) / 2**20), ram_pct=vm.percent)
                sw = self.ps.swap_memory()
                out["swap_usada_mb"] = round(sw.used / 2**20, 1)
            except Exception:                         # noqa: BLE001
                pass
        if not out and not self.mac:
            try:
                kv = {ln.split(":")[0]: int(ln.split()[1]) for ln in (self.proc_root / "meminfo").read_text().splitlines() if len(ln.split()) >= 2}
                tot, disp = kv.get("MemTotal", 0), kv.get("MemAvailable", 0)
                out.update(ram_total_mb=round(tot / 1024), ram_usada_mb=round((tot - disp) / 1024), ram_pct=round(100 * (tot - disp) / tot, 1) if tot else None,
                           swap_usada_mb=round((kv.get("SwapTotal", 0) - kv.get("SwapFree", 0)) / 1024, 1))
            except (OSError, ValueError, IndexError):
                pass
        if self.mac:
            if "swap_usada_mb" not in out:
                rc, t = self.run(["sysctl", "vm.swapusage"], 3.0)
                out["swap_usada_mb"] = parse_vm_swap(t) if rc == 0 else None
            rc, t = self.run(["sysctl", "-n", "kern.memorystatus_vm_pressure_level"], 3.0)
            if rc == 0 and t.strip().isdigit():
                out["presion_memoria"] = {1: "normal", 2: "aviso", 4: "critica"}.get(int(t.strip()), t.strip())
        return out

    def cpu_total(self) -> float | None:
        if self.ps is not None:
            try:
                return float(self.ps.cpu_percent(None))
            except Exception:                         # noqa: BLE001
                return None
        if not self.mac:
            try:
                v = [int(x) for x in (self.proc_root / "stat").read_text().splitlines()[0].split()[1:]]
                idle, tot = v[3] + (v[4] if len(v) > 4 else 0), sum(v)
                prev, self._cpu_prev = self._cpu_prev, (idle, tot)
                if prev and tot > prev[1]:
                    return round(100 * (1 - (idle - prev[0]) / (tot - prev[1])), 1)
            except (OSError, ValueError, IndexError):
                pass
        return None

    def _grupo(self, pid: int, ppid: int, nombre: str, cmd: str, padres: dict, info: dict | None = None) -> tuple[str | None, str | None]:
        """(grupo, rol). Un proceso de inferencia (por nombre/cmdline) o un descendiente de ollama → («ollama», servidor|runner)."""
        rol = rol_inferencia(nombre, cmd)
        if rol:
            return "ollama", rol
        p, vistos = padres.get(pid), 0
        while p and vistos < 50 and info is not None:  # hijo de ollama con un nombre que aún no conocemos → es su runner
            if p in info and rol_inferencia(*info[p]):
                return "ollama", "runner"
            p, vistos = padres.get(p), vistos + 1
        if pid in self.pids_extra:
            return self.pids_extra[pid], None
        p, vistos = pid, 0
        while p and vistos < 50:                      # descendiente de este proceso (p. ej. el backend que lanza HAR-05)
            if p == self.pid:
                return "andromeda", None
            p, vistos = padres.get(p), vistos + 1
        if re.search(r"andromeda|uvicorn\s+main:app|andromeda_server", cmd or "", re.I):
            return "andromeda", None
        return None, None

    def procesos(self) -> dict:
        """{grupo: {cpu_pct (del equipo, 0-100), rss_mb, n, runner_rss_mb, runner_footprint_mb?, nombres}}. Fuente en «_fuente».
        `runner_footprint_mb` (macOS, si psutil lo da) incluye la memoria unificada que usa Metal y que el RSS no siempre refleja."""
        grupos: dict = {}

        def sumar(g, cpu, rss_mb, rol=None, nombre=None, foot_mb=None):
            d = grupos.setdefault(g, {"cpu_pct": 0.0, "rss_mb": 0.0, "n": 0, "runner_rss_mb": 0.0})
            d["cpu_pct"] += cpu or 0.0
            d["rss_mb"] += rss_mb or 0.0
            d["n"] += 1
            if rol == "runner":
                d["runner_rss_mb"] += rss_mb or 0.0
                if foot_mb is not None:
                    d["runner_footprint_mb"] = d.get("runner_footprint_mb", 0.0) + foot_mb
            if g == "ollama" and nombre:
                d.setdefault("nombres", set()).add(nombre)
        if self.ps is not None:
            try:
                filas, vivos = [], set()
                for p in self.ps.process_iter(["pid", "ppid", "name", "cmdline"]):
                    info = p.info
                    filas.append((p, info["pid"], info.get("ppid") or 0, info.get("name") or "", " ".join(info.get("cmdline") or [])))
                padres = {pid: ppid for _, pid, ppid, _, _ in filas}
                nombres = {pid: (nombre, cmd) for _, pid, _, nombre, cmd in filas}
                for p, pid, ppid, nombre, cmd in filas:
                    g, rol = self._grupo(pid, ppid, nombre, cmd, padres, nombres)
                    if not g:
                        continue
                    vivos.add(pid)
                    proc = self._procs.setdefault(pid, p)
                    try:
                        cpu = proc.cpu_percent(None) / self.ncpu
                        rss = proc.memory_info().rss / 2**20
                    except Exception:                 # noqa: BLE001
                        continue
                    foot = None
                    if rol == "runner" and hasattr(proc, "memory_full_info"):
                        try:
                            f = getattr(proc.memory_full_info(), "footprint", None)
                            foot = f / 2**20 if isinstance(f, (int, float)) else None
                        except Exception:             # noqa: BLE001 — sin permiso o psutil antiguo: solo RSS
                            foot = None
                    sumar(g, cpu, rss, rol, nombre_inferencia(nombre, cmd) if g == "ollama" else None, foot)
                for pid in list(self._procs):
                    if pid not in vivos:
                        self._procs.pop(pid, None)
                grupos["_fuente"] = "medido (psutil)"
                return self._redondear(grupos)
            except Exception:                         # noqa: BLE001
                grupos = {}
        rc, out = self.run(["ps", "-A", "-o", "pid=,ppid=,pcpu=,rss=,command="], 3.0)
        if rc != 0:
            return {"_fuente": "no disponible (ni psutil ni ps)"}
        filas = []
        for ln in out.splitlines():
            partes = ln.split(None, 4)
            if len(partes) < 5:
                continue
            try:
                filas.append((int(partes[0]), int(partes[1]), float(partes[2]), int(partes[3]), partes[4]))
            except ValueError:
                continue
        padres = {pid: ppid for pid, ppid, *_ in filas}
        nombres = {pid: ("", cmd) for pid, _, _, _, cmd in filas}
        for pid, ppid, pcpu, rss_kb, cmd in filas:
            g, rol = self._grupo(pid, ppid, "", cmd, padres, nombres)
            if g:
                sumar(g, pcpu / self.ncpu, rss_kb / 1024, rol, nombre_inferencia("", cmd) if g == "ollama" else None)
        grupos["_fuente"] = "medido (ps" + (": media móvil de macOS)" if self.mac else ")")
        return self._redondear(grupos)

    @staticmethod
    def _redondear(g: dict) -> dict:
        for k, v in g.items():
            if isinstance(v, dict):
                for kk in ("cpu_pct", "rss_mb", "runner_rss_mb", "runner_footprint_mb"):
                    if kk in v:
                        v[kk] = round(v[kk], 2)
                if isinstance(v.get("nombres"), set):
                    v["nombres"] = sorted(v["nombres"])
        return g

    def gpu_ioreg(self) -> dict | None:
        if not self.mac:
            return None
        rc, out = self.run(["ioreg", "-r", "-d", "1", "-c", "IOAccelerator"], 3.0)
        return parse_ioreg_gpu(out) if rc == 0 else None

    def carga(self) -> list | None:
        try:
            return [round(x, 2) for x in os.getloadavg()]
        except (OSError, AttributeError):
            return None

    def powermetrics_estado(self, modo: str = "auto") -> tuple[bool, str]:
        """¿Se puede lanzar powermetrics SIN pedir contraseña? Nunca pregunta: `sudo -n` falla al instante si la necesitaría."""
        if modo in ("no", "0", "off"):
            return False, "desactivado (--powermetrics no)"
        if not self.mac:
            return False, "no disponible (no es macOS)"
        if not self.which("powermetrics"):
            return False, "no disponible (no se encuentra powermetrics)"
        if self.euid == 0:
            return True, "medido (powermetrics como root)"
        rc, _ = self.run(["sudo", "-n", "true"], 3.0)
        if rc == 0:
            return True, "medido (sudo -n powermetrics)"
        return False, ("no disponible (powermetrics necesita sudo; el script de doble clic puede activarlo — "
                       "sin él no hay potencia de CPU/GPU/ANE)")

    def equipo(self) -> dict:
        """Foto del equipo (una vez). Sin nombres de usuario ni rutas."""
        info = {"so": platform.system(), "version_so": platform.release(), "arquitectura": platform.machine(), "python": platform.python_version(),
                "nucleos_logicos": self.ncpu}
        if self.mac:
            for k, cmd in (("version_so", ["sw_vers", "-productVersion"]), ("chip", ["sysctl", "-n", "machdep.cpu.brand_string"]),
                           ("nucleos_p", ["sysctl", "-n", "hw.perflevel0.physicalcpu"]), ("nucleos_e", ["sysctl", "-n", "hw.perflevel1.physicalcpu"]),
                           ("ram_bytes", ["sysctl", "-n", "hw.memsize"]), ("modelo", ["sysctl", "-n", "hw.model"])):
                rc, out = self.run(cmd, 3.0)
                if rc == 0 and out.strip():
                    info[k] = int(out.strip()) if out.strip().isdigit() else out.strip()
            rc, out = self.run(["system_profiler", "SPDisplaysDataType"], 15.0)
            m = re.search(r"Total Number of Cores:\s*(\d+)", out or "")
            if m:
                info["gpu_nucleos"] = int(m.group(1))
        if "ram_bytes" in info:
            info["ram_gb"] = round(info.pop("ram_bytes") / 2**30, 1)
        elif self.ps is not None:
            try:
                info["ram_gb"] = round(self.ps.virtual_memory().total / 2**30, 1)
            except Exception:                         # noqa: BLE001
                pass
        info["psutil"] = self.ps is not None
        return info


# ── powermetrics en segundo plano ──────────────────────────────────────────────────────────────────────────────────────
class Powermetrics:
    """Un único `sudo -n powermetrics -f plist` durante todo el banco; un hilo lee las muestras (separadas por NUL)."""

    def __init__(self, popen: Callable | None = None, intervalo_ms: int = 1000, samplers: str = PM_SAMPLERS, root: bool = False):
        self.popen = popen or subprocess.Popen
        cmd = ["powermetrics", "--samplers", samplers, "-i", str(int(intervalo_ms)), "-f", "plist"]
        self.cmd = cmd if root else ["sudo", "-n", *cmd]
        self.proc = None
        self.ultima: dict = {}
        self.muestras = 0
        self.error: str | None = None
        self._hilo = None

    def iniciar(self) -> bool:
        try:
            self.proc = self.popen(self.cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL)  # nosec B603
        except Exception as exc:                      # noqa: BLE001
            self.error = f"{type(exc).__name__}: {exc}"
            return False
        self._hilo = threading.Thread(target=self._leer, daemon=True, name="powermetrics")
        self._hilo.start()
        return True

    def _leer(self) -> None:
        buf = b""
        out = self.proc.stdout
        while True:
            try:
                trozo = out.read1(65536) if hasattr(out, "read1") else out.read(65536)
            except Exception:                         # noqa: BLE001
                break
            if not trozo:
                break
            buf += trozo
            muestras, buf = trocear_plists(buf)
            for d in muestras:
                v = parse_powermetrics(d)
                if v:
                    self.ultima = {**v, "t": time.monotonic()}
                    self.muestras += 1
        if self.muestras == 0 and self.error is None:
            try:
                err = (self.proc.stderr.read() or b"").decode(errors="replace").strip()
            except Exception:                         # noqa: BLE001
                err = ""
            self.error = err[:200] or "powermetrics terminó sin dar muestras"

    def parar(self) -> None:
        if self.proc is not None:
            try:
                self.proc.terminate()
                self.proc.wait(3)
            except Exception:                         # noqa: BLE001
                try:
                    self.proc.kill()
                except Exception:                     # noqa: BLE001
                    pass


# ── monitor ────────────────────────────────────────────────────────────────────────────────────────────────────────────
class Monitor:
    """Muestrea en un hilo y resume ventanas [t0, t1] (reloj monótono). `tramo(nombre)` marca un tramo con nombre."""

    def __init__(self, intervalo: float = 1.0, sondas: Sondas | None = None, powermetrics: str = "auto", popen: Callable | None = None,
                 reloj: Callable[[], float] = time.monotonic, cada_termico: int = 5):
        self.intervalo = min(max(float(intervalo), 0.2), 5.0)
        self.s = sondas or Sondas()
        self.reloj = reloj
        self.muestras: list[dict] = []
        self.tramos: list[dict] = []
        self._parar = threading.Event()
        self._hilo = None
        self._n = 0
        self._ultimo_termico: dict = {}
        self.cada_termico = max(1, cada_termico)
        ok, motivo = self.s.powermetrics_estado(powermetrics)
        self.pm_motivo = motivo
        self.pm: Powermetrics | None = Powermetrics(popen=popen, intervalo_ms=int(self.intervalo * 1000), root=self.s.euid == 0) if ok else None
        self.adaptador = self.s.adaptador()
        self.t_inicio = None

    def ahora(self) -> float:
        return self.reloj()

    def seguir_pid(self, pid: int, grupo: str = "andromeda") -> None:
        self.s.pids_extra[int(pid)] = grupo

    def iniciar(self) -> "Monitor":
        if self.pm is not None and not self.pm.iniciar():
            self.pm_motivo = f"no disponible (powermetrics no arrancó: {self.pm.error})"
            self.pm = None
        self.t_inicio = self.ahora()
        self.muestrear()
        self._hilo = threading.Thread(target=self._bucle, daemon=True, name="monitor")
        self._hilo.start()
        return self

    def parar(self) -> None:
        self._parar.set()
        if self._hilo is not None:
            self._hilo.join(self.intervalo * 3 + 5)
        if self.pm is not None:
            self.pm.parar()
            if self.pm.muestras == 0:
                self.pm_motivo = f"no disponible (powermetrics: {self.pm.error or 'sin muestras'})"

    def __enter__(self):
        return self.iniciar()

    def __exit__(self, *exc):
        self.parar()

    def _bucle(self) -> None:
        while not self._parar.wait(self.intervalo):
            try:
                self.muestrear()
            except Exception:                         # noqa: BLE001 — el monitor nunca tumba el banco
                pass

    def muestrear(self) -> dict:
        s: dict = {"t": self.ahora(), "cpu_total_pct": self.s.cpu_total(), "carga": self.s.carga()}
        s.update(self.s.memoria())
        pr = self.s.procesos()
        s["procesos_fuente"] = pr.pop("_fuente", None)
        s["procesos"] = pr
        b = self.s.bateria()
        if b:
            s["bateria"] = {k: b.get(k) for k in ("voltaje_mv", "amperaje_ma", "externa", "carga_pct")}
        w, fuente = potencia_bateria(b)
        if w is None and b and b.get("potencia_linux_w"):
            w, fuente = round(b["potencia_linux_w"], 3), "medido (sysfs power_now)"
        s["sistema_w"], s["sistema_fuente"] = w, fuente
        if self._n % self.cada_termico == 0:
            self._ultimo_termico = self.s.termico()
        s["termico"] = dict(self._ultimo_termico)
        pm = self.pm.ultima if self.pm is not None else {}
        if pm and s["t"] - pm.get("t", -1e9) <= self.intervalo * 3:
            for k in ("cpu_mw", "gpu_mw", "ane_mw", "combinado_mw"):
                if k in pm:
                    s[k.replace("_mw", "_w")] = round(pm[k] / 1000, 3)
            if "gpu_uso_pct" in pm:
                s["gpu_uso_pct"], s["gpu_fuente"] = pm["gpu_uso_pct"], "medido (powermetrics)"
            if "termico" in pm:
                s["termico"]["presion"] = pm["termico"]
        if "gpu_uso_pct" not in s:
            g = self.s.gpu_ioreg()
            if g:
                s["gpu_uso_pct"], s["gpu_fuente"] = g["gpu_uso_pct"], "medido (ioreg IOAccelerator)"
                if g.get("gpu_mem_mb") is not None:
                    s["gpu_mem_mb"] = g["gpu_mem_mb"]
        self._n += 1
        self.muestras.append(s)
        if len(self.muestras) > 200_000:              # ~55 h a 1 s: se descartan las más antiguas
            del self.muestras[:50_000]
        return s

    @contextmanager
    def tramo(self, nombre: str):
        t0 = self.ahora()
        d = {"nombre": nombre, "t0": t0}
        try:
            yield d
        finally:
            d["t1"] = self.ahora()
            d["recursos"] = self.resumen(t0, d["t1"])
            self.tramos.append(d)

    def resumen(self, t0: float, t1: float) -> dict:
        """Resumen de las muestras dentro de [t0, t1]. Si no hay ninguna, se usa la más cercana y se marca `extrapolado`."""
        dur = max(0.0, t1 - t0)
        ss = [s for s in self.muestras if t0 <= s["t"] <= t1]
        extrapolado = False
        if not ss:
            prev = [s for s in self.muestras if s["t"] <= t1] or self.muestras[:1]
            ss = prev[-1:]
            extrapolado = True
        out: dict = {"segundos": round(dur, 3), "n_muestras": 0 if extrapolado else len(ss), "intervalo_s": self.intervalo}
        if not ss:
            out["fuente"] = "no disponible (sin muestras)"
            return out

        def serie(f):
            return [f(s) for s in ss]
        out["cpu_total_media_pct"] = _media(serie(lambda s: s.get("cpu_total_pct")))
        out["cpu_total_pico_pct"] = _max(serie(lambda s: s.get("cpu_total_pct")))
        for g in ("andromeda", "ollama"):
            out[f"cpu_{g}_media_pct"] = _media(serie(lambda s, g=g: (s.get("procesos") or {}).get(g, {}).get("cpu_pct")))
            out[f"cpu_{g}_pico_pct"] = _max(serie(lambda s, g=g: (s.get("procesos") or {}).get(g, {}).get("cpu_pct")))
            out[f"rss_{g}_pico_mb"] = _max(serie(lambda s, g=g: (s.get("procesos") or {}).get(g, {}).get("rss_mb")))
        out["rss_ollama_runner_pico_mb"] = _max(serie(lambda s: (s.get("procesos") or {}).get("ollama", {}).get("runner_rss_mb")))
        out["footprint_ollama_runner_pico_mb"] = _max(serie(lambda s: (s.get("procesos") or {}).get("ollama", {}).get("runner_footprint_mb")))
        vistos = sorted({n for s in ss for n in ((s.get("procesos") or {}).get("ollama", {}).get("nombres") or [])})
        out["procesos_inferencia_vistos"] = vistos or None
        out["procesos_fuente"] = ss[-1].get("procesos_fuente")
        out["ram_pico_mb"] = _max(serie(lambda s: s.get("ram_usada_mb")))
        out["ram_total_mb"] = ss[-1].get("ram_total_mb")
        sw = [s.get("swap_usada_mb") for s in ss if s.get("swap_usada_mb") is not None]
        out["swap_pico_mb"] = _max(sw)
        out["swap_crecio_mb"] = round(sw[-1] - sw[0], 1) if len(sw) >= 2 else 0.0 if sw else None
        presiones = [s.get("presion_memoria") for s in ss if s.get("presion_memoria")]
        out["presion_memoria_peor"] = max(presiones, key=lambda p: {"normal": 0, "aviso": 1, "critica": 2}.get(p, 0)) if presiones else None
        out["carga1_pico"] = _max([(s.get("carga") or [None])[0] for s in ss])
        gu = serie(lambda s: s.get("gpu_uso_pct"))
        out["gpu_uso_media_pct"], out["gpu_uso_pico_pct"] = _media(gu), _max(gu)
        out["gpu_fuente"] = next((s["gpu_fuente"] for s in reversed(ss) if s.get("gpu_fuente")),
                                 "no disponible (sin powermetrics ni IOAccelerator)")
        out["gpu_mem_pico_mb"] = _max(serie(lambda s: s.get("gpu_mem_mb")))
        # térmico
        lim = [s["termico"].get("limite_velocidad_pct") for s in ss if (s.get("termico") or {}).get("limite_velocidad_pct") is not None]
        out["cpu_limite_velocidad_min_pct"] = min(lim) if lim else None
        pres = [s["termico"]["presion"] for s in ss if (s.get("termico") or {}).get("presion")]
        out["termico_peor"] = max(pres, key=lambda p: TERMICO_ORDEN.get(p.lower(), 0)) if pres else (
            "limitado" if lim and min(lim) < 100 else ("nominal (pmset)" if lim else None))
        temps = [s["termico"].get("temperatura_c_max") for s in ss if (s.get("termico") or {}).get("temperatura_c_max")]
        out["temperatura_c_pico"] = _max(temps)
        # potencia y energía
        soc = [s.get("combinado_w") for s in ss if s.get("combinado_w") is not None]
        sis = [s.get("sistema_w") for s in ss if s.get("sistema_w") is not None]
        for k in ("cpu_w", "gpu_w", "ane_w"):
            v = [s.get(k) for s in ss if s.get(k) is not None]
            if v:
                out[f"{k[:-2]}_potencia_media_w"] = _media(v)
        cual = "estimado (1 muestra extrapolada a todo el tramo)" if (extrapolado or len(ss) < 2) else None

        def energia(serie_w, fuente):
            media = sum(serie_w) / len(serie_w)
            j = media * dur
            return {"potencia_media_w": round(media, 3), "potencia_pico_w": round(max(serie_w), 3), "energia_j": round(j, 3),
                    "energia_wh": round(j / 3600, 6), "fuente": (f"{cual}; base: {fuente}" if cual else fuente)}
        if soc:
            out["soc"] = energia(soc, "medido (powermetrics CPU+GPU+ANE)")
        if sis:
            out["sistema"] = energia(sis, next(s["sistema_fuente"] for s in ss if s.get("sistema_w") is not None))
        mejor = out.get("sistema") or out.get("soc")
        if mejor:
            out.update(potencia_media_w=mejor["potencia_media_w"], potencia_pico_w=mejor["potencia_pico_w"], energia_j=mejor["energia_j"],
                       energia_wh=mejor["energia_wh"], energia_fuente=mejor["fuente"] + (" [sistema completo]" if "sistema" in out else " [solo SoC]"))
        else:
            motivo = next((s.get("sistema_fuente") for s in ss if s.get("sistema_fuente")), "no disponible")
            out.update(potencia_media_w=None, potencia_pico_w=None, energia_j=None, energia_wh=None,
                       energia_fuente=f"{motivo}; powermetrics: {self.pm_motivo}")
        out["extrapolado"] = extrapolado
        return out

    def info(self) -> dict:
        """Qué fuentes hay en ESTE equipo (para la tabla «de dónde sale cada cifra» del informe)."""
        ult = self.muestras[-1] if self.muestras else {}
        return {"intervalo_s": self.intervalo, "muestras": len(self.muestras), "powermetrics": self.pm_motivo,
                "powermetrics_muestras": self.pm.muestras if self.pm else 0, "procesos": ult.get("procesos_fuente"),
                "procesos_inferencia_vistos": sorted({n for m in self.muestras for n in ((m.get("procesos") or {}).get("ollama", {}).get("nombres") or [])}) or None,
                "potencia_sistema": ult.get("sistema_fuente"), "gpu": ult.get("gpu_fuente") or "no disponible (sin powermetrics ni IOAccelerator)",
                "adaptador": self.adaptador, "psutil": self.s.ps is not None, "plataforma": self.s.plataforma}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Muestra recursos y energía durante unos segundos (comprobación de fuentes)")
    ap.add_argument("--segundos", type=float, default=5.0)
    ap.add_argument("--intervalo", type=float, default=1.0)
    ap.add_argument("--powermetrics", default="auto", choices=("auto", "no"))
    a = ap.parse_args(argv)
    m = Monitor(a.intervalo, powermetrics=a.powermetrics).iniciar()
    t0 = m.ahora()
    time.sleep(max(0.5, a.segundos))
    t1 = m.ahora()
    m.parar()
    print(json.dumps({"equipo": m.s.equipo(), "fuentes": m.info(), "resumen": m.resumen(t0, t1)}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
