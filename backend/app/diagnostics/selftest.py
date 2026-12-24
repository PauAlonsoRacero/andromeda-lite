"""selftest.py — «Prueba»: recorre la aplicación entera de forma automática y guarda TODO lo medible.

Qué hace
  · Barrido de todas las rutas GET sin parámetros (estado, latencia, tamaño).
  · Escenarios funcionales de extremo a extremo (modelos, embeddings, memoria, RAG, archivos, código, búsqueda, chat, agente).
  · Mide latencia, tokens, tok/s, carga de modelo, CPU/RAM/VRAM/GPU/batería por paso (muestreo cada ~1 s).
  · 1 o 2 pasadas (la segunda muestra el comportamiento «en caliente» frente a la primera «en frío»).
  · Al terminar genera un informe (Markdown + JSON) pensado para enviárselo a Claude y mejorar la app.

Seguridad: todo lo que escribe lleva la marca «__selftest__» y se borra al terminar; la memoria real solo se toca con un dato
etiquetado que se elimina, y las pruebas de contradicciones usan un almacén TEMPORAL. NO prueba nada destructivo.
Estado: probado con un servidor de Ollama simulado; NO verificado con Ollama real ni en macOS/Windows."""
from __future__ import annotations

from app.platform_support import paths as _paths
import asyncio
import json
import logging
import os
import platform
import shutil
import subprocess
import time
from pathlib import Path

logger = logging.getLogger("andromeda.selftest")

TAG = "__selftest__"
OK, WARN, FAIL, SKIP = "ok", "warn", "fail", "skip"


class Skip(Exception):
    """El paso no se puede probar aquí (falta un modelo, la red está apagada…): no es un fallo."""


class Cancelled(Exception):
    pass


def data_dir() -> Path:
    return _paths.data_dir() / "selftests"


class Sampler:
    """Toma muestras de recursos cada `period` s mientras dura la prueba."""

    def __init__(self, ollama_base: str, period: float = 1.0):
        self.base, self.period = ollama_base.rstrip("/"), period
        self.samples: list[dict] = []
        self._task: asyncio.Task | None = None
        self._smi = shutil.which("nvidia-smi")

    def start(self) -> None:
        self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):      # noqa: BLE001
                pass

    async def _loop(self) -> None:
        import psutil
        proc = psutil.Process()
        psutil.cpu_percent(None)
        n = 0
        while True:
            s: dict = {"t": time.time()}
            try:
                s["cpu"] = psutil.cpu_percent(None)
                vm = psutil.virtual_memory()
                s["ram_used_gb"], s["ram_pct"] = round(vm.used / 1e9, 2), vm.percent
                kids = proc.children(recursive=True)
                s["app_rss_gb"] = round((proc.memory_info().rss + sum(k.memory_info().rss for k in kids if k.is_running())) / 1e9, 3)
                bat = psutil.sensors_battery()
                if bat:
                    s["battery_pct"], s["plugged"] = bat.percent, bat.power_plugged
            except Exception:                                  # noqa: BLE001
                pass
            if n % 2 == 0:
                s.update(await self._ollama_ps())
                if self._smi:
                    s.update(await asyncio.to_thread(self._nvidia))
            self.samples.append(s)
            n += 1
            await asyncio.sleep(self.period)

    async def _ollama_ps(self) -> dict:
        try:
            from app.providers import ollama_http
            async with ollama_http.session() as c:
                r = await c.get(f"{self.base}/api/ps", timeout=ollama_http.timeouts(3.0))
            ms = (r.json().get("models") or []) if r.status_code == 200 else []
            return {"ollama_models": [m.get("name") for m in ms],
                    "ollama_size_gb": round(sum(m.get("size", 0) for m in ms) / 1e9, 2),
                    "ollama_vram_gb": round(sum(m.get("size_vram", 0) for m in ms) / 1e9, 2)}
        except Exception:                                      # noqa: BLE001
            return {}

    def _nvidia(self) -> dict:
        try:
            out = subprocess.run([self._smi, "--query-gpu=utilization.gpu,memory.used,memory.total,power.draw,temperature.gpu",
                                  "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=3).stdout.strip().splitlines()[0]
            u, mu, mt, p, tmp = [x.strip() for x in out.split(",")]
            f = lambda v: float(v) if v.replace(".", "", 1).isdigit() else None      # noqa: E731
            return {"gpu_util": f(u), "gpu_mem_used_gb": round(float(mu) / 1024, 2), "gpu_mem_total_gb": round(float(mt) / 1024, 2),
                    "gpu_power_w": f(p), "gpu_temp_c": f(tmp)}
        except Exception:                                      # noqa: BLE001
            return {}

    def window(self, t0: float, t1: float) -> dict:
        """Resumen (media y pico) de las muestras entre t0 y t1."""
        ss = [s for s in self.samples if t0 - 0.5 <= s["t"] <= t1 + 0.5]
        out: dict = {}
        for k in ("cpu", "ram_used_gb", "app_rss_gb", "ollama_vram_gb", "ollama_size_gb", "gpu_util", "gpu_mem_used_gb", "gpu_power_w", "gpu_temp_c"):
            v = [s[k] for s in ss if s.get(k) is not None]
            if v:
                out[k] = {"avg": round(sum(v) / len(v), 2), "max": round(max(v), 2)}
        loaded = sorted({m for s in ss for m in (s.get("ollama_models") or [])})
        if loaded:
            out["modelos_cargados"] = loaded
        return out


def environment(app) -> dict:
    """Foto del equipo y de la configuración (para interpretar los números del informe)."""
    import psutil
    vm = psutil.virtual_memory()
    env = {"sistema": f"{platform.system()} {platform.release()} ({platform.machine()})", "python": platform.python_version(),
           "cpu": platform.processor() or platform.machine(), "nucleos": psutil.cpu_count(logical=False), "hilos": psutil.cpu_count(),
           "ram_total_gb": round(vm.total / 1e9, 1), "ram_libre_gb": round(vm.available / 1e9, 1),
           "version_app": getattr(getattr(app.state, "settings", None), "app_version", "?")}
    smi = shutil.which("nvidia-smi")
    if smi:
        try:
            env["gpu"] = subprocess.run([smi, "--query-gpu=name,memory.total,driver_version", "--format=csv,noheader"],
                                        capture_output=True, text=True, timeout=3).stdout.strip()
        except Exception:                                      # noqa: BLE001
            pass
    if platform.system() == "Darwin":
        try:
            env["chip"] = subprocess.run(["sysctl", "-n", "machdep.cpu.brand_string"], capture_output=True, text=True, timeout=3).stdout.strip()
        except Exception:                                      # noqa: BLE001
            pass
    try:
        from app.editions import resolve_edition
        env["edicion"] = resolve_edition()
    except Exception:                                          # noqa: BLE001
        pass
    env["variables"] = {k: v for k, v in os.environ.items() if k.startswith("ANDROMEDA_") and "KEY" not in k and "TOKEN" not in k and "SECRET" not in k}
    return env


class Run:
    """Una ejecución de la prueba: estado visible desde la interfaz + resultados + muestras."""

    def __init__(self, app, passes: int, scope: str):
        self.app, self.passes, self.scope = app, passes, scope
        self.id = time.strftime("%Y%m%d-%H%M%S")
        self.status = "starting"            # starting | running | done | cancelled | error
        self.started = time.time()
        self.finished: float | None = None
        self.current = ""
        self.results: list[dict] = []
        self.total_est = 0
        self.passno = 0
        self.report_paths: dict = {}
        self.closed = False                 # True cuando el informe ya está guardado (o ha fallado)
        self.error: str | None = None
        self.cancel = asyncio.Event()
        self.sampler: Sampler | None = None
        self.env: dict = {}
        self.diag_since = 0
        self.rec = None                     # Recorder de cobertura (selftest_coverage)
        self.extra: dict = {}               # datos libres de los escenarios (tablas de modelos, embeddings…)

    # ── instantánea para la interfaz ──
    def view(self, since: int = 0) -> dict:
        c = {k: sum(1 for r in self.results if r["status"] == k) for k in (OK, WARN, FAIL, SKIP)}
        # el final se anuncia cuando el informe ya se puede abrir, no antes
        status = "running" if self.status in ("done", "error", "cancelled") and not self.closed else self.status
        return {"id": self.id, "status": status, "passes": self.passes, "pass": self.passno, "scope": self.scope,
                "current": self.current, "counts": c, "done": len(self.results), "total_est": self.total_est,
                "elapsed_s": round((self.finished or time.time()) - self.started, 1), "error": self.error,
                "results": self.results[since:], "next": len(self.results), "report": self.report_paths}

    async def step(self, group: str, name: str, fn, *, timeout: float = 120.0) -> dict | None:
        """Ejecuta un paso, mide tiempo y recursos y guarda el resultado. Nunca lanza (salvo cancelación)."""
        if self.cancel.is_set():
            raise Cancelled()
        self.current = f"{group} · {name}"
        t0 = time.time()
        p0 = time.perf_counter()
        status, detail, metrics, error = OK, "", {}, None
        try:
            r = await asyncio.wait_for(fn(), timeout=timeout)
            if isinstance(r, dict):
                status = r.pop("status", OK)
                detail = r.pop("detail", "")
                metrics = r
            elif isinstance(r, str):
                detail = r
        except Skip as e:
            status, detail = SKIP, str(e)
        except asyncio.TimeoutError:
            status, error = FAIL, f"tiempo agotado ({timeout:.0f} s)"
        except asyncio.CancelledError:
            raise
        except Exception as e:                                  # noqa: BLE001
            status, error = FAIL, f"{type(e).__name__}: {str(e)[:300]}"
        ms = round((time.perf_counter() - p0) * 1000)
        t1 = time.time()
        row = {"n": len(self.results) + 1, "pass": self.passno, "group": group, "name": name, "status": status, "ms": ms,
               "detail": detail[:600], "error": error, "metrics": metrics,
               "recursos": self.sampler.window(t0, t1) if self.sampler else {}, "t": round(t0 - self.started, 2)}
        self.results.append(row)
        try:
            from app.observability import diagnostics
            diagnostics.log("prueba", f"[{status}] {group} · {name} ({ms} ms){' — ' + (error or detail)[:160] if (error or detail) else ''}",
                            data={k: row[k] for k in ("group", "name", "status", "ms", "metrics")},
                            level={OK: "success", WARN: "warn", FAIL: "error", SKIP: "info"}[status])
        except Exception:                                       # noqa: BLE001
            pass
        return row
