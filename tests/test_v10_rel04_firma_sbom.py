"""REL-04 (Plan Maestro v10): estado de firma, verificación automática de lo publicado, SBOM y flujo de release.
Lo que NO se puede probar aquí: la firma/notarización real de macOS, la firma de Windows (signtool), el paso `spctl`, ni nada en un runner de GitHub."""
import base64
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "backend"))
import release_artifacts as ra  # noqa: E402

TXT = (ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8")
WF = yaml.safe_load(TXT)


def _paso(job, parte):
    for st in WF["jobs"][job]["steps"]:
        if parte in st.get("name", ""):
            return st
    raise AssertionError(parte)


def _carpeta(tmp_path, firmado=("signed", "unsigned")):
    d = tmp_path / "rf"
    d.mkdir()
    (d / "Andromeda-Setup.exe").write_bytes(b"exe")
    (d / "Andromeda-macos.zip").write_bytes(b"zip")
    (d / "a.cdx.json").write_text(json.dumps({"bomFormat": "CycloneDX", "components": [{"name": "x"}]}), encoding="utf-8")
    (d / "release-status.json").write_text(json.dumps({"signing": {"windows": firmado[0], "macos": firmado[1], "linux": "unsigned"}}), encoding="utf-8")
    sumas = "".join(f"{hashlib.sha256(f.read_bytes()).hexdigest()}  {f.name}\n" for f in sorted(d.iterdir()))
    (d / "SHA256SUMS").write_text(sumas, encoding="utf-8")
    return d


def _clave(tmp_path, monkeypatch):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from app.core import update_verify as uv
    k = Ed25519PrivateKey.generate()
    pub = base64.b64encode(k.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode()
    kf = tmp_path / "keys.json"
    kf.write_text(json.dumps({"keys": [pub]}), encoding="utf-8")
    monkeypatch.setattr(uv, "KEYS_FILE", kf)
    return k


def test_estado_solo_es_signed_si_el_archivo_dice_signed(tmp_path):
    (tmp_path / "w.txt").write_text("signed\n")
    (tmp_path / "m.txt").write_text("signed but not really\n")
    e = ra.construir_estado(str(tmp_path / "w.txt"), str(tmp_path / "m.txt"))
    assert e["signing"] == {"windows": "signed", "macos": "unsigned", "linux": "unsigned"}
    assert ra.construir_estado(None, str(tmp_path / "no-existe"))["signing"]["windows"] == "unsigned"


def test_status_por_linea_de_ordenes(tmp_path):
    (tmp_path / "w.txt").write_text("signed")
    out = tmp_path / "s.json"
    assert ra.main(["status", "--windows", str(tmp_path / "w.txt"), "--out", str(out)]) == 0
    assert json.loads(out.read_text())["signing"]["windows"] == "signed"


def test_carpeta_correcta_verifica(tmp_path):
    assert ra.verificar(_carpeta(tmp_path)) == []


def test_archivo_manipulado_falla(tmp_path):
    d = _carpeta(tmp_path)
    (d / "Andromeda-Setup.exe").write_bytes(b"manipulado")
    assert any("no coincide" in f for f in ra.verificar(d))


def test_archivo_sin_hash_y_hash_sin_archivo_fallan(tmp_path):
    d = _carpeta(tmp_path)
    (d / "extra.bin").write_bytes(b"x")
    (d / "Andromeda-macos.zip").unlink()
    f = ra.verificar(d)
    assert any("extra.bin" in x and "sin hash" in x for x in f) and any("Andromeda-macos.zip" in x and "no está" in x for x in f)


@pytest.mark.parametrize("quitar,msg", [("SHA256SUMS", "falta SHA256SUMS"), ("release-status.json", "release-status.json"), ("a.cdx.json", "SBOM")])
def test_falta_de_piezas_obligatorias(tmp_path, quitar, msg):
    d = _carpeta(tmp_path)
    (d / quitar).unlink()
    assert any(msg in x for x in ra.verificar(d))


def test_sbom_vacio_o_de_otro_formato_falla(tmp_path):
    d = _carpeta(tmp_path)
    (d / "a.cdx.json").write_text(json.dumps({"bomFormat": "SPDX", "components": []}), encoding="utf-8")
    assert any("CycloneDX" in x for x in ra.verificar(d))


def test_estado_de_firma_invalido_falla(tmp_path):
    d = _carpeta(tmp_path)
    (d / "release-status.json").write_text(json.dumps({"signing": {"windows": "yes", "macos": "signed"}}), encoding="utf-8")
    assert any("signing" in x for x in ra.verificar(d))


def test_firma_valida_manipulada_y_exigida(tmp_path, monkeypatch):
    k = _clave(tmp_path, monkeypatch)
    d = _carpeta(tmp_path)
    assert ra.verificar(d, require_signature=True) == ["falta SHA256SUMS.sig y se exige firma"]
    (d / "SHA256SUMS.sig").write_text(base64.b64encode(k.sign((d / "SHA256SUMS").read_bytes())).decode(), encoding="ascii")
    assert ra.verificar(d, require_signature=True) == []
    (d / "SHA256SUMS").write_text((d / "SHA256SUMS").read_text() + f"{'0' * 64}  otra\n")           # sumas cambiadas tras firmar
    assert any("firma de SHA256SUMS no verifica" in x for x in ra.verificar(d))


def test_firma_de_otra_clave_falla(tmp_path, monkeypatch):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    _clave(tmp_path, monkeypatch)
    d = _carpeta(tmp_path)
    (d / "SHA256SUMS.sig").write_text(base64.b64encode(Ed25519PrivateKey.generate().sign((d / "SHA256SUMS").read_bytes())).decode(), encoding="ascii")
    assert any("no verifica" in x for x in ra.verificar(d))


def test_verify_sale_con_1_si_hay_problemas(tmp_path):
    d = _carpeta(tmp_path)
    assert ra.main(["verify", str(d)]) == 0
    (d / "Andromeda-Setup.exe").write_bytes(b"otro")
    assert ra.main(["verify", str(d)]) == 1


def test_flujo_sbom_status_sumas_firma_verificacion_y_puerta_en_orden():
    nombres = [s.get("name", "") for s in WF["jobs"]["publish"]["steps"]]
    orden = ["SBOM", "release-status.json", "SHA256SUMS", "Firmar SHA256SUMS", "Verificar los artefactos", "Puerta de lanzamiento", "Create GitHub Release"]
    pos = [next(i for i, n in enumerate(nombres) if n.startswith(o)) for o in orden]
    assert pos == sorted(pos), dict(zip(orden, pos, strict=True))
    assert "npm sbom" in _paso("publish", "SBOM")["run"] and "cyclonedx-py" in _paso("publish", "SBOM")["run"]


def test_la_clave_de_firma_solo_viene_de_secretos_y_sin_ella_no_se_firma(tmp_path):
    st = _paso("publish", "Firmar SHA256SUMS")
    assert st["env"] == {"ANDROMEDA_UPDATE_SIGNING_KEY": "${{ secrets.ANDROMEDA_UPDATE_SIGNING_KEY }}"}
    (tmp_path / "release-files").mkdir()
    (tmp_path / "release-files/SHA256SUMS").write_text("x")
    (tmp_path / "release-notes.md").write_text("# n\n")
    env = {k: v for k, v in os.environ.items() if k != "ANDROMEDA_UPDATE_SIGNING_KEY"}
    env["ANDROMEDA_UPDATE_SIGNING_KEY"] = ""
    r = subprocess.run(["bash", "-eu", "-c", st["run"]], cwd=tmp_path, env=env, capture_output=True, text=True)
    assert r.returncode == 0 and not (tmp_path / "release-files/SHA256SUMS.sig").exists()
    assert "NO está firmado" in r.stdout and "SHA256SUMS no está firmado" in (tmp_path / "release-notes.md").read_text()


def test_macos_comprueba_con_gatekeeper_despues_de_notarizar():
    run = _paso("build-macos", "Firmar y notarizar")["run"]
    assert run.index("stapler validate") < run.index("spctl --assess")


def test_las_acciones_nuevas_estan_fijadas_por_sha():
    usos = re.findall(r"uses:\s*(\S+)", TXT)
    assert usos and all(re.search(r"@[0-9a-f]{40}$", u) for u in usos), [u for u in usos if not re.search(r"@[0-9a-f]{40}$", u)]


def test_la_clave_privada_no_esta_en_el_repo():
    assert not re.search(r"(?i)private.?key\s*[:=]\s*['\"][A-Za-z0-9+/=]{40,}", TXT)
    claves = json.loads((ROOT / "backend/app/core/update_keys.json").read_text())["keys"]
    assert all(len(base64.b64decode(k)) == 32 for k in claves), "solo claves PÚBLICAS Ed25519 de 32 bytes"
