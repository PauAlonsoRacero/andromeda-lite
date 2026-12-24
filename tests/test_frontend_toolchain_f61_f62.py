"""F61 (Vite con aviso corregido; dev server solo local) y F62 (Node con soporte)."""
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
FRONT = ROOT / "frontend"
PKG = json.loads((FRONT / "package.json").read_text(encoding="utf-8"))


def _mayor(rango: str) -> int:
    return int(re.search(r"\d+", rango).group(0))


def test_f61_vite_8_o_superior():
    assert _mayor(PKG["devDependencies"]["vite"]) >= 8
    lock = json.loads((FRONT / "package-lock.json").read_text(encoding="utf-8"))
    assert _mayor(lock["packages"]["node_modules/vite"]["version"]) >= 8


def _host_de_vite(env_extra):
    if not shutil.which("node"):
        pytest.skip("node no disponible")
    env = {k: v for k, v in os.environ.items() if k != "VITE_HOST"}
    env.update(env_extra)
    r = subprocess.run(
        ["node", "-e", "import('./vite.config.js').then(m=>console.log(JSON.stringify(m.default.server.host)))"],
        cwd=FRONT, env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout.strip().splitlines()[-1])


def test_f61_dev_server_solo_escucha_en_loopback_por_defecto():
    assert _host_de_vite({}) == "127.0.0.1"


def test_f61_host_abierto_solo_con_variable_explicita():
    assert _host_de_vite({"VITE_HOST": "0.0.0.0"}) == "0.0.0.0"


def test_f61_compose_dev_publica_en_loopback_y_abre_vite_con_la_variable():
    texto = (ROOT / "docker-compose.dev.yml").read_text(encoding="utf-8")
    for p in re.findall(r'^\s*-\s*"([^"]*:\d+:\d+|\d+:\d+)"', texto, re.M):
        assert p.startswith("127.0.0.1:"), f"puerto expuesto en todas las interfaces: {p}"
    assert "VITE_HOST=0.0.0.0" in texto            # dentro del contenedor sí hace falta


def test_f62_engines_declarado_con_node_soportado():
    rango = PKG.get("engines", {}).get("node", "")
    assert rango, "falta engines.node"
    assert ">=22" in rango.replace(" ", "")


def test_f62_nvmrc():
    assert _mayor((ROOT / ".nvmrc").read_text()) >= 22


def test_f62_ci_release_y_docker_usan_node_22_o_superior():
    archivos = [ROOT / ".github/workflows/ci.yml", ROOT / ".github/workflows/ci-macos.yml", ROOT / ".github/workflows/release.yml"]
    for f in archivos:
        for v in re.findall(r'node-version:\s*"?(\d+)', f.read_text(encoding="utf-8")):
            assert int(v) >= 22, f"{f.name}: node {v}"
    for f in (FRONT / "Dockerfile", ROOT / "docker-compose.dev.yml"):
        for v in re.findall(r"node:(\d+)", f.read_text(encoding="utf-8")):
            assert int(v) >= 22, f"{f.name}: node {v}"


def test_docker_el_proxy_conserva_host_con_puerto_y_vite_no_lo_reescribe():
    """Si Host llega como «backend:8000», el guardián de F21 rechaza toda petición."""
    assert "proxy_set_header   Host              $http_host" in (FRONT / "nginx.conf").read_text(encoding="utf-8")
    assert "changeOrigin: false" in (FRONT / "vite.config.js").read_text(encoding="utf-8")


def test_docker_dev_declara_el_cidr_de_confianza():
    assert "ANDROMEDA_TRUSTED_CIDR" in (ROOT / "docker-compose.dev.yml").read_text(encoding="utf-8")
