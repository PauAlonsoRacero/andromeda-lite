"""core/llamacpp_manager.py — gestor OPCIONAL de un `llama-server` reforzado (Adenda 4, BE-03). DESACTIVADO por defecto.

Plantilla segura: loopback, clave generada (por ENTORNO, nunca en la línea de comandos), `--offline`, sin `--tools`/`--agent`/proxy MCP,
métricas apagadas salvo petición, una sola instancia, descarga por inactividad y margen de memoria. El modelo solo se carga si su hash
coincide con el manifiesto de IN-06 (`model_manifest`). Velocidad (caché KV cuantizada, especulativa): solo si hay una medición propia
por modelo que la apruebe (`llamacpp_policy.evaluate_measurement`); si no, no se activa.
Los procesos se registran en `core.processes` (dueño «llamacpp»): se cierran con la app.

NO PROBADO con un llama-server real (no existe aquí): los tests usan un proceso falso. Los nombres de opciones están en `llamacpp_policy`.
Reversión: apagar `enabled` (o `stop()`); no toca Ollama ni el flujo de chat. Cableado pendiente: `sweep()` periódico y una ruta de
inferencia que lea `connection()`.
"""
from __future__ import annotations

import json
import logging
import os
import secrets
import socket
import subprocess
import threading
import time
from pathlib import Path

from app.core import llamacpp_policy as pol
from app.core import processes

logger = logging.getLogger("andromeda.llamacpp")

DEFAULTS = {"enabled": False, "binary": "", "idle_seconds": 300, "margin_mib": 1024, "ctx_size": 4096, "n_gpu_layers": None,
            "parallel": 1, "metrics": False, "kv_cache_type": "f16", "speculative_draft": "", "extra_args": [], "measurements": {}}
_INT_LIMITS = {"idle_seconds": (30, 86400), "margin_mib": (256, 1 << 20), "ctx_size": (256, 1 << 21), "parallel": (1, 4)}
_SAFE_ENV = ("PATH", "SYSTEMROOT", "LANG", "LC_ALL", "TMPDIR", "TEMP", "TMP")      # el hijo NO hereda secretos ni proxies del entorno


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _free_mem() -> int | None:
    try:
        import psutil
        return int(psutil.virtual_memory().available)
    except Exception:                                         # noqa: BLE001
        return None


def _wait_ready(base_url: str, key: str, timeout: float) -> bool:
    import httpx
    fin = time.time() + timeout
    while time.time() < fin:
        try:
            r = httpx.get(f"{base_url}/health", headers={"Authorization": f"Bearer {key}"}, timeout=2.0, trust_env=False)
            if r.status_code == 200:
                return True
        except httpx.HTTPError:
            pass
        time.sleep(0.25)
    return False


def _popen(argv, env, log_path):
    log = open(log_path, "ab")
    kw = {"start_new_session": True} if os.name != "nt" else {"creationflags": getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)}
    try:
        return subprocess.Popen(argv, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=log, **kw)   # noqa: S603 (lista, sin shell)
    finally:
        log.close()


class LlamaCppManager:
    def __init__(self, data_dir, manifest, *, spawn=None, ready=None, free_mem=None, port_fn=None, clock=time.time, env=None,
                 register=None, terminate=None) -> None:
        self.dir = Path(data_dir) / "llamacpp"
        self.cfg_file = self.dir / "config.json"
        self.manifest = manifest
        self._spawn, self._ready = spawn or _popen, ready or _wait_ready
        self._free_mem, self._port, self._clock = free_mem or _free_mem, port_fn or _free_port, clock
        self._env_src = os.environ if env is None else env
        self._register = register or (lambda proc: processes.register(proc, "llamacpp"))
        self._terminate = terminate or (lambda proc: processes.terminate_all(owner_prefix="llamacpp"))
        self._lock = threading.RLock()
        self._run: dict | None = None             # {proc, model, port, key, started, last_used, argv}

    # --- configuración ------------------------------------------------------------------------------------------------------
    def config(self) -> dict:
        c = dict(DEFAULTS)
        try:
            raw = json.loads(self.cfg_file.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                c.update({k: raw[k] for k in DEFAULTS if k in raw})
        except (OSError, ValueError):
            pass
        return self._sanitize(c)

    @staticmethod
    def _sanitize(c: dict) -> dict:
        c["enabled"] = c.get("enabled") is True
        c["metrics"] = c.get("metrics") is True
        for k, (lo, hi) in _INT_LIMITS.items():
            try:
                c[k] = min(hi, max(lo, int(c[k])))
            except (TypeError, ValueError):
                c[k] = DEFAULTS[k]
        try:
            c["n_gpu_layers"] = None if c.get("n_gpu_layers") in (None, "") else max(-1, min(999, int(c["n_gpu_layers"])))
        except (TypeError, ValueError):
            c["n_gpu_layers"] = None
        if c.get("kv_cache_type") not in pol.KV_TYPES:
            c["kv_cache_type"] = "f16"
        c["binary"] = str(c.get("binary") or "")[:500]
        c["speculative_draft"] = str(c.get("speculative_draft") or "")[:200]
        c["extra_args"] = [str(a)[:200] for a in (c.get("extra_args") or [])][:40] if isinstance(c.get("extra_args"), list) else []
        c["measurements"] = c["measurements"] if isinstance(c.get("measurements"), dict) else {}
        return c

    def set_config(self, patch: dict) -> dict:
        """Aplica cambios admitidos. Rechaza con ValueError los `extra_args` que la política bloquea (y dice por qué)."""
        with self._lock:
            c = self.config()
            for k in DEFAULTS:
                if k in patch and k != "measurements":
                    c[k] = patch[k]
            if "extra_args" in patch:
                _, rej = pol.validate_extra_args(c["extra_args"])
                if rej:
                    raise ValueError("opciones rechazadas por política: " + "; ".join(f"{r['arg']} ({r['reason']})" for r in rej))
            if c.get("binary"):
                self.check_binary(c["binary"])
            c = self._sanitize(c)
            self._save(c)
            if not c["enabled"]:
                self.stop()
            return c

    def _save(self, c: dict) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        from app.platform_support.fsutil import atomic_write_json
        atomic_write_json(self.cfg_file, c, ensure_ascii=False, indent=1)

    @staticmethod
    def check_binary(path: str) -> Path:
        p = Path(path)
        if not p.is_absolute():
            raise ValueError("el binario debe ser una ruta absoluta")
        if not p.is_file() or not os.access(p, os.X_OK):
            raise ValueError("el binario no existe o no es ejecutable")
        return p

    # --- mediciones ---------------------------------------------------------------------------------------------------------
    def record_measurement(self, model: str, option: str, baseline: dict, candidate: dict, **kw) -> dict:
        """Guarda el veredicto de una medición propia (opción vs línea base, MISMO modelo). Una opción peor se descarta."""
        res = pol.evaluate_measurement(baseline, candidate, **kw)
        res["date"] = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime())
        with self._lock:
            c = self.config()
            c["measurements"].setdefault(str(model), {})[str(option)] = res
            self._save(c)
        return res

    @staticmethod
    def _approved(c: dict, model: str, option: str) -> bool:
        return bool((c["measurements"].get(model, {}).get(option) or {}).get("approved") is True)

    # --- línea de comandos --------------------------------------------------------------------------------------------------
    def build_command(self, model: str, *, port: int, binary: str | None = None) -> dict:
        """Construye (sin lanzar) la línea de comandos segura. Devuelve {argv, warnings, rejected, problems}. La clave NO va en argv."""
        c = self.config()
        e = self.manifest.get(model)
        if e is None:
            raise ValueError("modelo sin manifiesto")
        warns: list[str] = []
        argv = [binary or c["binary"] or "llama-server", "--model", e["path"], "--host", "127.0.0.1", "--port", str(int(port)), "--offline",
                "--ctx-size", str(c["ctx_size"]), "--parallel", str(c["parallel"]), "--sleep-idle-seconds", str(c["idle_seconds"]),
                "--fit", "on", "--fit-target", str(c["margin_mib"])]
        if c["n_gpu_layers"] is not None:
            argv += ["--n-gpu-layers", str(c["n_gpu_layers"])]
        kv = c["kv_cache_type"]
        if kv != "f16":
            if self._approved(c, model, f"kv:{kv}"):
                argv += ["--cache-type-k", kv, "--cache-type-v", kv]
            else:
                warns.append(f"caché KV «{kv}» descartada: no hay medición propia que la apruebe para {model}; se usa f16")
        if c["speculative_draft"]:
            d = self.manifest.get(c["speculative_draft"])
            if d is None:
                warns.append("modelo borrador sin manifiesto: especulativa descartada")
            elif not self._approved(c, model, "spec:draft"):
                warns.append(f"decodificación especulativa descartada: sin medición propia aprobada para {model}")
            else:
                argv += ["--model-draft", d["path"], "--draft-max", "16"]
        if c["metrics"]:
            argv.append("--metrics")
        extra, rej = pol.validate_extra_args(c["extra_args"])
        argv += extra
        problems = pol.check_final_argv(argv)
        return {"argv": argv, "warnings": warns, "rejected": rej, "problems": problems, "env_keys": ["LLAMA_API_KEY"]}

    def _child_env(self, key: str) -> dict:
        env = {k: v for k, v in self._env_src.items() if k in _SAFE_ENV}
        env["LLAMA_API_KEY"] = key
        return env

    # --- ciclo de vida ------------------------------------------------------------------------------------------------------
    def start(self, model: str, *, ready_timeout: float = 120.0) -> dict:
        """Arranca (o reutiliza) la única instancia. Lanza ValueError con el motivo si algo de la política no se cumple."""
        with self._lock:
            c = self.config()
            if not c["enabled"]:
                raise ValueError("el servidor llama.cpp gestionado está desactivado")
            binary = self.check_binary(c["binary"]) if c["binary"] else None
            if binary is None:
                raise ValueError("no hay binario de llama-server configurado")
            if self._run is not None and self._alive():
                if self._run["model"] == model:
                    self._run["last_used"] = self._clock()
                    return self.status()
                self.stop()                                   # una sola instancia: se sustituye, nunca conviven dos
            v = self.manifest.verify(model)
            if not v["ok"]:
                raise ValueError(f"modelo no verificado ({v['status']}): {v['reason']}")
            ok, why = pol.fit_check(int(v["size"]), self._free_mem(), c["margin_mib"] << 20)
            if not ok:
                raise ValueError(why)
            port = self._port()
            cmd = self.build_command(model, port=port, binary=str(binary))
            if cmd["problems"]:
                raise ValueError("la línea de comandos incumple la política: " + "; ".join(cmd["problems"]))
            key = secrets.token_urlsafe(32)
            self.dir.mkdir(parents=True, exist_ok=True)
            proc = self._spawn(cmd["argv"], self._child_env(key), str(self.dir / "server.log"))
            self._register(proc)
            now = self._clock()
            self._run = {"proc": proc, "model": model, "port": port, "key": key, "started": now, "last_used": now, "argv": cmd["argv"],
                         "warnings": cmd["warnings"]}
            if not self._ready(f"http://127.0.0.1:{port}", key, ready_timeout):
                self.stop()
                raise ValueError("llama-server no respondió a tiempo")
            logger.info(f"llama-server gestionado: {model} en 127.0.0.1:{port}")
            return self.status()

    def _alive(self) -> bool:
        p = self._run["proc"] if self._run else None
        return p is not None and p.poll() is None

    def stop(self) -> bool:
        with self._lock:
            r, self._run = self._run, None
            if r is None:
                return False
            self._terminate(r["proc"])
            return True

    def touch(self) -> None:
        with self._lock:
            if self._run is not None:
                self._run["last_used"] = self._clock()

    def sweep(self) -> str | None:
        """Llamar periódicamente: cierra por inactividad o si el proceso murió. Devuelve el motivo si cerró algo."""
        with self._lock:
            if self._run is None:
                return None
            if not self._alive():
                self._run = None
                return "dead"
            if self._clock() - self._run["last_used"] >= self.config()["idle_seconds"]:
                self.stop()
                return "idle"
            return None

    def connection(self) -> dict | None:
        """Datos para el cliente interno (URL y clave). La clave solo sale por aquí, nunca por `status()`."""
        with self._lock:
            if self._run is None or not self._alive():
                return None
            return {"base_url": f"http://127.0.0.1:{self._run['port']}", "api_key": self._run["key"], "model": self._run["model"]}

    def status(self) -> dict:
        with self._lock:
            c = self.config()
            r = self._run if (self._run is not None and self._alive()) else None
            return {"enabled": c["enabled"], "binary_set": bool(c["binary"]), "running": r is not None,
                    "model": r["model"] if r else None, "port": r["port"] if r else None, "host": "127.0.0.1",
                    "idle_seconds": c["idle_seconds"], "warnings": list(r["warnings"]) if r else [],
                    "since": r["started"] if r else None, "experimental_blocked": ["--tools", "--agent", "mcp-proxy"]}
