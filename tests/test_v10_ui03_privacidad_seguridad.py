"""UI-03 — Privacidad y Seguridad en una sección con dos vistas; ajustes ampliados (reglas, dominios, carpetas de confianza,
historial de aprobaciones, aislamiento y red); cambios persistentes confirmados."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FE = ROOT / "frontend/src"


def test_reglas_del_motor_por_modo(shared_client):
    r = shared_client.get("/api/security/rules")
    assert r.status_code == 200
    d = r.json()
    assert d["modes"] == ["ask", "accept_edits", "auto", "plan"] and d["mode"] in d["modes"]
    assert len(d["rows"]) > 20 and all({"tool", "risk", "ask", "accept_edits", "auto", "plan"} <= set(x) for x in d["rows"])


def test_carpetas_de_confianza_y_revocar_con_confirmacion(shared_client, tmp_path):
    from app.agent.permissions import TrustStore
    from app.routes.security import _data_dir
    carpeta = tmp_path / "proyecto-de-confianza"
    carpeta.mkdir()
    TrustStore(_data_dir() / "trust.json").trust(carpeta)
    fs = shared_client.get("/api/security/trust").json()["folders"]
    fid = next(f["id"] for f in fs if f["id"].endswith("proyecto-de-confianza"))
    assert shared_client.post("/api/security/trust/revoke", json={"id": fid}).status_code == 400        # sin confirmar
    r = shared_client.post("/api/security/trust/revoke", json={"id": fid, "confirm": "REVOKE"})
    assert r.status_code == 200 and r.json()["revoked"] is True
    assert all(f["id"] != fid for f in shared_client.get("/api/security/trust").json()["folders"])


def test_historial_de_aprobaciones_solo_metadatos(shared_client):
    from app.observability.audit_chain import AuditChain
    from app.routes.security import _data_dir
    AuditChain(_data_dir()).append({"type": "approval", "session": "s", "name": "write_file", "decision": "allow", "reason": ""})
    AuditChain(_data_dir()).append({"type": "otro", "name": "x"})
    items = shared_client.get("/api/security/approvals?limit=5").json()["items"]
    assert items and items[0]["tool"] == "write_file" and items[0]["decision"] == "allow"
    assert all(i["type"] in ("approval", "policy_denied") for i in items)
    assert set(items[0]) == {"ts", "type", "tool", "decision", "reason"}


def test_una_seccion_dos_vistas_sin_select_nativo_ni_estilos_en_linea():
    panel = (FE / "components/SettingsPanel.jsx").read_text(encoding="utf-8")
    assert "{ id: 'security'," not in panel                                  # ya no es una entrada aparte del menú
    priv = (FE / "components/PrivacySettings.jsx").read_text(encoding="utf-8")
    assert 'class="seg pv-views"' in priv and "pv.view_privacy" in priv and "pv.view_security" in priv
    sec = (FE / "components/SecuritySettings.jsx").read_text(encoding="utf-8")
    for f in (priv, sec):
        assert "<select" not in f and "style=" not in f
    for k in ("/api/security/rules", "/api/security/trust", "/api/security/approvals", "/api/sandbox/state", "/api/network/status",
              "allowed_domains"):
        assert k in sec, k
    assert "sec.confirm_apply" in sec and "confirm: 'REVOKE'" in sec            # todo cambio persistente confirma


def test_ruta_antigua_security_lleva_a_la_vista_seguridad():
    panel = (FE / "components/SettingsPanel.jsx").read_text(encoding="utf-8")
    assert "section()==='security'" in panel and "view=\"security\"" in panel


def test_inventario_declara_las_rutas_nuevas():
    inv = json.loads((ROOT / "tests/manifests/inventario.json").read_text(encoding="utf-8"))["rutas_http"]
    for r in ("GET /api/security/rules", "GET /api/security/trust", "POST /api/security/trust/revoke", "GET /api/security/approvals"):
        assert r in inv, r
