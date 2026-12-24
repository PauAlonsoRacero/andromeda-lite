"""§4.14 — la paleta de comandos (Ctrl/Cmd+K) en Chromium real. Se omite si falta Playwright/Chromium o frontend/dist."""
import os
import socket
import subprocess
import sys
import time
import urllib.error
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


def test_paleta_ctrl_k(tmp_path):
    from playwright.sync_api import sync_playwright
    try:
        with sync_playwright() as p:
            p.chromium.launch().close()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"Chromium no disponible: {exc}")
    port = _port()
    (tmp_path / "data").mkdir()
    (tmp_path / "shots").mkdir()
    env = {**os.environ, "ANDROMEDA_ENVIRONMENT": "test", "ANDROMEDA_DATA_DIR": str(tmp_path / "data"), "ANDROMEDA_SECRETS_BACKEND": "file",
           "ANDROMEDA_FRONTEND_DIST": str(ROOT / "frontend/dist"), "ANDROMEDA_PORT": str(port), "HOME": str(tmp_path)}
    be = subprocess.Popen([sys.executable, "-m", "uvicorn", "main:app", "--port", str(port)], cwd=ROOT / "backend", env=env,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        t0 = time.time()
        while True:
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=2)
                break
            except urllib.error.HTTPError:      # 503 = sin Ollama, pero el servidor ya responde
                break
            except Exception:  # noqa: BLE001
                if time.time() - t0 > 60:
                    raise
                time.sleep(0.5)
        sys.path.insert(0, str(ROOT / "tests/e2e"))
        from harness import seed_onboarding
        seed_onboarding(port)
        r = subprocess.run([sys.executable, str(ROOT / "tests/e2e/palette_flow.py"), str(port), str(tmp_path / "shots")],
                           capture_output=True, text=True, timeout=120)
        assert r.returncode == 0, r.stdout + r.stderr
    finally:
        be.terminate()
