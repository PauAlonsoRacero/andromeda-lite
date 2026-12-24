"""Arranque compartido de las pruebas de interfaz: backend real + (opcional) Ollama falso. Solo para tests."""
import contextlib
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_up(port, secs=60):
    t0 = time.time()
    while True:
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=2)
            return
        except urllib.error.HTTPError:      # 503 = sin Ollama, pero el servidor ya responde
            return
        except Exception:  # noqa: BLE001
            if time.time() - t0 > secs:
                raise
            time.sleep(0.5)


def seed_onboarding(port):
    """Marca el onboarding como hecho desde el arranque: así ningún flujo repite goto → evaluar → recargar → esperar (~4 s cada uno)."""
    import json
    import re
    html = urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=10).read().decode("utf-8", "replace")
    m = re.search(r'andromeda-token[^>]*content="([^"]+)"', html)
    h = {"Content-Type": "application/json", **({"X-Andromeda-Token": m.group(1)} if m else {})}
    req = urllib.request.Request(f"http://127.0.0.1:{port}/api/uistate/onboarding_done", data=json.dumps({"value": "true"}).encode(), headers=h, method="PUT")
    urllib.request.urlopen(req, timeout=10).read()


@contextlib.contextmanager
def stack(tmp: Path, fake_ollama=False, *, first_run=False):
    """Devuelve (puerto, workspace). Levanta uvicorn sirviendo frontend/dist y, si se pide, el Ollama falso."""
    ws, data = tmp / "ws", tmp / "data"
    ws.mkdir(exist_ok=True)
    data.mkdir(exist_ok=True)
    be = free_port()
    env = {**os.environ, "ANDROMEDA_ENVIRONMENT": "test", "ANDROMEDA_RATE_LIMIT": "0", "ANDROMEDA_DATA_DIR": str(data), "ANDROMEDA_WORKSPACE": str(ws),
           "ANDROMEDA_SECRETS_BACKEND": "file", "ANDROMEDA_FRONTEND_DIST": str(ROOT / "frontend/dist"),
           "ANDROMEDA_PORT": str(be), "HOME": str(tmp)}
    procs = []
    if first_run:
        env["ANDROMEDA_OLLAMA_BASE_URL"] = f"http://127.0.0.1:{free_port()}"
    if fake_ollama:
        fo = free_port()
        env["ANDROMEDA_OLLAMA_BASE_URL"] = f"http://127.0.0.1:{fo}"
        procs.append(subprocess.Popen([sys.executable, str(ROOT / "tests/e2e/fake_ollama.py"), str(fo)]))
    procs.append(subprocess.Popen([sys.executable, "-m", "uvicorn", "main:app", "--port", str(be)], cwd=ROOT / "backend", env=env,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
    try:
        wait_up(be)
        if not first_run:
            seed_onboarding(be)
        yield be, ws
    finally:
        for p in procs:
            p.terminate()


def enable_agent(pg):
    """El interruptor de herramientas vive en el menú «+» (antes era un botón suelto): lo abre y lo activa si está apagado."""
    pg.get_by_test_id("chat-modes").click()
    pg.locator('[data-menu=modes] [role="menuitemcheckbox"]').filter(has_text="Turn on tools").first.click()
