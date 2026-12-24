"""Comprueba la carrera sin arrancar el webview ni consultar Ollama."""
import os
from pathlib import Path
import subprocess
import sys


def test_pending_backend_keeps_loopback_port(tmp_path):
    script = """
import os
import desktop as app
from concurrent.futures import ThreadPoolExecutor

assert app._backend_socket.getsockname() == ('127.0.0.1', app.PORT)
assert os.environ['ANDROMEDA_PORT'] == str(app.PORT)
assert not app._port_is_free(app.PORT)
with ThreadPoolExecutor(5) as pool:
    sockets = list(pool.map(lambda i: app._reserve_port(), range(5)))
try:
    ports = [s.getsockname()[1] for s in sockets]
    assert len(set([app.PORT, *ports])) == 6
    assert all(not app._port_is_free(p) for p in ports)
finally:
    for s in sockets:
        s.close()
    app._backend_socket.close()
"""
    env = {**os.environ, "HOME": str(tmp_path), "APPDATA": str(tmp_path),
           "ANDROMEDA_DATA_DIR": str(tmp_path / "datos"), "ANDROMEDA_PORT": "1"}
    subprocess.run([sys.executable, "-c", script], env=env, check=True, timeout=30,
                   cwd=Path(__file__).resolve().parents[1])
