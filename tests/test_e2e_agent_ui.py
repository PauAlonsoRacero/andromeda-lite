"""F59 — recorrido de interfaz real en Chromium: modo agente, aprobación de escritura y panel de progreso.

Levanta un Ollama falso con guion (tests/e2e/fake_ollama.py) y el backend real sirviendo el frontend compilado.
Se omite si falta Playwright/Chromium o `frontend/dist` (npm run build). Limitación: Chromium no es WKWebView
(macOS) ni WebView2 (Windows): lo que depende de pywebview se prueba a mano.
"""
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
pytest.importorskip("playwright.sync_api")
if not (ROOT / "frontend/dist/index.html").exists():
    pytest.skip("falta frontend/dist (npm run build)", allow_module_level=True)


def _port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


# Cada prueba usa un servidor simulado. No descubrir el Ollama real del equipo.
_TEST_SERVER = """
import os
import uvicorn
import app.ollama_resolver as resolver
resolver.CANDIDATE_URLS = (os.environ["ANDROMEDA_OLLAMA_BASE_URL"],)
uvicorn.run("main:app", port=int(os.environ["ANDROMEDA_PORT"]))
"""


def _wait(url, secs=60):
    t0 = time.time()
    while time.time() - t0 < secs:
        try:
            urllib.request.urlopen(url, timeout=2)
            return
        except Exception:  # noqa: BLE001
            time.sleep(0.5)
    raise TimeoutError(url)


def test_agente_aprobacion_y_panel_de_progreso(tmp_path):
    from playwright.sync_api import sync_playwright
    try:
        with sync_playwright() as p:
            p.chromium.launch().close()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"Chromium no disponible: {exc}")
    fo, be = _port(), _port()
    ws, data, shots = tmp_path / "ws", tmp_path / "data", tmp_path / "shots"
    for d in (ws, data, shots):
        d.mkdir()
    env = {**os.environ, "ANDROMEDA_ENVIRONMENT": "test", "ANDROMEDA_OLLAMA_BASE_URL": f"http://127.0.0.1:{fo}",
           "ANDROMEDA_DATA_DIR": str(data), "ANDROMEDA_WORKSPACE": str(ws), "ANDROMEDA_SECRETS_BACKEND": "file",
           "ANDROMEDA_FRONTEND_DIST": str(ROOT / "frontend/dist"), "ANDROMEDA_PORT": str(be), "HOME": str(tmp_path)}
    procs = [subprocess.Popen([sys.executable, str(ROOT / "tests/e2e/fake_ollama.py"), str(fo)]),
             subprocess.Popen([sys.executable, "-c", _TEST_SERVER], cwd=ROOT / "backend", env=env,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)]
    try:
        _wait(f"http://127.0.0.1:{fo}/api/tags")
        _wait(f"http://127.0.0.1:{be}/api/health")
        r = subprocess.run([sys.executable, str(ROOT / "tests/e2e/agent_flow.py"), str(ws), str(shots), str(be)],
                           capture_output=True, text=True, timeout=180)
        assert r.returncode == 0, r.stdout[-1500:] + r.stderr[-1500:]
        assert "errores de página: []" in r.stdout, r.stdout
    finally:
        for pr in procs:
            pr.terminate()
        shutil.rmtree(tmp_path, ignore_errors=True)


def test_modo_code_carpeta_diff_y_deshacer(tmp_path):
    from playwright.sync_api import sync_playwright
    try:
        with sync_playwright() as p:
            p.chromium.launch().close()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"Chromium no disponible: {exc}")
    fo, be = _port(), _port()
    ws, data, shots, proj = tmp_path / "ws", tmp_path / "data", tmp_path / "shots", tmp_path / "proyecto"
    for d in (ws, data, shots, proj):
        d.mkdir()
    env = {**os.environ, "ANDROMEDA_ENVIRONMENT": "test", "ANDROMEDA_OLLAMA_BASE_URL": f"http://127.0.0.1:{fo}",
           "ANDROMEDA_DATA_DIR": str(data), "ANDROMEDA_WORKSPACE": str(ws), "ANDROMEDA_SECRETS_BACKEND": "file",
           "ANDROMEDA_FRONTEND_DIST": str(ROOT / "frontend/dist"), "ANDROMEDA_PORT": str(be), "HOME": str(tmp_path)}
    procs = [subprocess.Popen([sys.executable, str(ROOT / "tests/e2e/fake_ollama.py"), str(fo)]),
             subprocess.Popen([sys.executable, "-c", _TEST_SERVER], cwd=ROOT / "backend", env=env,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)]
    try:
        _wait(f"http://127.0.0.1:{fo}/api/tags")
        _wait(f"http://127.0.0.1:{be}/api/health")
        sys.path.insert(0, str(ROOT / "tests/e2e"))
        from harness import seed_onboarding
        seed_onboarding(be)
        r = subprocess.run([sys.executable, str(ROOT / "tests/e2e/code_flow.py"), str(proj), str(ws), str(shots), str(be)],
                           capture_output=True, text=True, timeout=180)
        assert r.returncode == 0, r.stdout[-1500:] + r.stderr[-1500:]
        assert "errores de página: []" in r.stdout, r.stdout
    finally:
        for pr in procs:
            pr.terminate()
        if os.environ.get('KEEP_SHOTS'):
            shutil.copytree(shots, os.environ['KEEP_SHOTS'], dirs_exist_ok=True)
        shutil.rmtree(tmp_path, ignore_errors=True)
