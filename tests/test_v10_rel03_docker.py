"""REL-03 (Plan Maestro v10): contenedor endurecido. Se prueba la configuración (compose, Dockerfile, k8s), el healthcheck con un servidor real
y el detector de exposición de Ollama. NO probado aquí: `docker compose up` (no hay daemon de Docker en este entorno). Sí se arrancó el backend
con la carpeta de la app en SOLO LECTURA (mount namespace) y datos en un directorio aparte: ver docs/dev/rel03-docker.md."""
import json
import re
import socket
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "backend"))
import check_ollama_exposure as ox  # noqa: E402
import healthcheck as hc  # noqa: E402

C = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
DF = (ROOT / "backend/Dockerfile").read_text(encoding="utf-8")


@pytest.mark.parametrize("svc", ["backend", "frontend"])
def test_servicios_endurecidos(svc):
    s = C["services"][svc]
    assert s["read_only"] is True and s["cap_drop"] == ["ALL"] and "no-new-privileges:true" in s["security_opt"]
    assert s["pids_limit"] and s["mem_limit"] and s["cpus"]
    assert any(str(t).startswith("/tmp") for t in s["tmpfs"])
    assert "privileged" not in s and "cap_add" not in s and "user" not in s or s.get("user") not in ("0", "root", 0)


def test_configuracion_en_solo_lectura_y_volumenes_de_datos_intactos():
    v = C["services"]["backend"]["volumes"]
    assert "./config:/config:ro" in v
    assert "andromeda_data:/app/data" in v and "andromeda_logs:/app/logs" in v, "no se rompen los volúmenes de datos"
    assert C["volumes"]["andromeda_data"]["name"] == "andromeda_data"
    assert not any(":ro" in x for x in v if "andromeda_data" in x or "andromeda_logs" in x), "datos y logs deben poder escribirse"


def test_los_datos_van_al_volumen_en_compose_imagen_y_k8s():
    assert "ANDROMEDA_DATA_DIR=/app/data" in C["services"]["backend"]["environment"]
    assert re.search(r"^ENV ANDROMEDA_DATA_DIR=/app/data$", DF, re.M)
    cm = yaml.safe_load((ROOT / "deploy/k8s/10-configmap.yaml").read_text(encoding="utf-8"))
    assert cm["data"]["ANDROMEDA_DATA_DIR"] == "/app/data"
    assert re.search(r"^USER 1000$", DF, re.M) and "PYTHONDONTWRITEBYTECODE=1" in DF


def test_ollama_no_se_publica_ni_se_expone():
    txt = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    assert "11434" in json.dumps(C["services"]["backend"]["environment"]) and "ollama" not in C["services"]
    for s in C["services"].values():
        assert not any("11434" in str(p) for p in s.get("ports", []))
        assert all(str(p).startswith("127.0.0.1:") for p in s.get("ports", [])), "todo puerto publicado va solo a localhost"
    assert "0.0.0.0" not in txt
    assert any("host.docker.internal" in e for e in C["services"]["backend"]["extra_hosts"])


def test_guia_de_despliegue_dice_como_y_no_aconseja_0000():
    g = (ROOT / "docs/desplegar-docker.md").read_text(encoding="utf-8")
    assert "172.28.0.1" in g and "check_ollama_exposure.py" in g
    assert not re.search(r"OLLAMA_HOST=0\.0\.0\.0(?!.*(nunca|no |evita|never))", g.replace("`", ""), re.I | re.S) or "nunca" in g.lower()


def test_k8s_backend_sigue_endurecido():
    d = yaml.safe_load_all((ROOT / "deploy/k8s/30-backend.yaml").read_text(encoding="utf-8"))
    dep = next(x for x in d if x and x.get("kind") == "Deployment")
    sc = dep["spec"]["template"]["spec"]["containers"][0]["securityContext"]
    assert sc["readOnlyRootFilesystem"] is True and sc["allowPrivilegeEscalation"] is False and sc["capabilities"]["drop"] == ["ALL"]


def test_el_ci_prueba_el_contenedor_endurecido():
    ci = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))
    pasos = ci["jobs"]["docker-build"]["steps"]
    p = next(s for s in pasos if "endurecido" in s.get("name", ""))
    for x in ("docker compose", "smoke_http.py", "ReadonlyRootfs", "CapDrop", "docker compose down"):
        assert x in p["run"]
    assert "|| true" not in p["run"]


# ── healthcheck con servidor real ──
def _srv(code, body):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            self.send_response(code)
            self.end_headers()
            self.wfile.write(body)
    s = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return s, f"http://127.0.0.1:{s.server_address[1]}/"


@pytest.mark.parametrize("code,body,esperado", [(200, b'{"status":"ok"}', True), (503, b'{"status":"degraded"}', True),
                                                (503, b"<html>bad gateway</html>", False), (500, b'{"status":"x"}', False),
                                                (200, b'{"otra":1}', False)])
def test_healthcheck_acepta_degradado_y_rechaza_el_resto(code, body, esperado):
    s, url = _srv(code, body)
    try:
        assert hc.vivo(url) is esperado
    finally:
        s.shutdown()


def test_healthcheck_sin_servidor_es_no_vivo():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    assert hc.vivo(f"http://127.0.0.1:{p}/", timeout=1) is False


def test_dockerfile_y_compose_usan_el_healthcheck():
    assert "healthcheck.py" in DF and "healthcheck.py" in json.dumps(C["services"]["backend"]["healthcheck"])


# ── exposición de Ollama ──
def test_detecta_ollama_en_direccion_no_local():
    srv = socket.socket()
    srv.bind(("0.0.0.0", 0))
    srv.listen(5)
    port = srv.getsockname()[1]
    try:
        ips = [i for i in ox.direcciones() if not i.startswith("127.")]
        if not ips:
            pytest.skip("sin dirección de red no local en este entorno")
        assert ox.expuestas(port, [], addrs=ips) == ips                      # escucha en 0.0.0.0 → expuesto
        assert ox.expuestas(port, [f"{ips[0]}/32"], addrs=ips[:1]) == []     # la red permitida (bridge) no cuenta
    finally:
        srv.close()


def test_loopback_no_cuenta_como_exposicion():
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(5)
    try:
        assert ox.expuestas(srv.getsockname()[1], [], addrs=["127.0.0.1"]) == []
        assert ox.main(["--port", str(srv.getsockname()[1])]) == 0
    finally:
        srv.close()
