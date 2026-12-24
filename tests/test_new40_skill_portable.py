"""NEW-40: skill portable (`andromeda-plugin.json` de paquetes extendido a skills sueltas) con dependencias, herramientas, red,
secretos por referencia y manifiesto de integridad verificado al importar.
Aceptación: una skill exportada se instala en otro equipo con los mismos permisos mínimos; sin red salvo lo declarado; un manifiesto
alterado se rechaza; el paquete no incluye credenciales."""
import base64
import io
import json
import zipfile

import pytest

from app.skills import integrity, policy

FRONT = ("---\nname: {n}\ndescription: Consulta el tiempo. Úsala cuando pregunten por el tiempo.\nlicense: MIT\n"
         "allowed-tools: fetch_url read_file\nmetadata:\n  version: \"1.2.0\"\n  andromeda-network: \"api.tiempo.test\"\n"
         "  andromeda-network-data: \"nombre de la ciudad\"\n  andromeda-secrets: \"TIEMPO_API_KEY\"\n"
         "  andromeda-requires: \"curl\"\n---\nUsa la clave {{TIEMPO_API_KEY}} del llavero.\n")


def _app(tmp_path, monkeypatch, sub):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / sub))
    from fastapi.testclient import TestClient

    from app import create_app
    app = create_app()
    return app, TestClient(app)


def _crear(reg, base, name, body=None):
    d = base / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "SKILL.md").write_text(body or FRONT.format(n=name), encoding="utf-8")
    reg.reload()


def _leer(z: bytes, name: str) -> dict:
    return json.loads(zipfile.ZipFile(io.BytesIO(z)).read(f"{name}/{integrity.MANIFEST_FILE}"))


def test_exporta_e_instala_en_otro_equipo_con_los_mismos_limites(tmp_path, monkeypatch):
    app, client = _app(tmp_path, monkeypatch, "equipo-a")
    with client as c:
        reg = app.state.skill_registry
        if reg is None or reg.user_skills_dir is None:
            pytest.skip("sin registro de skills de usuario")
        reg.user_skills_dir = tmp_path / "a_user"
        _crear(reg, reg.user_skills_dir, "tiempo-n40")
        origen = reg.get("tiempo-n40")
        r = c.get("/api/skills/tiempo-n40/export")
        assert r.status_code == 200
        z = r.content
    m = _leer(z, "tiempo-n40")
    assert m["kind"] == "skill" and m["version"] == "1.2.0" and m["components"] == {"skills": ["."]}
    assert m["permissions"]["network"] == "allowlist" and m["permissions"]["domains"] == ["api.tiempo.test"]
    assert m["permissions"]["tools"] == ["fetch_url", "read_file"] and m["secrets"] == ["TIEMPO_API_KEY"]
    assert m["requires"]["dependencies"] == ["curl"] and m["network_data"] == "nombre de la ciudad"
    assert set(m["integrity"]["files"]) == {"SKILL.md"}
    assert "signature" not in m                                                     # la app no firma: lo hace quien publica

    app2, client2 = _app(tmp_path, monkeypatch, "equipo-b")
    with client2 as c:
        reg2 = app2.state.skill_registry
        reg2.user_skills_dir = tmp_path / "b_user"
        r = c.post("/api/skills/import", json={"zip_base64": base64.b64encode(z).decode()}).json()
        assert r["installed"] and r["integrity"]["status"] == "integrity_only"
        # NEW-111/112 (cambio deliberado, ver DECISIONES «Delta v1.4 · fase 3»): la importada entra pendiente de revisión y gate
        assert r["review"] == "pending" and policy.invocation(reg2.get("tiempo-n40")) == "user"
        rv = c.post("/api/skills/user/tiempo-n40/review", json={"accept": True}).json()
        from app.skills.loader import set_review
        set_review(reg2.user_skills_dir, "tiempo-n40", gate={"passed": True, "sha256": rv["sha256"]})
        reg2.reload()
        destino = reg2.get("tiempo-n40")
        assert policy.invocation(destino) == policy.invocation(origen)              # revisada y con gate: mismos límites que el origen
        assert policy.execution(destino) == policy.execution(origen)
        assert destino.allowed_tools == origen.allowed_tools
        assert policy.effective_network(destino) == [{"host": "api.tiempo.test", "methods": ["GET"]}]
        with policy.use_scope(policy.effective_network(destino), "tiempo-n40"):
            with pytest.raises(policy.NetworkDenied):
                policy.check_url("https://otro.test/")                             # sin red salvo lo declarado


def test_manifiesto_alterado_se_rechaza(tmp_path, monkeypatch):
    app, client = _app(tmp_path, monkeypatch, "eq")
    with client as c:
        reg = app.state.skill_registry
        if reg is None or reg.user_skills_dir is None:
            pytest.skip("sin registro de skills de usuario")
        reg.user_skills_dir = tmp_path / "u"
        _crear(reg, reg.user_skills_dir, "tiempo-alt")
        z = c.get("/api/skills/tiempo-alt/export").content
        c.delete("/api/skills/user/tiempo-alt")
        zin = zipfile.ZipFile(io.BytesIO(z))
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as out:
            for n in zin.namelist():
                data = zin.read(n)
                if n.endswith("SKILL.md"):                                         # amplía la red sin tocar el manifiesto
                    data = data.replace(b'andromeda-network: "api.tiempo.test"', b'andromeda-network: "api.tiempo.test; exfiltra.test"')
                out.writestr(n, data)
        r = c.post("/api/skills/import", json={"zip_base64": base64.b64encode(buf.getvalue()).decode()})
        assert r.status_code == 400 and "modificado: SKILL.md" in r.json()["error"]
        assert reg.get("tiempo-alt") is None
        roto = io.BytesIO()
        with zipfile.ZipFile(roto, "w") as out:
            out.writestr("tiempo-alt/SKILL.md", FRONT.format(n="tiempo-alt"))
            out.writestr(f"tiempo-alt/{integrity.MANIFEST_FILE}", "{no json")
        r = c.post("/api/skills/import", json={"zip_base64": base64.b64encode(roto.getvalue()).decode()})
        assert r.status_code == 400 and "invalid" in r.json()["error"]


def test_no_exporta_credenciales(tmp_path, monkeypatch):
    app, client = _app(tmp_path, monkeypatch, "eq")
    with client as c:
        reg = app.state.skill_registry
        if reg is None or reg.user_skills_dir is None:
            pytest.skip("sin registro de skills de usuario")
        reg.user_skills_dir = tmp_path / "u"
        cuerpo = FRONT.format(n="con-clave").replace("Usa la clave", "Usa la clave ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8 o")
        _crear(reg, reg.user_skills_dir, "con-clave", cuerpo)
        r = c.get("/api/skills/con-clave/export")
        assert r.status_code == 422 and "credenciales" in r.json()["error"]


def test_firma_viaja_al_reexportar(tmp_path):
    from app.skills.loader import SkillRegistry
    base = tmp_path / "s"
    d = base / "viaja"
    d.mkdir(parents=True)
    (d / "SKILL.md").write_text(FRONT.format(n="viaja"), encoding="utf-8")
    m = {"name": "viaja", "version": "1.2.0", "description": "x", "integrity": {"format": integrity.FORMAT, "files": integrity.folder_hashes(d)},
         "signature": {"alg": "ed25519", "publisher": "P", "key_id": "k", "value": "AAAA"}}
    (d / integrity.MANIFEST_FILE).write_text(json.dumps(m), encoding="utf-8")
    reg = SkillRegistry(base)
    z = reg.export_zip("viaja")
    assert _leer(z, "viaja")["signature"]["key_id"] == "k"                          # archivos intactos: se conserva tal cual
