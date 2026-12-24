"""Fase D2 — F63, F64, F65, F66: dependencias, locks con hashes, CI y Python de empaquetado."""
import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
BE = ROOT / "backend"
LOCKS = BE / "locks"
CI = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))
REL_TXT = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
CI_TXT = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
MAC_TXT = (ROOT / ".github" / "workflows" / "ci-macos.yml").read_text(encoding="utf-8")


def reqs(name):
    return [ln.strip() for ln in (BE / name).read_text(encoding="utf-8").splitlines()
            if ln.strip() and not ln.strip().startswith("#")]


# ── F63 ─────────────────────────────────────────────────────────────────────
def test_f63_ningun_requisito_directo_es_abierto():
    for f in ("requirements.txt", "requirements-desktop.txt", "requirements-dev.txt", "requirements-extras.txt"):
        for ln in reqs(f):
            if ln.startswith("-r "):
                continue
            dep = ln.split(";")[0].split("#")[0].strip()
            assert "~=" in dep, f"{f}: «{dep}» debe llevar rango compatible (~=)"


@pytest.mark.parametrize("env", ["server", "desktop", "dev"])
@pytest.mark.parametrize("plat", ["linux", "macos", "windows"])
def test_f63_hay_lock_con_hashes_por_plataforma(env, plat):
    t = (LOCKS / f"{env}-{plat}.txt").read_text(encoding="utf-8")
    pins = re.findall(r"^[A-Za-z0-9][\w.-]*==\S+", t, re.M)
    assert len(pins) > 30
    assert t.count("--hash=sha256:") >= len(pins)          # cada paquete lleva al menos un hash


def test_f63_el_lock_depende_de_la_plataforma():
    assert "uvloop==" in (LOCKS / "server-linux.txt").read_text(encoding="utf-8")
    assert "uvloop==" not in (LOCKS / "server-windows.txt").read_text(encoding="utf-8")       # no existe en Windows
    assert "pyobjc-core==" in (LOCKS / "desktop-macos.txt").read_text(encoding="utf-8")
    assert "pyobjc-core==" not in (LOCKS / "desktop-windows.txt").read_text(encoding="utf-8")
    assert "pythonnet==" in (LOCKS / "desktop-windows.txt").read_text(encoding="utf-8")


def test_f63_los_workflows_instalan_con_hashes():
    for txt in (CI_TXT, MAC_TXT, REL_TXT):
        for ln in txt.splitlines():
            if re.search(r"pip install .*(-r\s+backend/(requirements|locks))", ln):
                assert "--require-hashes" in ln or "requirements-dev.txt" in ln, ln


def test_f63_los_scripts_de_empaquetado_usan_el_lock():
    for f in ("RUN-WINDOWS.bat", "build_macos_app.command", "packaging/build_windows.ps1", "packaging/build_macos.sh"):
        t = (ROOT / f).read_text(encoding="utf-8")
        assert "locks" in t and "--require-hashes" in t, f
        assert "pywebview>=" not in t


def test_f63_dockerfile_instala_del_lock():
    df = (BE / "Dockerfile").read_text(encoding="utf-8")
    assert "--require-hashes -r locks/server-linux.txt" in df


# ── F64 ─────────────────────────────────────────────────────────────────────
def test_f64_sin_topes_antiguos_de_pytest_y_pyinstaller_fijado():
    for txt in (CI_TXT, MAC_TXT, REL_TXT):
        assert "pytest>=8,<9" not in txt and "pytest-asyncio>=0.23,<0.25" not in txt
    lock = (LOCKS / "desktop-windows.txt").read_text(encoding="utf-8")
    assert re.search(r"^pyinstaller==\d", lock, re.M) and re.search(r"^pywebview==\d", lock, re.M)
    for txt in (CI_TXT, MAC_TXT, REL_TXT):
        for ln in txt.splitlines():
            if "pip install" in ln:
                assert not re.search(r"\bpyinstaller\b(?!.*locks)", ln) or "locks" in ln, ln


def test_f64_matriz_con_python_313_y_314():
    inc = CI["jobs"]["test-backend"]["strategy"]["matrix"]["include"]
    pys = {i["python"] for i in inc}
    assert {"3.13", "3.14"} <= pys
    assert all(i["locked"] for i in inc if i["python"] == "3.13")
    assert not any(i["locked"] for i in inc if i["python"] == "3.14")        # la 3.14 es el aviso temprano, sin lock


# ── F65 ─────────────────────────────────────────────────────────────────────
def test_f65_requisitos_separados_por_entorno():
    server = " ".join(reqs("requirements.txt")).lower()
    for ajeno in ("pywebview", "pyinstaller", "pytest", "pyjwt", "ruff"):
        assert ajeno not in server, ajeno
    # cryptography es núcleo: cifra copias, verifica actualizaciones (Ed25519) y firma skills; no puede faltar.
    assert "keyring" in server and "cryptography" in server
    desktop = " ".join(reqs("requirements-desktop.txt")).lower()
    assert "-r requirements.txt" in desktop and "pywebview" in desktop and "pyinstaller" in desktop
    assert "pyobjc-core" in desktop and 'sys_platform == "darwin"' in desktop and 'sys_platform == "win32"' in desktop
    dev = " ".join(reqs("requirements-dev.txt")).lower()
    assert "pytest" in dev and "pytest-asyncio" in dev and "requirements-extras.txt" in dev
    extras = " ".join(reqs("requirements-extras.txt")).lower()
    assert "pyjwt" in extras


def test_f65_sin_pyjwt_la_licencia_no_valida_y_la_app_arranca(monkeypatch):
    from app.cloud import client
    monkeypatch.setattr(client, "jwt", None)
    assert client.verify_local_license() is None
    assert client.current_plan() == "free"
    from app import create_app
    assert create_app() is not None


def test_f65_uvicorn_standard_se_conserva():
    assert any(ln.startswith("uvicorn[standard]") for ln in reqs("requirements.txt"))


# ── F66 ─────────────────────────────────────────────────────────────────────
def test_f66_python_de_empaquetado_es_313():
    assert re.search(r"python:3\.13(\.\d+)?-slim", (BE / "Dockerfile").read_text(encoding="utf-8"))  # etiqueta exacta permitida (S-07)
    assert "3.12" not in REL_TXT
    for j in ("build-desktop", "lint", "security"):
        txt = yaml.dump(CI["jobs"][j])
        assert "3.12" not in txt, j


# ── cadena de suministro (§4.13) ────────────────────────────────────────────
def test_acciones_de_github_fijadas_por_sha():
    for f in (ROOT / ".github" / "workflows").glob("*.yml"):
        for ln in f.read_text(encoding="utf-8").splitlines():
            m = re.search(r"uses:\s*(\S+)", ln)
            if m and not m.group(1).startswith("./"):
                assert re.search(r"@[0-9a-f]{40}\b", m.group(1)), f"{f.name}: {ln.strip()}"


def test_dependabot_cubre_pip_npm_y_acciones():
    d = yaml.safe_load((ROOT / ".github" / "dependabot.yml").read_text(encoding="utf-8"))
    assert {u["package-ecosystem"] for u in d["updates"]} >= {"pip", "npm", "github-actions", "docker"}


def test_release_genera_sbom_cyclonedx_y_lo_incluye_en_sha256sums():
    assert "cyclonedx-py requirements backend/locks/desktop-" in REL_TXT
    i = REL_TXT.index("SBOM (CycloneDX)")
    assert "sha256sum" in REL_TXT[i:i + 1800] and "cdx.json" in REL_TXT[i:i + 1800]
