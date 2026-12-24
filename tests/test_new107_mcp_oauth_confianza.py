"""NEW-107: MCP OAuth y cadena de confianza. Sin red: MockTransport + resolver inyectado.

ACEPTAR: token con audience equivocado · callback con issuer distinto · redirect a metadata/loopback · DNS rebinding ·
handle robado · state replay · stdio spawn sin permiso · secretos fuera de los registros · versión de protocolo fijada."""
import asyncio
import base64
import json
import logging
import re

import httpx
import pytest

from app.core import safe_fetch as sf
from app.mcp import oauth
from app.mcp.oauth import OAuthBroker, OAuthError

RES = "https://mcp.example.com/mcp"
ISS = "https://auth.example.com"
PUB = "93.184.216.34"


async def pub(host):
    return [PUB]


def _client(routes, seen=None):
    def h(req):
        if seen is not None:
            seen.append(req)
        key = req.headers.get("host", "") + req.url.path
        r = routes.get(key)
        if r is None:
            return httpx.Response(404)
        return r(req) if callable(r) else r
    return lambda: httpx.AsyncClient(transport=httpx.MockTransport(h), follow_redirects=False)


def _ok_routes(**over):
    prm = {"resource": RES, "authorization_servers": [ISS], "scopes_supported": ["read", "write"]}
    asm = {"issuer": ISS, "authorization_endpoint": ISS + "/authorize", "token_endpoint": ISS + "/token",
           "code_challenge_methods_supported": ["S256"], "authorization_response_iss_parameter_supported": True}
    prm.update(over.get("prm", {}))
    asm.update(over.get("asm", {}))
    return {"mcp.example.com/.well-known/oauth-protected-resource/mcp": httpx.Response(200, json=prm),
            "auth.example.com/.well-known/oauth-authorization-server": httpx.Response(200, json=asm)}


def _discover(routes, resolve=pub, seen=None):
    return asyncio.run(oauth.discover(RES, resolve=resolve, client_factory=_client(routes, seen)))


def _jwt(payload):
    enc = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).rstrip(b"=").decode()  # noqa: E731
    return f"{enc({'alg': 'none'})}.{enc(payload)}.sig"


def _flow(broker, auth, owner="u1"):
    broker.grant_consent(owner, "srv", "cli")
    url, state = broker.begin(owner=owner, server_id="srv", client_id="cli", auth=auth,
                              redirect_uri="http://127.0.0.1:53682/cb", scopes=["read"])
    return url, state


# ── discovery ────────────────────────────────────────────────────────────────────────────────────────────────────
def test_discovery_valida_y_fija_ip():
    seen = []
    a = _discover(_ok_routes(), seen=seen)
    assert a.issuer == ISS and a.resource == RES and a.iss_param_supported
    assert all(r.url.host == PUB and r.url.scheme == "https" for r in seen)       # conexión fijada a la IP validada


def test_discovery_resource_distinto_rechazado():
    with pytest.raises(OAuthError, match="resource"):
        _discover(_ok_routes(prm={"resource": "https://otro.example.com/mcp"}))


def test_discovery_issuer_distinto_rechazado():
    with pytest.raises(OAuthError, match="issuer"):
        _discover(_ok_routes(asm={"issuer": "https://evil.example.com"}))


def test_discovery_sin_pkce_s256_rechazado():
    with pytest.raises(OAuthError, match="S256"):
        _discover(_ok_routes(asm={"code_challenge_methods_supported": ["plain"]}))


@pytest.mark.parametrize("dest", ["http://169.254.169.254/latest/meta-data/", "https://127.0.0.1/x", "http://mcp.example.com/x"])
def test_redirect_a_metadata_loopback_o_http_bloqueado(dest):
    r = _ok_routes()
    r["mcp.example.com/.well-known/oauth-protected-resource/mcp"] = httpx.Response(302, headers={"location": dest})
    with pytest.raises(OAuthError, match="bloqueado"):
        _discover(r)


@pytest.mark.parametrize("ep", ["http://auth.example.com/token", "https://169.254.169.254/token", "https://10.0.0.1/token"])
def test_endpoints_del_as_no_https_o_privados(ep):
    with pytest.raises(OAuthError):
        _discover(_ok_routes(asm={"token_endpoint": ep}))


def test_dns_rebinding_resolucion_privada_bloqueada():
    async def rebind(host):
        return ["127.0.0.1"] if host == "auth.example.com" else [PUB]
    with pytest.raises(OAuthError, match="bloqueado"):
        _discover(_ok_routes(), resolve=rebind)


def test_dns_rebinding_la_conexion_va_a_la_ip_validada():
    """El nombre se resuelve UNA vez por petición (la validación) y la conexión va a esa IP literal: httpx no vuelve a resolver,
    así que un DNS que cambie a loopback después de validar no se usa. Host/SNI conservan el nombre."""
    calls, seen = {}, []

    async def contar(host):
        calls[host] = calls.get(host, 0) + 1
        return [PUB]
    _discover(_ok_routes(), resolve=contar, seen=seen)
    assert {r.url.host for r in seen} == {PUB}
    assert [r.headers["host"] for r in seen[:2]] == ["mcp.example.com", "auth.example.com"]
    assert calls["mcp.example.com"] == 1


# ── autorización / callback ──────────────────────────────────────────────────────────────────────────────────────
def test_state_un_solo_uso_y_replay_rechazado():
    b = OAuthBroker()
    a = _discover(_ok_routes())
    url, st = _flow(b, a)
    assert "code_challenge_method=S256" in url and "resource=" in url and "state=" in url
    b.complete({"state": st, "code": "c1", "iss": ISS}, owner="u1")
    with pytest.raises(OAuthError, match="ya usado"):
        b.complete({"state": st, "code": "c1", "iss": ISS}, owner="u1")


def test_callback_con_issuer_distinto_rechazado_y_state_consumido():
    b = OAuthBroker()
    _, st = _flow(b, _discover(_ok_routes()))
    with pytest.raises(OAuthError, match="iss"):
        b.complete({"state": st, "code": "c", "iss": "https://evil.example.com"}, owner="u1")
    with pytest.raises(OAuthError, match="ya usado"):
        b.complete({"state": st, "code": "c", "iss": ISS}, owner="u1")


def test_callback_sin_iss_cuando_el_as_lo_anuncia():
    b = OAuthBroker()
    _, st = _flow(b, _discover(_ok_routes()))
    with pytest.raises(OAuthError, match="iss"):
        b.complete({"state": st, "code": "c"}, owner="u1")


def test_callback_de_otro_owner_y_caducado():
    t = {"now": 0.0}
    b = OAuthBroker(clock=lambda: t["now"])
    a = _discover(_ok_routes())
    _, st = _flow(b, a)
    with pytest.raises(OAuthError, match="usuario"):
        b.complete({"state": st, "code": "c", "iss": ISS}, owner="intruso")
    _, st2 = _flow(b, a)
    t["now"] = oauth.STATE_TTL + 1
    with pytest.raises(OAuthError, match="caducado"):
        b.complete({"state": st2, "code": "c", "iss": ISS}, owner="u1")


def test_consentimiento_por_cliente_obligatorio():
    b = OAuthBroker()
    a = _discover(_ok_routes())
    with pytest.raises(oauth.ConsentRequired):
        b.begin(owner="u1", server_id="srv", client_id="cli", auth=a, redirect_uri="http://127.0.0.1:1/cb", scopes=[])
    b.grant_consent("u1", "srv", "otro-cliente")
    with pytest.raises(oauth.ConsentRequired):
        b.begin(owner="u1", server_id="srv", client_id="cli", auth=a, redirect_uri="http://127.0.0.1:1/cb", scopes=[])


@pytest.mark.parametrize("uri,ok", [("http://127.0.0.1:5/cb", True), ("http://[::1]:5/cb", True), ("https://app.example.com/cb", True),
                                    ("http://localhost:5/cb", False), ("http://10.0.0.2/cb", False), ("http://169.254.169.254/",
                                                                                                      False), ("javascript:x", False)])
def test_redirect_uri_solo_loopback_literal_o_https(uri, ok):
    if ok:
        assert oauth.check_redirect_uri(uri) == uri
    else:
        with pytest.raises(OAuthError):
            oauth.check_redirect_uri(uri)


def test_scopes_minimos_y_decision_explicita_para_todos():
    assert oauth.choose_scopes(challenge="read", supported=("read", "write")) == ["read"]
    assert oauth.choose_scopes(requested=["read"], supported=("read", "write")) == ["read"]
    with pytest.raises(oauth.ScopeDecisionRequired):
        oauth.choose_scopes(supported=("read", "write"))
    assert oauth.choose_scopes(supported=("read", "write"), accept_all=True) == ["read", "write"]


# ── token ────────────────────────────────────────────────────────────────────────────────────────────────────────
def _completed(b, a):
    _, st = _flow(b, a)
    return b.complete({"state": st, "code": "CODE-SECRETO", "iss": ISS}, owner="u1")


def test_token_audience_equivocado_rechazado():
    b = OAuthBroker()
    c = _completed(b, _discover(_ok_routes()))
    with pytest.raises(OAuthError, match="audience"):
        b.accept_token(c["pending"], {"access_token": _jwt({"aud": "https://otro.example.com/mcp"}), "token_type": "Bearer"})


def test_token_audience_correcto_y_opaco_aceptados():
    b = OAuthBroker()
    a = _discover(_ok_routes())
    assert b.accept_token(_completed(b, a)["pending"], {"access_token": _jwt({"aud": [RES]}), "token_type": "Bearer"})
    assert b.accept_token(_completed(b, a)["pending"], {"access_token": "opaco", "token_type": "bearer"})


def test_intercambio_lleva_pkce_y_resource_por_post_https_fijado():
    b = OAuthBroker()
    a = _discover(_ok_routes())
    c = _completed(b, a)
    seen = []
    routes = {"auth.example.com/token": httpx.Response(200, json={"access_token": "AT-SECRETO", "token_type": "Bearer",
                                                                   "expires_in": 3600})}
    h = asyncio.run(b.exchange(c, resolve=pub, client_factory=_client(routes, seen)))
    body = seen[0].content.decode()
    assert seen[0].method == "POST" and seen[0].url.host == PUB and "code_verifier=" in body and "resource=" in body
    assert "AT-SECRETO" not in str(seen[0].url)
    assert b.authorization_header(h, owner="u1", resource=RES)["Authorization"] == "Bearer AT-SECRETO"


def test_no_passthrough_token_de_otro_recurso_y_handle_robado():
    b = OAuthBroker()
    h = b.accept_token(_completed(b, _discover(_ok_routes()))["pending"], {"access_token": "AT", "token_type": "Bearer"})
    with pytest.raises(OAuthError, match="passthrough"):
        b.authorization_header(h, owner="u1", resource="https://otro.example.com/mcp")
    with pytest.raises(OAuthError, match="usuario"):
        b.authorization_header(h, owner="atacante", resource=RES)          # handle robado: no es autorización
    with pytest.raises(OAuthError, match="desconocido"):
        b.authorization_header("inventado", owner="u1", resource=RES)


def test_revocar_consentimiento_retira_tokens():
    b = OAuthBroker()
    h = b.accept_token(_completed(b, _discover(_ok_routes()))["pending"], {"access_token": "AT", "token_type": "Bearer"})
    b.revoke_consent("u1", "srv", "cli")
    with pytest.raises(OAuthError):
        b.authorization_header(h, owner="u1", resource=RES)


def test_secretos_no_llegan_a_los_registros(caplog):
    caplog.set_level(logging.DEBUG)
    b = OAuthBroker()
    a = _discover(_ok_routes())
    b.grant_consent("u1", "srv", "cli")
    _, st = b.begin(owner="u1", server_id="srv", client_id="cli", auth=a, redirect_uri="http://127.0.0.1:9/cb", scopes=["read"])
    c = b.complete({"state": st, "code": "CODE-SECRETO", "iss": ISS}, owner="u1")
    verifier = c["pending"].verifier
    b.accept_token(c["pending"], {"access_token": "AT-SECRETO", "refresh_token": "RT-SECRETO", "token_type": "Bearer"})
    txt = caplog.text + "".join(repr(r.args) for r in caplog.records)
    for s in ("CODE-SECRETO", "AT-SECRETO", "RT-SECRETO", verifier, st):
        assert s not in txt
    assert b.redact("error: Bearer AT-SECRETO / RT-SECRETO") == "error: Bearer [REDACTED] / [REDACTED]"


# ── versión de protocolo y stdio ─────────────────────────────────────────────────────────────────────────────────
def test_version_protocolo_fijada_no_latest():
    from app.mcp import protocol
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", oauth.PROTOCOL_VERSION) and oauth.PROTOCOL_VERSION in protocol.PROTOCOL_VERSIONS
    assert all(re.fullmatch(r"\d{4}-\d{2}-\d{2}", v) for v in protocol.PROTOCOL_VERSIONS)


def test_stdio_spawn_sin_permiso_y_latest_no_se_activa(tmp_path, monkeypatch):
    """YA CUBIERTO (F47/F48, tests/test_mcp_imported_13.py): sin aprobar la huella del comando EXACTO no se fusiona en la
    configuración (no arranca); un paquete @latest no se puede aprobar. Aquí se reafirma sobre el comando de mcp-remote."""
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    from app.mcp import imported
    imported.add("claude", {"x": {"command": ["npx", "-y", "mcp-remote@0.15.1", RES]}, "y": {"command": ["npx", "-y", "pkg@latest"]}})
    sid = imported.slug("claude", "x")
    assert imported.merge_into({"servers": {}}, {sid: True})["servers"][sid]["enabled"] is False     # pedido activo, sin aprobar: no
    assert imported.approve(sid, "huella-falsa") is False
    s = imported.load()["servers"][sid]
    assert s["command"] == ["npx", "-y", "mcp-remote@0.15.1", RES]                  # el comando completo es lo que se aprueba
    assert imported.approve(sid, imported.fingerprint(s["command"])) is True
    assert imported.merge_into({"servers": {}}, {sid: True})["servers"][sid]["enabled"] is True
    assert imported.approve(imported.slug("claude", "y"), imported.fingerprint(["npx", "-y", "pkg@latest"])) is False


def test_safe_fetch_require_https_por_salto():
    def h(req):
        return httpx.Response(302, headers={"location": "http://mcp.example.com/plano"})
    with pytest.raises(sf.FetchBlocked, match="https"):
        asyncio.run(sf.fetch("https://mcp.example.com/a", pub, lambda: httpx.AsyncClient(transport=httpx.MockTransport(h)),
                             require_https=True))
