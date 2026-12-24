"""AND-71 (cableado): ruta humana de aprobación (un solo uso, ligada a ruta+hash) y exportadores reales por el puente de salida."""
import hashlib
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core import credentials as cr
from app.core import paths
from app.core.egress_bridge import EgressBlocked, bridge

SECRETO = "sk-" + "A1b2C3d4E5f6G7h8I9j0"          # sintético


@pytest.fixture()
def env(tmp_path, monkeypatch):
    datos = tmp_path / "datos"
    datos.mkdir()
    monkeypatch.setenv(paths.ENV_VAR, str(datos))
    monkeypatch.delenv("ANDROMEDA_EGRESS", raising=False)
    monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path / "home"))
    ws = tmp_path / "ws"
    ws.mkdir()
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(ws))
    return datos, ws, tmp_path / "home" / "Downloads"


@pytest.fixture()
def client(env):
    from fastapi import FastAPI
    from app.routes import art, egress, files
    app = FastAPI()
    app.include_router(egress.router)
    app.include_router(art.router)
    app.include_router(files.router, prefix="/api/files")
    return TestClient(app)


def _audit(datos: Path) -> str:
    f = datos / "egress_audit.jsonl"
    return f.read_text(encoding="utf-8") if f.exists() else ""


# ── ruta humana de aprobación ───────────────────────────────────────────────
def test_grant_ruta_un_solo_uso_ligado_a_ruta_y_hash(client, env):
    datos, ws, _ = env
    objetivo = ws / "x" / "policies.json"
    objetivo.parent.mkdir()
    data = b'{"a": 1}'
    # sin confirmación o con llamada interna: no se emite
    assert client.post("/api/egress/grant", json={"path": str(objetivo), "content": "x"}).status_code == 400
    assert client.post("/api/egress/grant", json={"path": str(objetivo), "content": "x", "confirm": True},
                       headers={"x-andromeda-internal": "t"}).status_code == 403
    assert client.post("/api/egress/grant", json={"path": "relativa", "confirm": True, "sha256": "0" * 64}).status_code == 400
    assert client.post("/api/egress/grant", json={"path": str(objetivo), "confirm": True, "sha256": "zz"}).status_code == 400
    r = client.post("/api/egress/grant", json={"path": str(objetivo), "content": data.decode(), "confirm": True})
    assert r.status_code == 200 and r.json()["single_use"] is True
    tok = r.json()["token"]
    b = bridge()
    assert b.evaluate(objetivo, data + b" ", approval=tok).action == "ask"        # otro contenido: no sirve (y consume el token)
    tok2 = client.post("/api/egress/grant", json={"path": str(objetivo), "sha256": hashlib.sha256(data).hexdigest(),
                                                  "confirm": True}).json()["token"]
    assert b.evaluate(objetivo, data, approval=tok2).action == "allow"
    assert b.evaluate(objetivo, data, approval=tok2).action == "ask"              # un solo uso
    tok3 = client.post("/api/egress/grant", json={"path": str(objetivo), "content": data.decode(), "confirm": True}).json()["token"]
    assert b.evaluate(ws / "otra" / "policies.json", data, approval=tok3).action == "ask"     # otra ruta
    assert tok not in _audit(datos) and tok2 not in _audit(datos) and '"grant"' in _audit(datos)


def test_grant_no_es_herramienta_del_agente():
    from app.agent import tools
    src = Path(tools.__file__).read_text(encoding="utf-8")
    assert "grant_hash" not in src and "egress_bridge" not in src


# ── files /export ────────────────────────────────────────────────────────────
def test_files_export_normal_igual_que_antes(client, env):
    datos, ws, down = env
    (ws / "informe.md").write_text("# hola", encoding="utf-8")
    r = client.post("/api/files/export", json={"path": "informe.md"})
    assert r.status_code == 200 and r.json()["name"] == "informe.md"
    assert (down / "informe.md").read_text(encoding="utf-8") == "# hola"
    r2 = client.post("/api/files/export", json={"path": "informe.md"})            # no pisa
    assert r2.json()["name"] == "informe (1).md"


def test_files_export_bloquea_secretos_ejecutables_y_tamano(client, env, monkeypatch):
    datos, ws, down = env
    (ws / "notas.txt").write_text(f"clave {SECRETO}", encoding="utf-8")
    (ws / "run.sh").write_text("#!/bin/sh\necho hi\n", encoding="utf-8")
    (ws / "grande.txt").write_bytes(b"a" * 2048)
    r = client.post("/api/files/export", json={"path": "notas.txt"})
    assert r.status_code == 403 and r.json()["error_key"] == "err.files_policy" and SECRETO not in r.text
    assert client.post("/api/files/export", json={"path": "run.sh"}).status_code == 403
    monkeypatch.setenv("ANDROMEDA_EGRESS_MAX_BYTES", "1024")
    r = client.post("/api/files/export", json={"path": "grande.txt"})
    assert r.status_code == 413 and r.json()["error_key"] == "err.body_too_large"
    assert not down.exists() or not list(down.iterdir())
    assert '"deny"' in _audit(datos) and SECRETO not in _audit(datos)
    monkeypatch.setenv("ANDROMEDA_EGRESS", "off")                                  # apagado explícito: como antes
    assert client.post("/api/files/export", json={"path": "notas.txt"}).status_code == 200


def test_files_export_proyecto_es_el_del_contexto(client, env):
    datos, ws, down = env
    (ws / "a.md").write_text("x", encoding="utf-8")
    client.post("/api/files/export", json={"path": "a.md"})
    owners = json.loads((datos / "egress_owners.json").read_text(encoding="utf-8"))
    assert list(owners.values()) == [str(ws)]                                      # sin project_id: la carpeta de trabajo


# ── art export ───────────────────────────────────────────────────────────────
def test_art_export_pasa_por_el_puente(client, env):
    datos, ws, _ = env
    r = client.post("/api/art", json={"type": "docs", "title": "t", "content": {"title": "t", "blocks": [{"type": "paragraph", "text": "hola"}]}})
    assert r.status_code == 200, r.text
    ok = client.get(f"/api/art/{r.json()['id']}/export", params={"fmt": "md", "project_id": "p1"})
    assert ok.status_code == 200 and "X-Content-SHA256" in ok.headers
    assert '"export"' in _audit(datos)                                              # la exportación queda auditada
    r2 = client.post("/api/art", json={"type": "docs", "title": "t", "content": {"title": "t", "blocks": [
        {"type": "paragraph", "text": f"clave {SECRETO}"}]}})
    bad = client.get(f"/api/art/{r2.json()['id']}/export", params={"fmt": "md", "project_id": "p1"})
    assert bad.status_code == 403 and bad.json()["error_key"] == "err.files_policy" and SECRETO not in bad.text


# ── share/package ────────────────────────────────────────────────────────────
def test_share_package_bloquea_credencial_viva_y_ejecutable_y_conserva_lo_normal(env):
    from app.share import package as pkg
    datos, ws, _ = env
    conv = {"title": "t", "project_id": "pj", "messages": [{"role": "user", "content": "hola"}, {"role": "assistant", "content": "ok"}]}
    assert pkg.build(conv, permission="read")[:2] == b"PK"
    assert "<html" in pkg.to_html(conv)
    viva = "tok-viva-" + "Zq9" * 6                       # credencial resuelta en este proceso (el redactor no la conoce)
    cr.remember_live(viva)
    sucio = {**conv, "messages": [{"role": "user", "content": f"el valor es {viva}"}]}
    with pytest.raises(pkg.ShareError, match="política de salida"):
        pkg.build(sucio, permission="read")
    with pytest.raises(pkg.ShareError, match="política de salida"):
        pkg.to_html(sucio)
    # un hallazgo que el usuario CONFIRMÓ a sabiendas en la vista previa no se bloquea (decisión humana), pero queda auditado
    con_clave = {**conv, "messages": [{"role": "user", "content": f"mi clave {SECRETO}"}]}
    assert pkg.build(con_clave, permission="read", confirm_findings=True)[:2] == b"PK"
    assert SECRETO not in _audit(datos) and viva not in _audit(datos) and '"deny"' in _audit(datos)
    (ws / "run.sh").write_text("#!/bin/sh\nid\n", encoding="utf-8")
    with pytest.raises(pkg.ShareError, match="política de salida"):
        pkg.build(conv, permission="read_files", files=["run.sh"], workspace=ws)


def test_share_package_tope_de_tamano(env, monkeypatch):
    from app.share import package as pkg
    monkeypatch.setenv("ANDROMEDA_EGRESS_MAX_BYTES", "200")
    conv = {"title": "t", "messages": [{"role": "user", "content": "x" * 5000}]}
    with pytest.raises(pkg.ShareError, match="política de salida"):
        pkg.build(conv, permission="read")


def test_guard_download_bloquea_via_bridge(env):
    with pytest.raises(EgressBlocked):
        bridge().guard_download("a.md", f"k {SECRETO}".encode(), project="p")
