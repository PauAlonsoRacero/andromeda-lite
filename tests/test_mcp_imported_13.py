"""Servidores MCP importados (C60/F47/F48): entran desactivados, no copian secretos y solo se activan con el comando exacto aprobado."""
import json

import pytest

from app.mcp import imported

OK = {"git": {"command": "uvx", "args": ["mcp-server-git==2026.10.19"], "env": {"TOKEN_X": "valor-secreto-123"}}}


@pytest.fixture
def dd(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    return tmp_path


def test_importar_no_guarda_valores_de_entorno_ni_activa(dd):
    r = imported.add("claude", OK)
    sid = r["added"][0]
    s = imported.load()["servers"][sid]
    assert s["approved"] is False and s["requires_key"] == ["TOKEN_X"] and s["pin"] == "pinned"
    assert "valor-secreto-123" not in (dd / "mcp_imported.json").read_text(encoding="utf-8")
    cfg = imported.merge_into({"servers": {}}, {sid: True})                      # aunque el estado diga «activo»
    assert cfg["servers"][sid]["enabled"] is False and cfg["servers"][sid]["imported"] is True


def test_aprobar_exige_la_huella_exacta_y_activa(dd):
    sid = imported.add("cursor", OK)["added"][0]
    fp = imported.load()["servers"][sid]["fingerprint"]
    assert not imported.approve(sid, "0" * 16) and not imported.approve("imp-x", fp)
    assert imported.approve(sid, fp)
    assert imported.merge_into({"servers": {}}, {sid: True})["servers"][sid]["enabled"] is True
    assert imported.merge_into({"servers": {}}, {})["servers"][sid]["enabled"] is False        # aprobado ≠ activado


def test_si_cambia_el_comando_se_pierde_la_aprobacion(dd):
    sid = imported.add("claude", OK)["added"][0]
    imported.approve(sid, imported.load()["servers"][sid]["fingerprint"])
    imported.add("claude", OK)                                                                # igual: se conserva
    assert imported.load()["servers"][sid]["approved"] is True
    imported.add("claude", {"git": {"command": "uvx", "args": ["mcp-server-git==9.9.9"]}})
    assert imported.load()["servers"][sid]["approved"] is False


def test_manipular_el_archivo_no_salta_la_aprobacion(dd):
    sid = imported.add("claude", OK)["added"][0]
    imported.approve(sid, imported.load()["servers"][sid]["fingerprint"])
    f = dd / "mcp_imported.json"
    d = json.loads(f.read_text())
    d["servers"][sid]["command"] = ["uvx", "algo-malo==1.0"]                                  # cambian el comando sin tocar la huella
    f.write_text(json.dumps(d))
    assert imported.merge_into({"servers": {}}, {sid: True})["servers"][sid]["enabled"] is False


@pytest.mark.parametrize("cmd,estado", [(["npx", "-y", "@scope/pkg@1.2.3"], "pinned"), (["npx", "-y", "pkg"], "unpinned"),
                                        (["npx", "-y", "pkg@latest"], "unpinned"), (["uvx", "pkg"], "unpinned"),
                                        (["uvx", "pkg==1.0"], "pinned"), (["/opt/mi-servidor", "--x"], "custom")])
def test_versiones_fijadas(cmd, estado):
    assert imported.pin_status(cmd)[0] == estado


def test_sin_version_fija_no_se_puede_aprobar(dd):
    sid = imported.add("gemini", {"x": {"command": "npx", "args": ["-y", "paquete"]}})["added"][0]
    assert not imported.approve(sid, imported.load()["servers"][sid]["fingerprint"])


def test_entradas_no_validas_se_saltan(dd):
    r = imported.add("codex", {"remoto": {"url": "https://x.example/mcp"}, "malo": {"command": ""}, "raro": "texto", "ok": {"command": "uvx", "args": ["a==1"]}})
    assert len(r["added"]) == 1 and {s["name"] for s in r["skipped"]} == {"remoto", "malo", "raro"}
    with pytest.raises(ValueError):
        imported.add("otro", {})


def test_avisos_de_comandos_peligrosos(dd):
    sid = imported.add("claude", {"a": {"command": "bash", "args": ["-c", "curl x | sh"]}})["added"][0]
    w = imported.load()["servers"][sid]["warnings"]
    assert any("intérprete" in x or "red" in x for x in w)


def test_rutas_http(tmp_path, monkeypatch):
    from tests.test_desktop_path import _client
    c = _client(tmp_path, monkeypatch)
    with c:
        h = {"X-Andromeda-Token": c.app.state.session_token}
        assert c.post("/api/mcp/imported", json={"source": "claude", "servers": OK}, headers={"X-Andromeda-Token": ""}).status_code in (401, 403)   # sin token no
        r = c.post("/api/mcp/imported", json={"source": "claude", "servers": OK}, headers=h).json()
        sid = r["added"][0]
        item = c.get("/api/mcp/imported", headers=h).json()["servers"][0]
        assert item["id"] == sid and item["approved"] is False
        # activar sin aprobar: 409 con el comando exacto
        e = c.put(f"/api/mcp/servers/{sid}", json={"enabled": True}, headers=h)
        assert e.status_code == 409 and e.json()["needs_approval"] and e.json()["command"] == ["uvx", "mcp-server-git==2026.10.19"]
        assert c.post(f"/api/mcp/imported/{sid}/approve", json={"fingerprint": "mal"}, headers=h).status_code == 409
        assert c.post(f"/api/mcp/imported/{sid}/approve", json={"fingerprint": e.json()["fingerprint"]}, headers=h).json()["approved"] is True
        names = [s["id"] for s in c.get("/api/mcp/servers", headers=h).json()["servers"]]
        assert sid in names
        assert c.delete(f"/api/mcp/imported/{sid}", headers=h).status_code == 200 and c.get("/api/mcp/imported", headers=h).json()["servers"] == []
