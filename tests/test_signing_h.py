"""Fase H (F82) — la firma es opcional y honesta: sin credenciales NO se firma ni se simula, y las notas lo dicen.
Lo que sí se ejecuta aquí: los guiones de bash de «sin credenciales» y del aviso en las notas. Lo que NO se puede probar
fuera de un runner con certificados: la firma real de Windows, la firma/notarización de macOS y la aceptación de SignPath."""
import os
import re
import subprocess
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
TXT = (ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8")
WF = yaml.safe_load(TXT)


def _step(job, nombre_parcial):
    for st in WF["jobs"][job]["steps"]:
        if nombre_parcial in st.get("name", ""):
            return st
    raise AssertionError(nombre_parcial)


def test_los_pasos_de_firma_existen_y_usan_secretos_no_valores():
    for job, nombre in (("build-windows", "Firmar instalador"), ("build-macos", "Firmar y notarizar")):
        st = _step(job, nombre)
        assert st["env"] and all(v.startswith("${{ secrets.") for v in st["env"].values()), "las credenciales solo vienen de secrets"


def test_sin_credenciales_macos_marca_unsigned_y_no_falla(tmp_path):
    run = _step("build-macos", "Firmar y notarizar")["run"]
    (tmp_path / "dist").mkdir()
    env = {k: v for k, v in os.environ.items() if not k.startswith(("MACOS_", "APPLE_"))}
    env.update({k: "" for k in _step("build-macos", "Firmar y notarizar")["env"]})    # Actions pasa los secretos ausentes como cadena vacía
    r = subprocess.run(["bash", "-eu", "-c", run], cwd=tmp_path, env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert (tmp_path / "dist/signing-macos.txt").read_text().strip() == "unsigned"
    assert "NO está firmada" in r.stdout


def test_las_notas_avisan_de_lo_que_no_esta_firmado(tmp_path):
    run = _step("publish", "Aviso de firma")["run"]
    (tmp_path / "artifacts/andromeda-windows").mkdir(parents=True)
    (tmp_path / "artifacts/andromeda-macos").mkdir(parents=True)
    (tmp_path / "release-notes.md").write_text("# notas\n", encoding="utf-8")
    # Windows firmado, macOS sin marcador → solo avisa de macOS
    (tmp_path / "artifacts/andromeda-windows/signing-windows.txt").write_text("signed\n")
    subprocess.run(["bash", "-eu", "-c", run], cwd=tmp_path, check=True)
    notas = (tmp_path / "release-notes.md").read_text(encoding="utf-8")
    assert "macOS no está firmada" in notas and "Windows no está firmado" not in notas
    # ninguno firmado → avisa de los dos
    (tmp_path / "artifacts/andromeda-windows/signing-windows.txt").write_text("unsigned\n")
    (tmp_path / "release-notes.md").write_text("# notas\n", encoding="utf-8")
    subprocess.run(["bash", "-eu", "-c", run], cwd=tmp_path, check=True)
    notas = (tmp_path / "release-notes.md").read_text(encoding="utf-8")
    assert "macOS no está firmada" in notas and "Windows no está firmado" in notas
    # los dos firmados → sin avisos
    for o, f in (("windows", "signing-windows.txt"), ("macos", "signing-macos.txt")):
        (tmp_path / f"artifacts/andromeda-{o}/{f}").write_text("signed\n")
    (tmp_path / "release-notes.md").write_text("# notas\n", encoding="utf-8")
    subprocess.run(["bash", "-eu", "-c", run], cwd=tmp_path, check=True)
    assert "no está firmad" not in (tmp_path / "release-notes.md").read_text(encoding="utf-8")


def test_windows_sin_certificado_no_firma_y_lo_marca():
    run = _step("build-windows", "Firmar instalador")["run"]
    assert re.search(r"if \(-not \$env:WIN_CERT_PFX_BASE64\)", run) and "unsigned" in run and "exit 0" in run
    assert "signtool" in run and "/fd SHA256" in run and "verify /pa" in run, "tras firmar se verifica la firma"


def test_macos_firma_anidados_primero_y_notariza_con_stapler():
    run = _step("build-macos", "Firmar y notarizar")["run"]
    assert run.index("*.dylib") < run.index("codesign --force --options runtime --timestamp --entitlements")
    assert "notarytool submit" in run and "--wait" in run and "stapler staple" in run
    assert (ROOT / "packaging/macos.entitlements").exists()


def test_no_hay_secretos_escritos_en_el_flujo():
    assert not re.search(r"(?i)(password|token)\s*[:=]\s*['\"][^$'\"\s]{6,}", TXT)
