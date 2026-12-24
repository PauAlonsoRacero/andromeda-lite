"""NEW-38 — Navegador delegado: perfil dedicado por sitio, permisos leer/actuar, caducidad, cierre de sesión que revoca,
cookies fuera del contexto, y aprobación atada al destino real. Sin navegador real (Playwright MCP no se lanza)."""
import pytest

from app.browser import delegated as D


class Reloj:
    t = 1_000_000.0

    def __call__(self):
        return self.t


@pytest.fixture
def dg(tmp_path):
    return D.Delegated(tmp_path, clock=Reloj())


def test_perfil_dedicado_por_sitio_y_argumentos_de_arranque(dg, tmp_path):
    assert dg.launch_args() == [] and dg.gate("browser_navigate", {"url": "https://x.com"}) is None    # sin sesión: no interviene
    dg.grant("banco.example.com", "read")
    dg.grant("https://tienda.example.com/carrito", "act")
    p1, p2 = dg.profile_dir("https://banco.example.com"), dg.profile_dir("https://tienda.example.com")
    assert p1 != p2 and p1.is_dir() and p1.parent == tmp_path / "browser_profiles"
    dg.start("https://tienda.example.com")
    assert dg.launch_args() == ["--user-data-dir", str(p2), "--allowed-origins", "https://tienda.example.com"]


def test_sitio_no_autorizado_se_bloquea(dg):
    with pytest.raises(D.DelegatedError) as e:
        dg.start("https://otro.example.com")
    assert e.value.key == "err.dlg_not_granted"
    for mal in ("http://banco.example.com", "https://localhost", "https://10.0.0.1", "https://u:p@a.example.com", "intranet"):
        with pytest.raises(D.DelegatedError):
            dg.grant(mal, "act")
    dg.grant("https://tienda.example.com", "act")
    dg.start("https://tienda.example.com")
    assert "no autorizado" in dg.gate("mcp__playwright__browser_navigate", {"url": "https://evil.example.net/login"})
    assert dg.gate("browser_navigate", {"url": "https://tienda.example.com/pedido"}) is None
    dg.observe("browser_snapshot", {}, True, "- Page URL: https://evil.example.net/x\n")          # redirigido fuera
    assert "no es el sitio" in dg.gate("browser_click", {"ref": "e1"})


def test_leer_frente_a_actuar_y_cookies_fuera(dg):
    dg.grant("https://banco.example.com", "read")
    dg.start("https://banco.example.com")
    assert "solo para leer" in dg.gate("browser_click", {"ref": "e1"})
    assert dg.gate("browser_snapshot", {}) is None
    for t in ("browser_evaluate", "browser_run_code", "browser_network_requests"):
        assert "cookies" in dg.gate(t, {"function": "() => document.cookie"})


def test_cerrar_sesion_revoca_y_borra_el_perfil(dg):
    dg.grant("https://tienda.example.com", "act")
    dg.start("https://tienda.example.com")
    prof = dg.profile_dir("https://tienda.example.com")
    (prof / "Cookies").write_text("sesion")
    dg.revoke("https://tienda.example.com")
    assert not prof.exists() and dg.public() == {"sites": [], "session": None} and dg.launch_args() == []
    with pytest.raises(D.DelegatedError):
        dg.start("https://tienda.example.com")


def test_caducidad_de_sesion_y_de_concesion(dg):
    dg.grant("https://tienda.example.com", "act", days=1)
    dg.start("https://tienda.example.com")
    dg.clock.t += D.SESSION_TTL + 1
    assert "caduc" in dg.gate("browser_click", {"ref": "e1"}) and dg.launch_args() == []
    dg.clock.t += 86400
    with pytest.raises(D.DelegatedError) as e:
        dg.start("https://tienda.example.com")
    assert e.value.key == "err.dlg_expired"
    dg.grant("https://tienda.example.com", "act")
    dg.start("https://tienda.example.com")
    dg.end()
    assert dg.public()["session"] is None                                                         # cierre al terminar


def test_accion_con_efecto_pide_aprobacion_con_el_destino_real(dg, monkeypatch):
    from app.core import permissions as P
    from app.mcp import executor as X
    monkeypatch.setattr(D, "_DLG", dg)
    dg.grant("https://tienda.example.com", "act")
    dg.start("https://tienda.example.com")
    dg.observe("browser_navigate", {"url": "https://tienda.example.com/pagar"}, True)
    ctx = X.approval_context("playwright", None)
    assert ctx["site"] == "https://tienda.example.com" and ctx["page"] == "https://tienda.example.com"
    riesgo = dg.risk_for("browser_click", P.classify("browser_click", {}))
    call = dict(tool="mcp__playwright__browser_click", args={"ref": "e9", "element": "Pagar"}, context=ctx, risk=riesgo)
    assert riesgo == "destructive" and P.check(P.ToolCall("model", **call)).kind == "ask"
    assert dg.risk_for("browser_snapshot", "read") == "read"
    dg.observe("browser_snapshot", {}, True, "Page URL: https://pago.example.org/confirmar")
    ctx2 = X.approval_context("playwright", None)
    assert ctx2["page"] == "https://pago.example.org" and P.ToolCall("model", **{**call, "context": ctx2}).digest() != \
        P.ToolCall("model", **call).digest()                                                        # otra página = otra aprobación


def test_rutas_http(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from app import create_app
    monkeypatch.setattr(D, "_DLG", D.Delegated(tmp_path))
    with TestClient(create_app()) as c:
        assert c.get("/api/browser/delegated").json() == {"sites": [], "session": None}
        assert c.post("/api/browser/delegated/grant", json={"site": "http://x.example.com", "mode": "act"}).json()["error_key"] == "err.dlg_bad_site"
        assert c.post("/api/browser/delegated/grant", json={"site": "x.example.com", "mode": "volar"}).json()["error_key"] == "err.invalid_request"
        assert c.post("/api/browser/delegated/grant", json={"site": "x.example.com", "mode": "read"}).json()["sites"][0]["mode"] == "read"
        assert c.post("/api/browser/delegated/start", json={"site": "y.example.com"}).json()["error_key"] == "err.dlg_not_granted"
        r = c.post("/api/browser/delegated/start", json={"site": "x.example.com"}).json()
        assert r["session"]["site"] == "https://x.example.com" and "browser_restarted" in r
        assert c.post("/api/browser/delegated/end").json()["session"] is None
        assert c.post("/api/browser/delegated/revoke", json={"site": "x.example.com"}).json()["sites"] == []
        assert c.post("/api/browser/delegated/nada").status_code == 404
