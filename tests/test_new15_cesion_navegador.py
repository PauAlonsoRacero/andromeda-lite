"""NEW-15 — Cesión del navegador al usuario (agente → pausa → control humano → revalidación → agente) sobre el MCP de Playwright.

Aceptación: login/MFA, cambio de origen, formulario modificado después de aprobar, cancelación mientras el humano controla; no
repetir un envío con resultado desconocido; sin motor de automatización nuevo (solo se decide si las llamadas MCP pasan).
Sin navegador real: estados de página simulados y texto de `browser_snapshot` de ejemplo.
"""
import pytest

from app.browser import handoff as H

PAGO = {"url": "https://banco.es/transferir", "tab": "Transferir", "form": ["textbox:IBAN", "spinbutton:Importe", "textbox:Clave"],
        "recipient": ["ES9121000418450200051332"], "amount": ["120 €"]}


@pytest.fixture
def ho():
    return H.Handoff()


def test_login_mfa_y_vuelta_sin_cambios(ho):
    login = {"url": "https://cuenta.es/login", "tab": "Entrar", "form": ["textbox:Usuario", "textbox:Contraseña"]}
    ho.pause(login, "inicio de sesión con MFA")
    assert ho.gate("browser_click", {"ref": "e1"}) is not None             # en pausa el agente no toca el navegador
    ho.take()
    assert "persona" in ho.gate("browser_navigate", {"url": "https://x.es"})
    ho.release(login)
    assert ho.snapshot()["changes"] == [] and ho.gate("browser_snapshot", {}) is not None
    gen = ho.generation
    ho.resume()
    assert ho.state == "agent" and ho.generation == gen + 1 and ho.gate("browser_snapshot", {}) is None


def test_cambio_de_origen_exige_confirmar(ho):
    ho.pause(PAGO)
    ho.take()
    ho.release({**PAGO, "url": "https://banco-falso.com/transferir"})
    assert ho.snapshot()["changes"] == ["origin"]
    with pytest.raises(H.HandoffError) as e:
        ho.resume()
    assert e.value.key == "err.handoff_changes_unconfirmed" and ho.state == "revalidating"
    ho.resume(confirm_changes=True)
    assert ho.state == "agent"


def test_formulario_modificado_tras_aprobar_invalida_la_aprobacion(ho, monkeypatch):
    """La aprobación pendiente de una llamada del navegador lleva la generación en su contexto: tras la cesión no coincide."""
    from app.mcp.executor import approval_context
    monkeypatch.setattr(H, "HANDOFF", ho)
    antes = approval_context("playwright", None)
    assert antes["handoff"] == ho.approval_tag()
    assert "handoff" not in approval_context("github", None)
    ho.pause(PAGO)
    ho.take()
    ho.release({**PAGO, "recipient": ["ES7620770024003102575766"], "amount": ["1200 €"]})
    assert set(ho.snapshot()["changes"]) == {"recipient", "amount"}
    ho.resume(confirm_changes=True)
    assert approval_context("playwright", None) != antes                   # la aprobación vieja ya no vale (perm.expired)
    # también cambia la huella si se añade un campo al formulario
    assert H.fingerprint({**PAGO, "form": PAGO["form"] + ["textbox:Concepto"]})["form"] != H.fingerprint(PAGO)["form"]


def test_huella_sin_credenciales():
    fp = H.fingerprint({**PAGO, "form": ["textbox:Usuario", "textbox:Password"]})
    assert fp["form"] == H.fingerprint({**PAGO, "form": ["textbox:Usuario"]})["form"]   # el campo de contraseña no entra
    snap = ('- Page URL: https://tienda.es/pago\n- Page Title: Pago\n- textbox "Email" [ref=e1]: ana@tienda.es\n'
            '- textbox "Contraseña" [ref=e2]\n- spinbutton "Importe" [ref=e3]: 49,90 €\n')
    p = H.page_from_snapshot(snap)
    assert p["url"] == "https://tienda.es/pago" and "textbox:Contraseña" not in p["form"]
    assert p["recipient"] == ["ana@tienda.es"] and p["amount"] == ["49,90 €"]


def test_cancelar_mientras_controla_la_persona(ho):
    ho.pause(PAGO)
    ho.take()
    ho.record("browser_click", {"ref": "e9"}, ok=True)                      # efecto ya realizado: queda listado
    g = ho.generation
    ho.cancel()
    s = ho.snapshot()
    assert s["state"] == "cancelled" and s["generation"] == g + 1 and s["actions"][0]["outcome"] == "ok"
    assert "cancel" in ho.gate("browser_click", {"ref": "e1"})
    with pytest.raises(H.HandoffError):
        ho.resume()
    ho.reset()
    assert ho.gate("browser_snapshot", {}) is None


def test_resultado_desconocido_no_se_repite(ho):
    args = {"ref": "e5", "element": "Enviar"}
    assert ho.record("browser_click", args, ok=False, error="Timeout 5000ms exceeded") == "unknown"
    assert "DESCONOCIDO" in ho.gate("browser_click", args)
    assert ho.gate("browser_click", {"ref": "e6"}) is None                  # otra acción sí
    assert ho.gate("browser_snapshot", {}) is None                          # comprobar el estado sí
    assert ho.record("browser_click", {"ref": "e7"}, ok=False, error="element not found") == "error"
    assert ho.gate("browser_click", {"ref": "e7"}) is None                  # un error conocido se puede reintentar
    d = ho.snapshot()["actions"][0]["digest"]
    assert ho.clear_unknown(d) and ho.gate("browser_click", args) is None


def test_estados_invalidos(ho):
    with pytest.raises(H.HandoffError):
        ho.take()
    with pytest.raises(H.HandoffError):
        ho.release({})


def test_rutas_http_de_cesion(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from app import create_app
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(H, "HANDOFF", H.Handoff())
    with TestClient(create_app()) as c:
        assert c.get("/api/browser/handoff").json()["state"] == "agent"
        assert c.post("/api/browser/handoff/pause", json={"reason": "MFA", "page": PAGO}).json()["state"] == "paused"
        assert c.post("/api/browser/handoff/take").json()["state"] == "human"
        r = c.post("/api/browser/handoff/release", json={"page": {**PAGO, "url": "https://otro.es/"}}).json()
        assert r["state"] == "revalidating" and r["changes"] == ["origin"]
        assert c.post("/api/browser/handoff/resume").json()["error_key"] == "err.handoff_changes_unconfirmed"
        assert c.post("/api/browser/handoff/resume", json={"confirm_changes": True}).json()["state"] == "agent"
        assert c.post("/api/browser/handoff/cancel").status_code == 409
        assert c.post("/api/browser/handoff/reset").json()["state"] == "agent"
        assert c.post("/api/browser/handoff/clear-unknown", json={"digest": "x"}).json()["cleared"] is False
        assert c.post("/api/browser/handoff/nada").status_code == 404
