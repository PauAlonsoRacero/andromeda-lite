"""F26 (release.yml) y F83 (Ollama fijado con hash)."""
import hashlib
import importlib.util
import io
import json
import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
REL = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
WF = yaml.safe_load(REL)


def _fetch_mod():
    spec = importlib.util.spec_from_file_location("fetch_redist", ROOT / "scripts" / "fetch_redist.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


# ── F26 ──────────────────────────────────────────────────────────────────────
def test_f26_no_hay_npm_install_en_release():
    assert "npm install" not in REL
    assert REL.count("npm ci") >= 3


def test_f26_pip_usa_el_lock_con_hashes():
    for linea in REL.splitlines():
        if "pip install" in linea and "requirements" in linea:
            assert "--require-hashes" in linea and "backend/locks/" in linea, linea
    assert (ROOT / "backend" / "locks" / "desktop-windows.txt").exists()


def test_f26_el_lock_fija_las_dependencias_directas():
    lineas = [l.strip() for l in (ROOT / "backend" / "requirements.txt").read_text(encoding="utf-8").splitlines() if l.strip() and not l.strip().startswith("#")]
    for so in ("linux", "windows"):          # lo marcado `sys_platform == "win32"` solo va en el lock de Windows, y allí es obligatorio
        lock = (ROOT / "backend" / "locks" / f"server-{so}.txt").read_text(encoding="utf-8").lower().replace("_", "-")
        directas = [re.split(r"[<>=!~\s\[]", l, maxsplit=1)[0].lower().replace("_", "-") for l in lineas
                    if so == "windows" or 'sys_platform == "win32"' not in l]
        faltan = [d for d in directas if f"{d}==" not in lock]
        assert directas and not faltan, (so, faltan)


def test_f26_las_compilaciones_dependen_de_los_tests():
    jobs = WF["jobs"]
    assert "test" in jobs
    for j in ("build-windows", "build-macos", "publish"):
        assert "test" in jobs[j]["needs"], j
    pasos = " ".join(str(s.get("run", "")) for s in jobs["test"]["steps"])
    assert "pytest" in pasos and "npm test" in pasos


def test_f26_comprueba_que_la_etiqueta_coincide_con_VERSION():
    assert "VERSION" in REL and "no coincide con VERSION" in REL


def test_f26_publica_sha256sums():
    assert "SHA256SUMS" in REL and "sha256sum" in REL


# ── F83 ──────────────────────────────────────────────────────────────────────
def test_f83_ollama_ya_no_se_descarga_de_la_ultima_version():
    assert "ollama.com/download/OllamaSetup.exe" not in REL
    lock = json.loads((ROOT / "packaging" / "ollama.lock.json").read_text(encoding="utf-8"))
    assert re.fullmatch(r"\d+\.\d+\.\d+", lock["version"])
    assert lock["version"] in lock["windows"]["url"]          # URL con versión, no «latest»
    assert "fetch_redist.py" in REL


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _lock(tmp_path, sha):
    p = tmp_path / "lock.json"
    p.write_text(json.dumps({"version": "9.9.9", "windows": {
        "url": "https://ejemplo.invalid/X.exe", "filename": "X.exe", "sha256": sha}}))
    return p


def test_f83_hash_correcto_deja_el_archivo(tmp_path):
    datos = b"instalador-de-prueba"
    m = _fetch_mod()
    out = m.fetch(_lock(tmp_path, hashlib.sha256(datos).hexdigest()), "windows", tmp_path / "r",
                  opener=lambda url, timeout: _Resp(datos))
    assert out.read_bytes() == datos


def test_f83_hash_incorrecto_falla_y_borra(tmp_path):
    m = _fetch_mod()
    with pytest.raises(SystemExit):
        m.fetch(_lock(tmp_path, "0" * 64), "windows", tmp_path / "r",
                opener=lambda url, timeout: _Resp(b"manipulado"))
    assert not (tmp_path / "r" / "X.exe").exists()


def test_f83_sin_hash_en_el_lock_no_descarga_nada(tmp_path):
    m = _fetch_mod()
    llamadas = []
    with pytest.raises(SystemExit):
        m.fetch(_lock(tmp_path, ""), "windows", tmp_path / "r",
                opener=lambda url, timeout: llamadas.append(url) or _Resp(b""))
    assert llamadas == []
