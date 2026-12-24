"""Sandbox de CLI (H4, 07/11/2026). Antes de esta ronda el CLI no se ejecutaba nunca ("execution": "disabled") y la
detección de «instalado» usaba el PATH de la app (desde el Finder no ve Homebrew): en el Mac de Pau salió [] incluso con git."""
import asyncio
import shutil
from pathlib import Path

import pytest

from app.agent import sandbox as sb
from app.mcp import cli_policy, cli_runner as cr

BWRAP = bool(shutil.which("bwrap")) and sb._detect_platform().kind == "bwrap"


def test_seatbelt_solo_escribe_en_su_temporal_y_lee_sus_credenciales(tmp_path):
    prof = {"binary": "aws", "creds": [".aws"]}
    t = cr.seatbelt_profile(tmp_path, prof, home="/Users/pau")
    assert "(deny file-write*)" in t and f'(subpath "{tmp_path.resolve()}")' in t
    assert '(deny file-read* file-write* (subpath "/Users/pau/.ssh"))' in t
    # la credencial del perfil se vuelve a permitir SOLO para leer y DESPUÉS de negarla (en SBPL gana la última)
    i_deny = t.index('(deny file-read* file-write* (subpath "/Users/pau/.aws"))')
    i_allow = t.index('(allow file-read* (subpath "/Users/pau/.aws"))')
    assert i_allow > i_deny and '(allow file-write* (subpath "/Users/pau/.aws"))' not in t
    assert "(deny network*)" not in t                                   # las CLI de nube necesitan red
    assert "(deny network*)" in cr.seatbelt_profile(tmp_path, {"binary": "x", "network": False}, home="/Users/pau")


def test_credenciales_con_salto_de_carpeta_se_ignoran(tmp_path):
    t = cr.seatbelt_profile(tmp_path, {"binary": "x", "creds": ["../../etc", "/.ssh/../.ssh"]}, home="/Users/pau")
    assert "allow file-read*" not in t


def test_bwrap_home_vacio_y_proyecto_en_solo_lectura(tmp_path):
    a = cr.bwrap_args(tmp_path / "w", {"binary": "gh", "creds": [".config/gh"]}, home="/home/p", cwd=tmp_path)
    s = " ".join(a)
    assert "--tmpfs /home/p" in s and "--remount-ro /home/p" in s and "--share-net" in s
    assert f"--ro-bind {tmp_path.resolve()} {tmp_path.resolve()}" in s


def test_sin_sandbox_no_se_ejecuta(monkeypatch):
    monkeypatch.setenv("ANDROMEDA_SANDBOX", "off")
    assert cr.kind() == "none" and not cr.available()
    r = asyncio.run(cr.run("git log"))
    assert r["status"] == "disabled" and "output" not in r


def test_entorno_depurado(monkeypatch, tmp_path):
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "x")
    monkeypatch.setenv("GITHUB_TOKEN", "y")
    env = cr.build_env(cli_policy.load_profile("aws"), tmp_path)
    assert "AWS_SECRET_ACCESS_KEY" not in env and "GITHUB_TOKEN" not in env
    assert env["TMPDIR"] == str(tmp_path) and env["GIT_OPTIONAL_LOCKS"] == "0" and "HOME" in env


def test_path_ampliado_encuentra_homebrew(monkeypatch, tmp_path):
    b = tmp_path / "bin"
    b.mkdir()
    (b / "gh").write_text("#!/bin/sh\n")
    (b / "gh").chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path / "sistema"))               # como desde el Finder: sin las carpetas de Homebrew (ni un `gh` del equipo)
    from app.core import paths
    monkeypatch.setattr(paths, "_UNIX_DIRS", (str(b),))                 # CORE-01: la lista vive en core/paths.py
    assert cr.which("gh") == str(b / "gh")


def test_todos_los_perfiles_declaran_credenciales():
    for f in cli_policy.PROFILES_DIR.glob("*.yaml"):
        p = cli_policy.load_profile(f.stem)
        assert "creds" in p, f.stem


@pytest.mark.skipif(not BWRAP, reason="bubblewrap no disponible")
def test_bwrap_real(monkeypatch, tmp_path):
    sb._reset_cache()
    assert asyncio.run(cr.selftest())["ok"] is True
    assert asyncio.run(cr.run("git push"))["status"] == "deny"
    assert asyncio.run(cr.run("git log; rm -rf /"))["status"] == "deny"
    r = asyncio.run(cr.run("git log --oneline -1", cwd=Path(__file__).resolve().parent.parent))
    assert r["status"] == "allow" and isinstance(r["code"], int)


def test_permisos_del_agente_usan_el_mismo_motor(monkeypatch):
    from app.agent import permissions
    monkeypatch.setattr(cr, "available", lambda: True)
    monkeypatch.setattr(cr, "kind", lambda: "bwrap")
    assert cr.decide("git status")[0] == "allow"
    assert cr.decide("git push")[0] == "deny"
    assert cr.decide("git commit -m x")[0] in ("ask", "deny")
    assert "cli_runner.decide" in Path(permissions.__file__).read_text(encoding="utf-8")


def test_endpoint_cli(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    from fastapi.testclient import TestClient
    from app import create_app
    with TestClient(create_app()) as c:
        d = c.get("/api/mcp/cli").json()
        assert d["execution"] in ("enabled", "disabled") and {"creds", "path", "network"} <= set(d["profiles"][0])
        assert c.post("/api/mcp/cli/run", json={"command": ""}).status_code == 400
        assert c.post("/api/mcp/cli/run", json={"command": "git push"}).status_code in (403, 503)
