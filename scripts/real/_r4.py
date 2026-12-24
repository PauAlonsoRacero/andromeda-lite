"""scripts/real/_r4.py — utilidades comunes de los módulos R4 (arrancar la app real con datos temporales, cliente HTTP, procesos).

Solo biblioteca estándar + psutil (ya es dependencia del backend). No toca código de producto.
"""
from __future__ import annotations

import http.client
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.parse
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def ollama_url_of(obj) -> str:
    """rt.start_fake() puede devolver un objeto con .url/.base_url, una tupla o un str: se normaliza."""
    if isinstance(obj, str):
        return obj
    if isinstance(obj, (tuple, list)):
        for x in obj:
            u = ollama_url_of(x) if x is not None else ""
            if u.startswith("http"):
                return u
    for attr in ("url", "base_url", "base"):
        v = getattr(obj, attr, None)
        if isinstance(v, str) and v.startswith("http"):
            return v
    port = getattr(obj, "port", None)
    return f"http://127.0.0.1:{port}" if port else ""


class Client:
    """HTTP con conexión persistente y cabecera de token. get() devuelve (status, ms, nbytes, cuerpo)."""

    def __init__(self, base: str, token: str | None = None, timeout: float = 30.0):
        u = urllib.parse.urlparse(base)
        self.host, self.port, self.timeout, self.token = u.hostname, u.port or 80, timeout, token
        self._c: http.client.HTTPConnection | None = None

    def _conn(self):
        if self._c is None:
            self._c = http.client.HTTPConnection(self.host, self.port, timeout=self.timeout)
        return self._c

    def request(self, method: str, path: str, body=None):
        h = {"Content-Type": "application/json"}
        if self.token:
            h["X-Andromeda-Token"] = self.token
        data = json.dumps(body).encode() if body is not None else None
        for intento in (0, 1):
            t0 = time.perf_counter()
            try:
                c = self._conn()
                c.request(method, path, body=data, headers=h)
                r = c.getresponse()
                raw = r.read()
                return r.status, (time.perf_counter() - t0) * 1e3, len(raw), raw
            except (OSError, http.client.HTTPException) as exc:
                self.close()
                if intento:
                    return 0, (time.perf_counter() - t0) * 1e3, 0, str(exc).encode()
        return 0, 0.0, 0, b""

    def get(self, path: str):
        return self.request("GET", path)

    def post(self, path: str, body=None):
        return self.request("POST", path, body if body is not None else {})

    def json(self, method: str, path: str, body=None):
        st, _, _, raw = self.request(method, path, body)
        try:
            return st, json.loads(raw.decode("utf-8", "replace"))
        except ValueError:
            return st, None

    def close(self):
        if self._c is not None:
            try:
                self._c.close()
            except OSError:
                pass
            self._c = None


class App:
    """La app real (uvicorn main:app) con datos TEMPORALES. Nunca toca los datos del usuario."""

    def __init__(self, ollama_url: str = "", extra_env: dict | None = None, tmp: Path | None = None, port: int | None = None):
        self._own_tmp = tmp is None
        self.tmp = Path(tmp or tempfile.mkdtemp(prefix="andromeda-real-"))
        for d in ("data", "home", "ws"):
            (self.tmp / d).mkdir(parents=True, exist_ok=True)
        self.port = port or free_port()
        self.ollama_url = ollama_url or f"http://127.0.0.1:{free_port()}"      # puerto cerrado = sin Ollama
        self.extra_env = extra_env or {}
        self.proc: subprocess.Popen | None = None
        self.token: str | None = None
        self.log = self.tmp / "app.log"

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    @property
    def data_dir(self) -> Path:
        return self.tmp / "data"

    def env(self) -> dict:
        h = str(self.tmp / "home")
        e = {**os.environ, "ANDROMEDA_DATA_DIR": str(self.data_dir), "HOME": h, "USERPROFILE": h,
             "XDG_DATA_HOME": h + "/.local", "ANDROMEDA_WORKSPACE": str(self.tmp / "ws"), "ANDROMEDA_SECRETS_BACKEND": "file",
             "NO_PROXY": "127.0.0.1,localhost", "no_proxy": "127.0.0.1,localhost", "ANDROMEDA_ENVIRONMENT": "test",
             "ANDROMEDA_PORT": str(self.port), "ANDROMEDA_RATE_LIMIT": "0", "ANDROMEDA_INSTANCE_ID": os.urandom(8).hex(),
             "ANDROMEDA_FRONTEND_DIST": str(REPO / "frontend" / "dist"), "ANDROMEDA_OLLAMA_BASE_URL": self.ollama_url,
             "OLLAMA_HOST": self.ollama_url, "PYTHONPATH": f"{REPO / 'backend'}{os.pathsep}{REPO}"}
        e.update({k: str(v) for k, v in self.extra_env.items()})
        return e

    def start(self, wait: float = 90.0) -> dict:
        """Arranca y mide: ms hasta /api/health/instance y hasta que / sirve la UI. Lanza RuntimeError si no arranca."""
        lf = open(self.log, "ab")
        t0 = time.perf_counter()
        self.proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "main:app", "--host", "127.0.0.1", "--port", str(self.port),
                                      "--log-level", "warning"], cwd=REPO / "backend", env=self.env(), stdout=lf, stderr=lf,
                                     start_new_session=True)
        res = {"health_ms": None, "ui_ms": None}
        c = Client(self.base, timeout=3)
        while time.perf_counter() - t0 < wait:
            if self.proc.poll() is not None:
                raise RuntimeError(f"la app terminó con código {self.proc.returncode} (ver {self.log}): {self.tail()}")
            if res["health_ms"] is None:
                st, *_ = c.get("/api/health/instance")
                if st == 200:
                    res["health_ms"] = (time.perf_counter() - t0) * 1e3
            if res["health_ms"] is not None:
                st, _, _, raw = c.get("/")
                if st == 200 and b"<html" in raw[:2000].lower() + raw[:2000]:
                    res["ui_ms"] = (time.perf_counter() - t0) * 1e3
                    m = re.search(rb'andromeda-(?:session-)?token[^>]*content="([^"]+)"', raw)
                    self.token = m.group(1).decode() if m else None
                    c.close()
                    return res
            time.sleep(0.1)
        raise RuntimeError(f"la app no respondió en {wait:.0f} s: {self.tail()}")

    def tail(self, n: int = 600) -> str:
        try:
            return self.log.read_text("utf-8", "replace")[-n:]
        except OSError:
            return ""

    def client(self, timeout: float = 30.0) -> Client:
        return Client(self.base, self.token, timeout)

    def rss_mb(self) -> float | None:
        """RSS del proceso uvicorn y de sus hijos (MB)."""
        try:
            import psutil
            p = psutil.Process(self.proc.pid)
            return sum(x.memory_info().rss for x in [p, *p.children(recursive=True)]) / 2**20
        except Exception:                                   # noqa: BLE001
            return None

    def cpu_times(self) -> float | None:
        try:
            import psutil
            p = psutil.Process(self.proc.pid)
            return sum(t.user + t.system for t in (x.cpu_times() for x in [p, *p.children(recursive=True)]))
        except Exception:                                   # noqa: BLE001
            return None

    def stop(self, brusco: bool = False) -> None:
        if self.proc and self.proc.poll() is None:
            try:
                os.killpg(self.proc.pid, signal.SIGKILL if brusco else signal.SIGTERM)
            except (ProcessLookupError, PermissionError, OSError):
                pass
            try:
                self.proc.wait(15)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(self.proc.pid, signal.SIGKILL)
                except OSError:
                    pass
        self.proc = None

    def cleanup(self) -> None:
        self.stop()
        if self._own_tmp:
            shutil.rmtree(self.tmp, ignore_errors=True)

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, *a):
        self.cleanup()


def dir_size(p: Path) -> int:
    tot = 0
    for root, _, files in os.walk(p):
        for f in files:
            try:
                tot += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    return tot


def pct(xs: list[float], q: float) -> float | None:
    if not xs:
        return None
    s = sorted(xs)
    k = (len(s) - 1) * q / 100
    lo = int(k)
    hi = min(lo + 1, len(s) - 1)
    return round(s[lo] + (s[hi] - s[lo]) * (k - lo), 3)


def kill_children_of_self() -> int:
    """Mata los procesos hijos (y sus grupos) del proceso actual: limpieza del orquestador tras un timeout."""
    n = 0
    try:
        import psutil
        for ch in psutil.Process().children(recursive=True):
            try:
                ch.kill()
                n += 1
            except psutil.Error:
                pass
    except ImportError:
        pass
    return n


def has_playwright() -> tuple[bool, str]:
    """(disponible, cómo instalarlo). Playwright de Python + Chromium instalado; solo herramienta de pruebas, nunca del producto."""
    how = "pip install playwright && python -m playwright install chromium   (alternativa Node: npx playwright install chromium)"
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return False, how
    try:
        with sync_playwright() as p:
            if not os.path.exists(p.chromium.executable_path):
                return False, "Playwright está, falta el navegador: python -m playwright install chromium"
    except Exception as e:                                  # noqa: BLE001
        return False, f"Playwright no arranca ({type(e).__name__}): {how}"
    return True, ""
