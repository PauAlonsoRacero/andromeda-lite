"""P65: importador seguro — zip-slip, symlinks, YAML peligroso, recursos enormes, licencia ausente, dependencias
faltantes, válida; procedencia con hash y desinstalación reversible."""
import base64
import io
import zipfile

import pytest

from app.skills import importer

BUENA = "---\nname: mi-skill\ndescription: Resume textos. Úsala cuando pidan un resumen.\nlicense: MIT\n---\n1. Lee.\n"


def zipea(archivos: dict, symlink: str | None = None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for n, t in archivos.items():
            z.writestr(n, t)
        if symlink:
            zi = zipfile.ZipInfo(symlink)
            zi.external_attr = 0o120777 << 16
            z.writestr(zi, "/etc/passwd")
    return buf.getvalue()


def test_valida_compatible():
    i = importer.inspect(zipea({"mi-skill/SKILL.md": BUENA}), {"read_file"})
    assert i["classification"]["class"] == "compatible" and len(i["sha256"]) == 64


@pytest.mark.parametrize("arch", [{"../fuera/SKILL.md": BUENA}, {"/abs/SKILL.md": BUENA}, {"mi-skill/../../x.md": "x", "mi-skill/SKILL.md": BUENA}])
def test_zip_slip_bloqueado(arch):
    assert importer.inspect(zipea(arch))["classification"]["class"] == "bloqueado"


def test_symlink_bloqueado():
    assert importer.inspect(zipea({"mi-skill/SKILL.md": BUENA}, symlink="mi-skill/enlace"))["classification"]["class"] == "bloqueado"


def test_yaml_peligroso_no_se_ejecuta():
    malo = "---\nname: !!python/object/apply:os.system ['echo pwned']\ndescription: x\n---\nhola"
    i = importer.inspect(zipea({"mi-skill/SKILL.md": malo}))
    assert i["classification"]["class"] == "bloqueado"


def test_recurso_enorme():
    i = importer.inspect(zipea({"mi-skill/SKILL.md": BUENA, "mi-skill/assets/big.bin": "0" * (6 * 1024 * 1024)}))
    assert i["classification"]["class"] == "bloqueado"


def test_sin_licencia_y_scripts_adaptable():
    sin = BUENA.replace("license: MIT\n", "")
    i = importer.inspect(zipea({"mi-skill/SKILL.md": sin, "mi-skill/scripts/run.py": "print(1)"}), {"read_file"})
    c = i["classification"]
    assert c["class"] == "adaptable" and any("licencia" in r for r in c["reasons"])
    assert any(x["component"] == "scripts" for x in c["components"])


def test_dependencias_faltantes_no_soportado():
    pide = BUENA.replace("license: MIT\n", "license: MIT\nallowed-tools: read_file herramienta_inexistente\n")
    c = importer.inspect(zipea({"mi-skill/SKILL.md": pide}), {"read_file"})["classification"]
    assert c["class"] == "no_soportado" and "herramienta_inexistente" in c["components"][0]["detail"]
    assert "solicitudes" in c["note"]


def test_procedencia(tmp_path):
    importer.record_provenance(tmp_path, "mi-skill", "a" * 64, "https://ejemplo", "compatible")
    assert importer.provenance(tmp_path, "mi-skill")["sha256"] == "a" * 64


def test_api_inspeccion_sin_instalar_y_desinstalacion_reversible(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    from fastapi.testclient import TestClient

    from app import create_app
    app = create_app()
    with TestClient(app) as c:
        reg = app.state.skill_registry
        if reg is None or reg.user_skills_dir is None:
            pytest.skip("sin registro de skills de usuario")
        reg.user_skills_dir = tmp_path / "user_skills"
        z = base64.b64encode(zipea({"mi-skill-p65/SKILL.md": BUENA.replace("mi-skill", "mi-skill-p65")})).decode()
        r = c.post("/api/skills/import", json={"zip_base64": z, "inspect_only": True}).json()
        assert r["installed"] is False and r["preview"]["classification"]["class"] == "compatible"
        assert "mi-skill-p65" not in reg.skills
        r = c.post("/api/skills/import", json={"zip_base64": z, "source": "prueba"}).json()
        assert r["installed"] and r["provenance"]["source"] == "prueba"
        assert c.delete("/api/skills/user/mi-skill-p65").json()["deleted"]
        vers = c.get("/api/skills/user/mi-skill-p65/history").json()["versions"]
        assert vers                                                     # borrar deja instantánea
        r = c.post("/api/skills/user/mi-skill-p65/restore", json={"version": vers[0]["version"]})
        assert r.status_code == 200 and "mi-skill-p65" in reg.skills
