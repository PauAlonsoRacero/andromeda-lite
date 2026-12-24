"""REL-05 — actualizaciones coherentes: repositorio canónico, autoría por firma (no solo hash), notas saneadas y fallos sin ruido.
Se simulan releases FIRMADAS y MANIPULADAS con una clave de prueba (la clave real de producción no existe aún: ver docs/dev/rel04-firma-sbom.md)."""
import base64
import hashlib
import json
import logging
import subprocess
import sys
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app import create_app
from app.core import update_verify as uv
from app.routes import updates as up

ROOT = Path(__file__).resolve().parent.parent
REPO = up.CANONICAL_REPO
D = f"https://github.com/{REPO}/releases/download/v9.9.9/"
EXE = b"instalador-windows"
STATUS = json.dumps({"tag": "v9.9.9", "signing": {"windows": "unsigned", "macos": "signed", "linux": "unsigned"}}).encode()


def _par():
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    k = Ed25519PrivateKey.generate()
    return k, base64.b64encode(k.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode()


def _sums(status: bytes = STATUS) -> bytes:
    return (f"{hashlib.sha256(EXE).hexdigest()}  Andromeda-Setup-win.exe\n{hashlib.sha256(b'x').hexdigest()}  Andromeda-macos.zip\n"
            f"{hashlib.sha256(b'y').hexdigest()}  Andromeda-linux.AppImage\n{hashlib.sha256(status).hexdigest()}  release-status.json\n").encode()


def _release(extra=(), html_url=None, body="Notas", with_sig=True, with_status=True):
    names = ["Andromeda-Setup-win.exe", "Andromeda-macos.zip", "Andromeda-linux.AppImage", "SHA256SUMS"] + (["SHA256SUMS.sig"] if with_sig else []) + (["release-status.json"] if with_status else [])
    return {"tag_name": "v9.9.9", "html_url": html_url or f"https://github.com/{REPO}/releases/tag/v9.9.9", "body": body,
            "assets": [{"name": n, "size": 1, "browser_download_url": D + n} for n in names] + list(extra)}


@pytest.fixture
def check(tmp_path, monkeypatch):
    """check(release, files, platform='win32', keys=[...]) → JSON de /api/updates/check con GitHub simulado."""
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "d"))
    real = httpx.AsyncClient

    def run(rel, files, platform="win32", keys=(), fail=False):
        kf = tmp_path / "keys.json"
        kf.write_text(json.dumps({"keys": list(keys)}), encoding="utf-8")
        monkeypatch.setattr(uv, "KEYS_FILE", kf)
        monkeypatch.setattr(up.sys, "platform", platform)

        def handler(req):
            if fail:
                raise httpx.ConnectError("sin red")
            if req.url.path.endswith("/releases/latest"):
                return httpx.Response(200, json=rel)
            nombre = req.url.path.rsplit("/", 1)[-1]
            return httpx.Response(200, content=files[nombre]) if nombre in files else httpx.Response(404)
        monkeypatch.setattr(up.httpx, "AsyncClient", lambda *a, **k: real(*a, transport=httpx.MockTransport(handler), **{x: y for x, y in k.items() if x != "transport"}))
        with TestClient(create_app()) as c:
            return c.get("/api/updates/check").json()
    return run


# ── 1) Repositorio ──
def test_el_repositorio_por_defecto_es_el_canonico(monkeypatch):
    monkeypatch.delenv("ANDROMEDA_GITHUB_REPO", raising=False)
    assert up.repo() == up.CANONICAL_REPO == "PauAlonsoRacero/andromeda-lite"


def test_otro_repositorio_solo_en_desarrollo(monkeypatch):
    monkeypatch.setenv("ANDROMEDA_GITHUB_REPO", "otro/fork")
    monkeypatch.setenv("ANDROMEDA_ENVIRONMENT", "production")
    assert up.repo() == up.CANONICAL_REPO
    monkeypatch.setenv("ANDROMEDA_ENVIRONMENT", "test")
    assert up.repo() == up.CANONICAL_REPO
    monkeypatch.setenv("ANDROMEDA_ENVIRONMENT", "development")
    assert up.repo() == "otro/fork"
    monkeypatch.setenv("ANDROMEDA_GITHUB_REPO", "no es un repo; rm -rf")
    assert up.repo() == up.CANONICAL_REPO


def test_el_mismo_repositorio_en_los_demas_sitios():
    """El repositorio canónico es el mismo en el actualizador y en los manifiestos de los canales (winget/Scoop/Homebrew)."""
    txt = (ROOT / "scripts/gen_channel_manifests.py").read_text(encoding="utf-8")
    assert f'REPO = "{up.CANONICAL_REPO}"' in txt


# ── 2) Firma: release simulada FIRMADA y MANIPULADA ──
def test_release_firmada_marca_hashes_de_confianza_y_estado_de_firma(check):
    k, pub = _par()
    sums = _sums()
    files = {"SHA256SUMS": sums, "SHA256SUMS.sig": base64.b64encode(k.sign(sums)), "release-status.json": STATUS}
    r = check(_release(), files, "win32", [pub])
    assert r["authenticity"] == "verified" and r["install"] == "manual"
    assert r["installers"][0]["name"] == "Andromeda-Setup-win.exe" and r["installers"][0]["hash_trusted"] is True
    assert r["signing"] == "unsigned" and "no está firmada" not in r["manual_steps"] and "SmartScreen" in r["manual_steps"]
    mac = check(_release(), files, "darwin", [pub])
    assert mac["signing"] == "signed" and "firmado" in mac["manual_steps"]


def test_release_manipulada_no_ofrece_descargas(check):
    k, pub = _par()
    sums = _sums()
    firma = base64.b64encode(k.sign(sums))
    manipulada = sums.replace(hashlib.sha256(EXE).hexdigest().encode(), hashlib.sha256(b"malware").hexdigest().encode())
    r = check(_release(), {"SHA256SUMS": manipulada, "SHA256SUMS.sig": firma, "release-status.json": STATUS}, "win32", [pub])
    assert r["update_available"] and r["authenticity"] == "invalid" and r["installers"] == []
    assert all(i.get("hash_trusted") is not True for i in r["installers"])


def test_firma_de_otra_clave_es_invalida(check):
    k, _ = _par()
    _, pub_otra = _par()
    sums = _sums()
    r = check(_release(), {"SHA256SUMS": sums, "SHA256SUMS.sig": base64.b64encode(k.sign(sums)), "release-status.json": STATUS}, "win32", [pub_otra])
    assert r["authenticity"] == "invalid" and r["installers"] == []


def test_firma_con_basura_es_invalida(check):
    _, pub = _par()
    r = check(_release(), {"SHA256SUMS": _sums(), "SHA256SUMS.sig": b"%%%no-base64%%%", "release-status.json": STATUS}, "win32", [pub])
    assert r["authenticity"] == "invalid"


def test_sin_firma_el_hash_es_solo_integridad(check):
    _, pub = _par()
    r = check(_release(with_sig=False), {"SHA256SUMS": _sums(), "release-status.json": STATUS}, "win32", [pub])
    assert r["authenticity"] == "unsigned" and r["installers"][0]["sha256"] and r["installers"][0]["hash_trusted"] is False
    assert r["signing"] == "unknown"


def test_sin_claves_en_la_aplicacion_no_se_puede_comprobar(check):
    k, _ = _par()
    sums = _sums()
    r = check(_release(), {"SHA256SUMS": sums, "SHA256SUMS.sig": base64.b64encode(k.sign(sums)), "release-status.json": STATUS}, "win32", [])
    assert r["authenticity"] == "no_key" and r["installers"][0]["hash_trusted"] is False
    assert r["signing"] == "unknown" and r["manual_steps"].startswith("No se ha podido comprobar")


def test_sin_clave_es_sin_verificar_y_pide_confirmacion(check):
    """Fail-closed: sin clave de confianza la release es «sin verificar» y no se ofrece instalar sin confirmar."""
    k, _ = _par()
    sums = _sums()
    r = check(_release(), {"SHA256SUMS": sums, "SHA256SUMS.sig": base64.b64encode(k.sign(sums)), "release-status.json": STATUS}, "win32", [])
    assert r["verified"] is False and r["unverified"] is True and r["install_requires_confirmation"] is True
    assert all(i["confirm_required"] and not i["hash_trusted"] for i in r["installers"])


def test_tag_firmado_distinto_es_rollback_y_no_ofrece_descargas(check):
    k, pub = _par()
    viejo = json.dumps({"tag": "v1.0.0", "signing": {"windows": "unsigned"}}).encode()      # release vieja firmada bajo un tag nuevo
    sums = _sums(viejo)
    r = check(_release(), {"SHA256SUMS": sums, "SHA256SUMS.sig": base64.b64encode(k.sign(sums)), "release-status.json": viejo}, "win32", [pub])
    assert r["authenticity"] == "invalid" and r["installers"] == [] and r["release_binding"] == "tag_mismatch"


def test_el_estado_de_firma_solo_vale_si_lo_cubre_la_firma(check):
    """Un `release-status.json` cambiado (dice «signed») cuyo hash no está en el SHA256SUMS firmado no se cree."""
    k, pub = _par()
    sums = _sums()
    falso = json.dumps({"signing": {"windows": "signed"}}).encode()
    r = check(_release(), {"SHA256SUMS": sums, "SHA256SUMS.sig": base64.b64encode(k.sign(sums)), "release-status.json": falso}, "win32", [pub])
    assert r["authenticity"] == "unbound" and r["signing"] == "unknown"      # la firma es válida, pero no liga la release a su tag
    assert r["installers"][0]["hash_trusted"] is False and r["unverified"] is True


def test_url_de_otro_sitio_no_se_ofrece(check):
    ajena = _release(html_url="https://evil.example/rel")
    ajena["assets"][0]["browser_download_url"] = "https://evil.example/Andromeda-Setup-win.exe"
    r = check(ajena, {"SHA256SUMS": _sums()}, "win32", [])
    assert r["url"] == f"https://github.com/{REPO}/releases/latest"
    assert all(i["url"] is None for i in r["installers"]) or r["installers"] == []


# ── 3) Notas saneadas ──
def test_notas_sin_html_imagenes_ni_enlaces_peligrosos():
    sucio = ('# Novedades\n<script>alert(1)</script><img src=x onerror=alert(2)>\n![track](https://t.example/p.png)\n'
             '[ver](javascript:alert(3)) y [docs](https://github.com/a/b) y [datos](data:text/html;base64,AAAA)\n'
             'txt‮gnp.exe​ oculto\x07\n\n\n\n\nfin')
    n = uv.sanitize_notes(sucio)
    assert "<" not in n and ">" not in n                       # ninguna etiqueta sobrevive (el texto suelto no ejecuta nada)
    assert "<script" not in n and "onerror" not in n and "track" not in n and "t.example" not in n
    assert "javascript:" not in n and "data:" not in n
    assert "docs (https://github.com/a/b)" in n and "ver" in n
    assert "‮" not in n and "​" not in n and "\x07" not in n
    assert "\n\n\n" not in n and n.startswith("# Novedades")


def test_notas_acotadas_y_texto_vacio():
    assert len(uv.sanitize_notes("a" * 10_000)) == 2000
    assert uv.sanitize_notes(None) == "" and uv.sanitize_notes(123) == "123"


def test_el_endpoint_devuelve_notas_saneadas(check):
    r = check(_release(body="<b>hola</b> ![x](https://t.example/p.png)"), {"SHA256SUMS": _sums()}, "linux", [])
    assert r["notes"] == "hola"


# ── 4) Fallos sin ruido ──
def test_sin_conexion_no_hay_error_ni_ruido(check, caplog):
    caplog.set_level(logging.INFO, logger="andromeda.updates")
    r = check({}, {}, "win32", [], fail=True)
    assert r == {"update_available": False, "current": r["current"], "checked": False, "reason": "unreachable"}
    assert not [x for x in caplog.records if x.name == "andromeda.updates" and x.levelno >= logging.INFO]


def test_sin_actualizacion_no_descarga_firmas(check):
    rel = _release()
    rel["tag_name"] = "v0.0.1"
    r = check(rel, {}, "win32", [])
    assert r["update_available"] is False and "installers" not in r


def test_modo_sin_red_ni_se_intenta(tmp_path, monkeypatch):
    from app.core.netpolicy import policy
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "d"))
    with TestClient(create_app()) as c:
        monkeypatch.setattr(policy, "guard", lambda *a, **k: (_ for _ in ()).throw(__import__("app.core.netpolicy", fromlist=["OfflineError"]).OfflineError("x")))
        r = c.get("/api/updates/check").json()
    assert r["checked"] is False and r["reason"] == "offline"


# ── 5) Herramienta de firma ──
def test_sign_release_firma_y_verifica_y_no_guarda_claves_en_el_repo(tmp_path, monkeypatch):
    fuera = tmp_path / "priv.b64"
    r = subprocess.run([sys.executable, str(ROOT / "scripts/sign_release.py"), "keygen", "--out", str(fuera)], capture_output=True, text=True)
    assert r.returncode == 0 and fuera.stat().st_mode & 0o077 == 0
    pub = r.stdout.strip().splitlines()[-1]
    dentro = subprocess.run([sys.executable, str(ROOT / "scripts/sign_release.py"), "keygen", "--out", str(ROOT / "clave-prueba.b64")], capture_output=True, text=True)
    assert dentro.returncode != 0 and not (ROOT / "clave-prueba.b64").exists()
    sums = tmp_path / "SHA256SUMS"
    sums.write_bytes(_sums())
    env = {"PATH": "/usr/bin:/bin", "ANDROMEDA_UPDATE_SIGNING_KEY": fuera.read_text().strip()}
    assert subprocess.run([sys.executable, str(ROOT / "scripts/sign_release.py"), "sign", str(sums)], env=env, capture_output=True).returncode == 0
    sin_clave = subprocess.run([sys.executable, str(ROOT / "scripts/sign_release.py"), "sign", str(sums)], env={"PATH": "/usr/bin:/bin"}, capture_output=True, text=True)
    assert sin_clave.returncode != 0 and "ANDROMEDA_UPDATE_SIGNING_KEY" in sin_clave.stderr + sin_clave.stdout
    monkeypatch.setattr(uv, "KEYS_FILE", ROOT / "no-existe.json")
    assert uv.verify_sums(sums.read_bytes(), (tmp_path / "SHA256SUMS.sig").read_text(), [base64.b64decode(pub)]) == "verified"
    sums.write_bytes(sums.read_bytes() + b"x")
    assert uv.verify_sums(sums.read_bytes(), (tmp_path / "SHA256SUMS.sig").read_text(), [base64.b64decode(pub)]) == "invalid"


def test_el_archivo_de_claves_publicas_es_valido():
    assert isinstance(json.loads((ROOT / "backend/app/core/update_keys.json").read_text())["keys"], list)
    assert uv.trusted_keys() == [] or all(len(k) == 32 for k in uv.trusted_keys())
