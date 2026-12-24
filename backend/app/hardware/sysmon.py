"""sysmon.py — monitor del equipo para el panel «Sistema» (1.4): tipo de equipo, muestras en vivo y avisos.

Reglas de diseño:
  · Coste cero con el panel cerrado: aquí NO hay hilos ni temporizadores. Solo se mide cuando alguien pide una muestra (el panel abierto
    por SSE, o el popover). `Sampler.count` cuenta las mediciones, para poder probarlo.
  · Sin privilegios: nunca se pide root/administrador. Lo que lo exige se devuelve como «no disponible» con el motivo, nunca como 0.
  · Cero drivers: no se carga ningún controlador de kernel. La GPU NVIDIA se lee con `nvidia-smi` (ya lo usa el resto de la app); las
    temperaturas de CPU salen de psutil solo donde el sistema las expone (Linux) o de un monitor externo que el usuario ya tenga.
  · Privacidad: el nombre del equipo, el usuario, los números de serie y las rutas NO salen de aquí.
"""
from __future__ import annotations

import json
import os
import platform
import re
import sys
import threading
import time
from collections import deque

_PS = None  # psutil, carga perezosa


def _psutil():
    global _PS
    if _PS is None:
        import psutil
        _PS = psutil
    return _PS


# ── Tipo de equipo ──────────────────────────────────────────────────────────
# Códigos SMBIOS de «chassis type» (Windows: Win32_SystemEnclosure.ChassisTypes; Linux: /sys/class/dmi/id/chassis_type).
_LAPTOP = {8, 9, 10, 14, 11, 30, 31, 32}          # portátil, notebook, ultraportátil, sub-notebook; 11/30-32: de mano/tableta/convertible
_TOWER = {3, 4, 5, 6, 7, 15, 16}                   # sobremesa, torre, mini-torre, torre de sobremesa, factor pequeño
_AIO = {13}
_MINI = {35, 36}
_SERVER = {17, 23, 25, 28, 29}


def classify_chassis(codes) -> str:
    """Lista de códigos de chasis → 'laptop' | 'tower' | 'aio' | 'minipc' | 'server' | 'generic'. Vacío o desconocido → 'generic'."""
    codes = {int(c) for c in (codes or []) if str(c).lstrip("-").isdigit()}
    for name, grupo in (("laptop", _LAPTOP), ("aio", _AIO), ("minipc", _MINI), ("server", _SERVER), ("tower", _TOWER)):
        if codes & grupo:
            return name
    return "generic"


def classify_mac(machine_name: str | None, model_id: str | None = None) -> str:
    """macOS: `machine_name` de system_profiler («MacBook Pro», «Mac mini»…) o, si falta, el identificador de hw.model."""
    s = f"{machine_name or ''} {model_id or ''}".lower()
    if "macbook" in s:
        return "laptop"
    if "imac" in s:
        return "aio"
    if "mac mini" in s or "macmini" in s or "mac studio" in s or "macstudio" in s:
        return "minipc"
    if "mac pro" in s or "macpro" in s:
        return "tower"
    return "generic"


_VM = re.compile(r"virtualbox|vmware|kvm|qemu|virtual machine|hyper-v|xen|parallels|bochs|bhyve", re.I)


def _run(argv, timeout=6):
    from app.platform_support.subprocess import silent_run
    try:
        r = silent_run(argv, capture_output=True, text=True, timeout=timeout)
        return (r.stdout or "").strip() if r.returncode == 0 else ""
    except Exception:                                   # noqa: BLE001
        return ""


def _has_battery() -> bool:
    try:
        return _psutil().sensors_battery() is not None
    except Exception:                                   # noqa: BLE001
        return False


_machine_cache: dict | None = None


def detect_machine(*, force: bool = False) -> dict:
    """{kind, source, vm}. Se calcula una vez y se guarda (el tipo de equipo no cambia con la sesión). La BIOS puede dar datos
    genéricos o erróneos: por eso la interfaz deja corregirlo a mano."""
    global _machine_cache
    if _machine_cache is not None and not force:
        return dict(_machine_cache)
    kind, source, vm = "generic", "none", False
    try:
        if sys.platform.startswith("win"):
            script = ("$e=(Get-CimInstance Win32_SystemEnclosure).ChassisTypes; $c=Get-CimInstance Win32_ComputerSystem; "
                      "@{chassis=@($e);hv=[bool]$c.HypervisorPresent;model=[string]$c.Model} | ConvertTo-Json -Compress")
            raw = _run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], timeout=10)
            d = json.loads(raw) if raw else {}
            codes = d.get("chassis") or []
            kind = classify_chassis(codes)
            source = "chassis" if kind != "generic" else "none"
            vm = bool(d.get("hv")) and bool(_VM.search(str(d.get("model") or "")))
        elif sys.platform == "darwin":
            raw = _run(["system_profiler", "-json", "SPHardwareDataType"], timeout=12)
            name = None
            try:
                name = json.loads(raw)["SPHardwareDataType"][0].get("machine_name")
            except (ValueError, KeyError, IndexError, TypeError):
                pass
            kind = classify_mac(name, _run(["sysctl", "-n", "hw.model"]))
            source = "model" if kind != "generic" else "none"
        else:
            try:
                kind = classify_chassis([open("/sys/class/dmi/id/chassis_type", encoding="utf-8").read().strip()])
                source = "chassis" if kind != "generic" else "none"
            except OSError:
                pass
            try:
                vm = bool(_VM.search(open("/sys/class/dmi/id/product_name", encoding="utf-8").read()))
            except OSError:
                pass
    except Exception:                                   # noqa: BLE001
        kind, source = "generic", "none"
    if kind == "generic" and _has_battery():             # la batería solo CONFIRMA (un SAI o una batería muerta engañan): último recurso
        kind, source = "laptop", "battery"
    _machine_cache = {"kind": kind, "source": source, "vm": vm}
    return dict(_machine_cache)


# ── Información estática ─────────────────────────────────────────────────────
def _cpu_model() -> str:
    try:
        from app.hardware.detector import _read_cpu_model
        return _read_cpu_model()
    except Exception:                                   # noqa: BLE001
        return platform.processor() or "—"


def static_info(hardware=None, ollama_version: str | None = None) -> dict:
    """Datos que no cambian durante la sesión. Sin nombre de equipo, usuario, serie ni rutas."""
    ps = _psutil()
    vm = ps.virtual_memory()
    du = None
    try:
        du = ps.disk_usage(os.path.expanduser("~"))
    except Exception:                                   # noqa: BLE001
        pass
    gpus = [{"name": g.get("name"), "vram_gb": g.get("vram_total_gb")} for g in (getattr(hardware, "gpus", None) or [])]
    return {
        "machine": detect_machine(),
        "os": f"{platform.system()} {platform.release()}",
        "arch": platform.machine(),
        "cpu": {"model": _cpu_model(), "cores": ps.cpu_count(logical=False), "threads": ps.cpu_count(logical=True)},
        "ram_total_gb": round(vm.total / 1024 ** 3, 1),
        "gpus": gpus,
        "acceleration": getattr(hardware, "acceleration", None),
        "disk": {"free_gb": round(du.free / 1024 ** 3, 1), "total_gb": round(du.total / 1024 ** 3, 1)} if du else None,
        "python": platform.python_version(),
        "ollama": ollama_version,
        "battery": _has_battery(),
    }


def support_text(info: dict) -> str:
    """Texto listo para pegar en una petición de ayuda: lo mismo que se ve en pantalla, sin nombre de equipo, usuario, serie ni rutas."""
    g = ", ".join(f"{x['name']} ({x['vram_gb']} GB)" for x in info.get("gpus") or []) or "—"
    d = info.get("disk") or {}
    lines = [
        f"Andromeda · {info.get('app_version', '?')}",
        f"Tipo de equipo: {info['machine']['kind']}{' (máquina virtual)' if info['machine'].get('vm') else ''}",
        f"SO: {info['os']} ({info['arch']})",
        f"CPU: {info['cpu']['model']} · {info['cpu']['cores']} núcleos / {info['cpu']['threads']} hilos",
        f"RAM: {info['ram_total_gb']} GB",
        f"GPU: {g}",
        f"Aceleración: {info.get('acceleration') or '—'}",
        f"Disco libre: {d.get('free_gb', '—')} GB de {d.get('total_gb', '—')} GB",
        f"Python: {info['python']} · Ollama: {info.get('ollama') or 'no detectado'}",
        f"Batería: {'sí' if info.get('battery') else 'no'}",
    ]
    return "\n".join(lines)


# ── Muestreo en vivo ─────────────────────────────────────────────────────────
class Sampler:
    """Una muestra por llamada; guarda los contadores anteriores para convertirlos en tasas. Sin hilos propios."""

    def __init__(self, *, gpu_sampler=None, clock=time.monotonic):
        self._lock = threading.Lock()
        self._prev: dict | None = None
        self._clock = clock
        self.count = 0
        self._gpu = gpu_sampler
        self._gpu_retry_at = 0.0
        self.ring: deque = deque(maxlen=300)

    def _gpu_sample(self) -> list[dict]:
        now = self._clock()
        if now < self._gpu_retry_at:
            return []
        try:
            if self._gpu is None:
                from app.metrics import gpu
                s = gpu.sample()
            else:
                s = self._gpu()
        except Exception:                               # noqa: BLE001
            s = None
        if not s or not s.get("gpus"):
            self._gpu_retry_at = now + 30.0              # sin GPU NVIDIA: no se vuelve a probar en 30 s
            return []
        out = []
        for g in s["gpus"]:
            used, total = g.get("mem_used_mb"), g.get("mem_total_mb")
            out.append({"name": g.get("name"), "util_pct": g.get("util_pct"), "vram_used_gb": round(used / 1024, 2) if used is not None else None,
                        "vram_total_gb": round(total / 1024, 2) if total else None,
                        "vram_pct": round(used / total * 100, 1) if used is not None and total else None,
                        "temp_c": g.get("temp_c"), "power_w": g.get("power_w")})
        return out

    def sample(self, *, extra_temps: list | None = None) -> dict:
        ps = _psutil()
        with self._lock:
            self.count += 1
            now = self._clock()
            per = ps.cpu_percent(interval=None, percpu=True)
            total = round(sum(per) / len(per), 1) if per else None
            vm, sw = ps.virtual_memory(), ps.swap_memory()
            try:
                freq = ps.cpu_freq()
                freq_mhz = round(freq.current) if freq and freq.current else None
            except Exception:                           # noqa: BLE001
                freq_mhz = None
            try:
                dio, nio = ps.disk_io_counters(), ps.net_io_counters()
            except Exception:                           # noqa: BLE001
                dio = nio = None
            cur = {"t": now, "r": getattr(dio, "read_bytes", None), "w": getattr(dio, "write_bytes", None),
                   "rx": getattr(nio, "bytes_recv", None), "tx": getattr(nio, "bytes_sent", None)}
            rates = {"disk_read_bps": None, "disk_write_bps": None, "net_rx_bps": None, "net_tx_bps": None}
            p = self._prev
            if p and cur["t"] > p["t"]:
                dt = cur["t"] - p["t"]
                for k, a, b in (("disk_read_bps", "r", "r"), ("disk_write_bps", "w", "w"), ("net_rx_bps", "rx", "rx"), ("net_tx_bps", "tx", "tx")):
                    if cur[a] is not None and p[b] is not None:
                        rates[k] = max(0.0, (cur[a] - p[b]) / dt)
            self._prev = cur
            temps = []
            try:
                for name, entries in (ps.sensors_temperatures() or {}).items():      # solo Linux/FreeBSD; en Windows y macOS no existe
                    for e in entries[:4]:
                        if e.current is not None:
                            temps.append({"name": f"{name} {e.label}".strip(), "c": round(e.current, 1), "source": "psutil"})
            except Exception:                           # noqa: BLE001
                pass
            temps += list(extra_temps or [])
            bat = None
            try:
                b = ps.sensors_battery()
                if b is not None:
                    bat = {"pct": round(b.percent), "plugged": bool(b.power_plugged),
                           "secs_left": b.secsleft if isinstance(b.secsleft, int) and b.secsleft >= 0 else None}
            except Exception:                           # noqa: BLE001
                pass
            s = {"ts": time.time(),
                 "cpu": {"total_pct": total, "per_core": [round(x, 1) for x in per], "freq_mhz": freq_mhz},
                 "mem": {"used_pct": round(vm.percent, 1), "used_gb": round((vm.total - vm.available) / 1024 ** 3, 2), "total_gb": round(vm.total / 1024 ** 3, 1)},
                 "swap": {"used_pct": round(sw.percent, 1), "used_gb": round(sw.used / 1024 ** 3, 2), "total_gb": round(sw.total / 1024 ** 3, 1)},
                 "io": {k: (round(v) if v is not None else None) for k, v in rates.items()},
                 "temps": temps, "battery": bat, "gpus": self._gpu_sample()}
            s["unified_memory"] = platform.system() == "Darwin" and platform.machine() == "arm64"
            s["memory_pressure"] = None
            if s["unified_memory"]:
                try:
                    from app.providers import unified_memory as _um
                    _um.PAGEOUTS.feed(int(sw.sout))
                    s["memory_pressure"] = _um.pressure_level()
                except Exception:                           # noqa: BLE001 — sin el dato no se avisa
                    pass
            self.ring.append(s)
            return s


SAMPLER = Sampler()


# ── Avisos ───────────────────────────────────────────────────────────────────
def alerts(s: dict) -> list[dict]:
    """Avisos con consejo; `code` lo traduce la interfaz. Solo con datos reales (un None no avisa)."""
    out: list[dict] = []
    if s.get("unified_memory"):
        # Apple Silicon: el porcentaje de swap no mide nada (fichero dinámico); manda la presión del sistema.
        if s.get("memory_pressure") == "aviso":
            out.append({"code": "memory_pressure_warn", "severity": "warn", "value": 0})
        elif s.get("memory_pressure") == "critica":
            out.append({"code": "memory_pressure_critical", "severity": "warn", "value": 0})
    elif (s["swap"].get("total_gb") or 0) > 0 and s["swap"]["used_pct"] >= 50:
        out.append({"code": "swap_high", "severity": "warn", "value": s["swap"]["used_pct"]})
    if s["mem"]["used_pct"] >= 92:
        out.append({"code": "ram_high", "severity": "warn", "value": s["mem"]["used_pct"]})
    for g in s.get("gpus") or []:
        if g.get("vram_pct") is not None and g["vram_pct"] >= 92:
            out.append({"code": "vram_high", "severity": "warn", "value": g["vram_pct"]})
        if g.get("temp_c") is not None and g["temp_c"] >= 88:
            out.append({"code": "gpu_hot", "severity": "warn", "value": g["temp_c"]})
    hot = [t for t in s.get("temps") or [] if t.get("c") is not None and t["c"] >= 95]
    if hot:
        out.append({"code": "cpu_hot", "severity": "warn", "value": max(t["c"] for t in hot)})
    b = s.get("battery")
    if b and not b["plugged"] and b["pct"] <= 15:
        out.append({"code": "battery_low", "severity": "info", "value": b["pct"]})
    return out


# ── Monitor externo (LibreHardwareMonitor) ───────────────────────────────────
def parse_lhm(tree) -> list[dict]:
    """Árbol `data.json` del servidor web de LibreHardwareMonitor → temperaturas {name, c, source}. Tolera cualquier forma inesperada."""
    out: list[dict] = []

    def walk(node, path):
        if not isinstance(node, dict):
            return
        text = str(node.get("Text") or "")
        val = str(node.get("Value") or "")
        m = re.match(r"^\s*(-?\d+(?:[.,]\d+)?)\s*°\s*C\s*$", val)
        if m and not node.get("Children"):
            out.append({"name": " ".join(x for x in (path[-2:] + [text]) if x)[:80], "c": float(m.group(1).replace(",", ".")), "source": "librehardwaremonitor"})
        for ch in node.get("Children") or []:
            walk(ch, path + ([text] if text else []))

    walk(tree, [])
    return out[:24]


def read_external(port: int, *, fetch=None) -> tuple[list[dict], str | None]:
    """(temperaturas, error). SOLO 127.0.0.1 y un puerto sin privilegios; el usuario ya tiene el monitor funcionando, aquí solo se lee."""
    if not isinstance(port, int) or not 1024 <= port <= 65535:
        return [], "port"
    try:
        if fetch is None:
            import httpx
            r = httpx.get(f"http://127.0.0.1:{port}/data.json", timeout=1.5, trust_env=False)
            r.raise_for_status()
            data = r.json()
        else:
            data = fetch(port)
        temps = parse_lhm(data)
        return temps, None if temps else "no_temps"
    except Exception:                                   # noqa: BLE001
        return [], "unreachable"
