"""8.1 — contraste del cliente MCP con la especificación 2026-07-28 (changelog oficial leído el 2026-10-29). Una prueba por fila de docs/MCP-CONTRASTE-20260728.md."""
import asyncio
import json
import sys
from pathlib import Path

import pytest

from app.mcp.protocol import META_NS, TRACE_CONTEXT, MCPStdioClient

FAKE = str(Path(__file__).parent / "fixtures" / "fake_mcp_server.py")


def run(modo, coro):
    async def go():
        c = MCPStdioClient("fake", [sys.executable, FAKE, modo])
        try:
            return await coro(c, await c.connect())
        finally:
            await c.disconnect()
    return asyncio.run(go())


def test_a_talks_2026_07_28_without_initialize():
    async def f(c, ok):
        assert ok and c.protocol_version == "2026-07-28"
    run("stateless", f)                      # el servidor falso RECHAZA `initialize` en este modo: si el cliente lo enviara, no habría handshake válido


def test_a2_no_initialized_notification_in_stateless_mode():
    async def f(c, ok):
        r = await c.call_tool("meta", {})
        assert ok and json.loads(r.text)
    run("stateless", f)


def test_b_falls_back_to_2025_11_25_with_initialize():
    async def f(c, ok):
        assert ok and c.protocol_version == "2025-11-25"
    run("v2025", f)


def test_b2_legacy_server_never_receives_meta():
    async def f(c, ok):
        assert json.loads((await c.call_tool("meta", {})).text) is None
    run("legacy", f)


def test_c_input_required_is_rejected_clearly_and_does_not_hang():
    async def f(c, ok):
        r = await asyncio.wait_for(c.call_tool("alfa", {}), 5)
        assert r.is_error and "input_required" in r.error_msg
        r2 = await asyncio.wait_for(c.call_tool("alfa", {}), 5)               # el cliente sigue utilizable después
        assert r2.is_error
    run("input", f)


def test_c2_input_required_cannot_skip_permission_policy():
    """MRTR no abre un camino de ejecución: el cliente devuelve error y NO reintenta con `inputResponses`."""
    src = Path(__file__).resolve().parents[1].joinpath("backend/app/mcp/protocol.py").read_text()
    assert "inputResponses" not in src


def test_d_tool_order_is_deterministic_even_if_server_reverses():
    async def f(c, ok):
        assert [t.name for t in c.tools] == ["alfa", "beta", "zeta"]
    run("shuffle", f)


def test_meta_keys_use_official_namespace():
    async def f(c, ok):
        meta = json.loads((await c.call_tool("meta", {})).text)
        assert meta[META_NS + "protocolVersion"] == "2026-07-28"
        assert META_NS + "clientInfo" in meta and META_NS + "clientCapabilities" in meta
        assert "protocolVersion" not in meta                                   # las claves sin espacio de nombres eran un error de 1.4 temprana
    run("stateless", f)


def test_traceparent_goes_in_meta_when_set_and_never_otherwise():
    async def f(c, ok):
        assert "traceparent" not in json.loads((await c.call_tool("meta", {})).text)
        tok = TRACE_CONTEXT.set("00-0af7651916cd43dd8448eb211c80319c-b7ad6b7169203331-01")
        try:
            assert json.loads((await c.call_tool("meta", {})).text)["traceparent"].startswith("00-")
        finally:
            TRACE_CONTEXT.reset(tok)
    run("stateless", f)


def test_e_oauth_iss_validation_not_applicable_no_http_oauth_client():
    """(e) `iss` distinto. NEW-107 (ver DECISIONES «Delta v1.4 · fase 1»): el centinela anterior saltó al añadirse
    `mcp/oauth.py`, como estaba previsto. Ahora: el flujo OAuth SOLO puede vivir en `mcp/oauth.py`, que DEBE rechazar un `iss`
    distinto (RFC 9207, comprobado con comportamiento, no por texto); y sigue sin haber transporte HTTP propio («streamable»)."""
    base = Path(__file__).resolve().parents[1] / "backend" / "app" / "mcp"
    otros = " ".join(p.read_text() for p in base.glob("*.py") if p.name != "oauth.py").lower()
    assert "authorization_code" not in otros and "code_verifier" not in otros
    assert "streamable" not in (otros + (base / "oauth.py").read_text().lower())
    from app.mcp import oauth
    auth = oauth.ServerAuth("https://mcp.example.com/mcp", "https://auth.example.com", "https://auth.example.com/a",
                            "https://auth.example.com/t", (), False)
    b = oauth.OAuthBroker()
    b.grant_consent("u", "s", "c")
    _, st = b.begin(owner="u", server_id="s", client_id="c", auth=auth, redirect_uri="http://127.0.0.1:1/cb", scopes=[])
    with pytest.raises(oauth.OAuthError):
        b.complete({"state": st, "code": "x", "iss": "https://otro.example.com"}, owner="u")


def test_roots_sampling_logging_are_not_implemented():
    src = " ".join(p.read_text() for p in (Path(__file__).resolve().parents[1] / "backend" / "app" / "mcp").glob("*.py"))
    for m in ("sampling/createMessage", "roots/list", "logging/setLevel"):          # AND-104 (3 dic 2026): `elicitation/create` ya se atiende; ver ADR-008 (sustituido)
        assert m not in src


def test_unknown_future_version_is_refused_with_reason():
    async def f(c, ok):
        assert ok is False and "2099-01-01" in c.last_error
    run("futuro", f)


@pytest.mark.parametrize("old,new", [(-32001, -32020), (-32003, -32021), (-32004, -32022)])
def test_error_code_renumbering_documented(old, new):
    doc = (Path(__file__).resolve().parents[1] / "docs" / "MCP-CONTRASTE-20260728.md").read_text()
    assert str(new) in doc and str(old) in doc
