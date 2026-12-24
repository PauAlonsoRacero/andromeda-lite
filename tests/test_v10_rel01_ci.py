"""REL-01 (Plan Maestro v10, G-058): huecos del CI."""
import json
import socket
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
import yaml

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ / "scripts"))
import smoke_http  # noqa: E402

CI = (RAIZ / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")


def _puerto_libre() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def _servidor(codigo: int, cuerpo: bytes):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            self.send_response(codigo)
            self.end_headers()
            self.wfile.write(cuerpo)
    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def test_un_backend_caido_hace_fallar_el_humo():
    assert smoke_http.main([f"http://127.0.0.1:{_puerto_libre()}/api/health", "--timeout", "1", "--interval", "0.2"]) == 1


@pytest.mark.parametrize("codigo,cuerpo,esperado", [
    (200, json.dumps({"status": "ok"}).encode(), 0),
    (503, json.dumps({"status": "degraded"}).encode(), 0),          # sin Ollama en el CI: arrancó y contesta
    (500, json.dumps({"status": "error"}).encode(), 1),             # backend roto
    (200, b"<html>proxy</html>", 1),                                # no es el backend
    (200, json.dumps({"otra": 1}).encode(), 1),
])
def test_el_humo_distingue_un_backend_vivo_de_uno_roto(codigo, cuerpo, esperado):
    srv = _servidor(codigo, cuerpo)
    try:
        assert smoke_http.main([f"http://127.0.0.1:{srv.server_port}/", "--timeout", "1", "--interval", "0.2"]) == esperado
    finally:
        srv.shutdown()


def test_el_ci_usa_el_humo_que_falla_y_no_lo_silencia():
    assert "|| echo" not in CI
    assert "scripts/smoke_http.py" in CI


def test_kubeconform_con_version_y_hash_fijos():
    assert "releases/latest" not in CI
    assert "kubeconform/releases/download/v0.6.7/" in CI
    assert "95f14e87aa28c09d5941f11bd024c1d02fdc0303ccaa23f61cef67bc92619d73" in CI and "sha256sum -c" in CI


def test_todos_los_jobs_instalan_el_frontend_con_npm_ci():
    for job in yaml.safe_load(CI)["jobs"].values():
        for paso in job.get("steps", []):
            assert "npm install" not in str(paso.get("run", "")), paso


def test_el_job_e2e_ejecuta_todos_los_archivos_e2e_incluidos_los_marcados():
    job = yaml.safe_load(CI)["jobs"]["e2e-ui"]
    orden = next(p["run"] for p in job["steps"] if "pytest" in str(p.get("run", "")))
    assert "tests/test_e2e_*.py" in orden and '-m "not slow"' in orden     # pytest.ini excluye `e2e` por defecto


def test_las_acciones_siguen_fijadas_por_sha():
    import re
    for usa in re.findall(r"uses:\s*([^\s#]+)", CI):
        if usa.startswith("./"):
            continue
        assert re.search(r"@[0-9a-f]{40}$", usa), usa


def test_el_comando_documentado_de_pruebas_funciona_con_el_lock():
    """N-05: CLAUDE.md pedía --timeout=90 y pytest-timeout no está en el lock: pytest rechazaba el argumento."""
    lock = (RAIZ / "backend" / "locks" / "dev-linux.txt").read_text(encoding="utf-8")
    claude = (RAIZ / "CLAUDE.md").read_text(encoding="utf-8")
    if "pytest-timeout" not in lock:
        assert "--timeout=" not in claude


def test_hay_umbral_de_cobertura_y_no_por_debajo_del_medido():
    import re
    m = re.search(r"--cov-fail-under=(\d+)", CI)
    assert m and int(m.group(1)) >= 80          # 83 % medido el 11-nov-2026 (Linux); el ratchet solo sube
