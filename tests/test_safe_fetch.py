"""§4.24-4 — fetch_url con protección SSRF, fijado de IP, procedencia, modo «Sin red» y panel de red."""
import asyncio
import socket

import httpx
import pytest

from app.agent.permissions import PermissionEngine
from app.agent.registry import build_registry
from app.agent.tools import ToolContext, ToolError
from app.agent.web import run_fetch
from app.core import safe_fetch as sf
from app.core.netpolicy import OfflineError, policy
from app.core.safe_fetch import FetchBlocked, UrlProvenance, fetch, ip_permitida, validar_url
from app.core.workspace import Workspace

PUBLICA = "93.184.216.34"


@pytest.fixture(autouse=True)
def _red_limpia():
    policy.set_offline(None)
    policy.clear()
    yield
    policy.set_offline(None)


async def res_publica(host):
    return [PUBLICA]


def run(c):
    return asyncio.run(c)


# ── validación de URL ───────────────────────────────────────────────────────
BLOQUEADAS = [
    "http://127.0.0.1/", "http://localhost/", "http://[::1]/", "http://169.254.169.254/latest/meta-data/",
    "http://10.0.0.5/", "http://172.16.0.1/", "http://192.168.1.1/", "http://100.64.0.1/",
    "http://2130706433/", "http://0x7f.1/", "http://127.1/", "http://[::ffff:127.0.0.1]/", "http://0.0.0.0/",
    "file:///etc/passwd", "ftp://example.com/", "gopher://example.com/", "http://user:pass@example.com/",
    "http://example.com:22/", "http://impresora.local/", "http://metadata.internal/", "javascript:alert(1)", "http:///x",
]


@pytest.mark.parametrize("url", BLOQUEADAS)
def test_urls_bloqueadas(url):
    with pytest.raises(FetchBlocked):
        run(validar_url(url, res_publica))


def test_url_publica_aceptada_y_ips_devueltas():
    assert run(validar_url("https://example.com/a?b=1", res_publica)) == [PUBLICA]
    assert run(validar_url("https://example.com:8443/", res_publica)) == [PUBLICA]
    assert run(validar_url("http://93.184.216.34/", res_publica)) == [PUBLICA]


def test_dns_privado_o_mixto_o_fallido():
    async def privado(h):
        return ["10.0.0.9"]

    async def mixto(h):
        return [PUBLICA, "192.168.0.7"]

    async def vacio(h):
        return []

    async def falla(h):
        raise socket.gaierror("x")
    for r, frag in ((privado, "no pública"), (mixto, "no pública"), (vacio, "no resuelve"), (falla, "resolver")):
        with pytest.raises(FetchBlocked, match=frag):
            run(validar_url("https://example.com/", r))


def test_ip_permitida():
    for ok in ("8.8.8.8", "2606:4700:4700::1111"):
        assert ip_permitida(ok)
    for mal in ("127.0.0.1", "10.1.1.1", "169.254.169.254", "100.64.0.1", "::1", "fe80::1", "::ffff:10.0.0.1", "224.0.0.1"):
        assert not ip_permitida(mal)


# ── descarga ────────────────────────────────────────────────────────────────
def cliente(handler):
    return lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=False)


HTML = ("<html><head><title>Mi artículo</title></head><body><nav>menu menu</nav><article><p>"
        + "Este es el cuerpo principal del artículo sobre el Audi TT mk1 y su mantenimiento. " * 6
        + "</p><a href='/otra'>otra</a></article><footer>pie de página</footer><script>evil()</script></body></html>").encode()


def test_descarga_y_extraccion_de_texto():
    def h(req):
        return httpx.Response(200, content=HTML, headers={"content-type": "text/html; charset=utf-8"})
    r = run(fetch("https://example.com/a", res_publica, cliente(h)))
    assert r["status"] == 200 and r["content_type"] == "text/html"
    t = sf.extraer_texto(r["body"], r["url"])
    assert t["ok"] and "Audi TT" in t["text"] and "evil" not in t["text"] and "menu menu" not in t["text"]
    assert "https://example.com/otra" in sf.extraer_enlaces(HTML.decode(), "https://example.com/a")


def test_la_conexion_se_fija_a_la_ip_validada():
    vistos = []

    def h(req):
        vistos.append((req.url.host, req.headers["host"], req.extensions.get("sni_hostname")))
        return httpx.Response(200, content=b"ok", headers={"content-type": "text/plain"})
    run(fetch("https://example.com:8443/x?q=1", res_publica, cliente(h)))
    assert vistos == [(PUBLICA, "example.com:8443", "example.com")]
    vistos.clear()
    run(fetch("http://example.com/", res_publica, cliente(h)))
    assert vistos == [(PUBLICA, "example.com", None)]


def test_ipv6_fijada_entre_corchetes():
    async def v6(h):
        return ["2606:4700:4700::1111"]
    vistos = []

    def h(req):
        vistos.append(req.url.host)
        return httpx.Response(200, content=b"ok", headers={"content-type": "text/plain"})
    run(fetch("https://example.com/", v6, cliente(h)))
    assert vistos == ["2606:4700:4700::1111"]


def test_redireccion_valida_cada_salto():
    def h(req):
        if req.headers["host"] == "example.com":
            return httpx.Response(302, headers={"location": "http://169.254.169.254/latest/meta-data/"})
        return httpx.Response(200, content=b"secretos", headers={"content-type": "text/plain"})
    with pytest.raises(FetchBlocked, match="no pública"):
        run(fetch("https://example.com/", res_publica, cliente(h)))


def test_redireccion_a_dominio_que_resuelve_a_privada():
    async def res(host):
        return ["10.0.0.9"] if host == "interno.example.org" else [PUBLICA]

    def h(req):
        return httpx.Response(307, headers={"location": "https://interno.example.org/"})
    with pytest.raises(FetchBlocked, match="no pública"):
        run(fetch("https://example.com/", res, cliente(h)))


def test_redireccion_relativa_valida_y_bucle_infinito():
    def h(req):
        if req.url.path == "/a":
            return httpx.Response(301, headers={"location": "/b"})
        return httpx.Response(200, content=b"fin", headers={"content-type": "text/plain"})
    assert run(fetch("https://example.com/a", res_publica, cliente(h)))["url"] == "https://example.com/b"

    def bucle(req):
        return httpx.Response(302, headers={"location": "https://example.com/otra"})
    with pytest.raises(FetchBlocked, match="demasiadas"):
        run(fetch("https://example.com/", res_publica, cliente(bucle)))


def test_tamano_y_tipo():
    def grande(req):
        return httpx.Response(200, content=b"x" * (sf.MAX_BYTES + 10), headers={"content-type": "text/plain"})

    def declarado(req):
        return httpx.Response(200, content=b"x", headers={"content-type": "text/plain", "content-length": str(sf.MAX_BYTES + 1)})

    def binario(req):
        return httpx.Response(200, content=b"MZ", headers={"content-type": "application/octet-stream"})
    for h, frag in ((grande, "grande"), (declarado, "grande"), (binario, "tipo de contenido")):
        with pytest.raises(FetchBlocked, match=frag):
            run(fetch("https://example.com/", res_publica, cliente(h)))


# ── modo «Sin red» y panel ──────────────────────────────────────────────────
def test_sin_red_bloquea_y_se_ve_en_el_panel():
    llamadas = []

    def h(req):
        llamadas.append(1)
        return httpx.Response(200, content=b"ok", headers={"content-type": "text/plain"})
    run(fetch("https://example.com/", res_publica, cliente(h)))
    policy.set_offline(True)
    with pytest.raises(OfflineError):
        run(fetch("https://example.com/", res_publica, cliente(h)))
    log = policy.log()
    assert len(llamadas) == 1 and [e["allowed"] for e in log] == [False, True] and log[0]["purpose"] == "fetch_url"


def test_busqueda_sin_red_no_sale_y_queda_anotada(monkeypatch):
    from app.core import web_search
    policy.set_offline(True)
    llamado = []

    async def motor(*a, **k):
        llamado.append(1)
        return [{"title": "x", "snippet": "", "url": "https://x.com"}]
    monkeypatch.setattr(web_search, "_search_ddg_html", motor)
    monkeypatch.setattr(web_search, "_search_ddg_lite", motor)
    monkeypatch.setattr(web_search, "_search_wikipedia", motor)
    assert run(web_search.search_web("audi tt mk1")) == [] and llamado == []
    assert any(e["purpose"] == "búsqueda web" and not e["allowed"] for e in policy.log())
    policy.set_offline(False)
    assert run(web_search.search_web("audi tt mk1")) and llamado
    assert any(e["allowed"] and "audi tt mk1" in e["detail"] for e in policy.log())


def test_actualizaciones_sin_red(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    from fastapi.testclient import TestClient

    from app import create_app
    with TestClient(create_app()) as c:
        policy.set_offline(True)
        r = c.get("/api/updates/check").json()
        assert r["checked"] is False and r["reason"] == "offline"
        assert c.get("/api/network/log").json()["offline"] is True
        assert c.get("/api/network/log").json()["connections"][0]["purpose"] == "comprobar actualizaciones"
        policy.set_offline(None)
        assert c.delete("/api/network/log").status_code == 200 and c.get("/api/network/status").json()["egress_enabled"] is True


def test_old_fetch_url_ya_no_sigue_redirecciones_a_la_red_interna(monkeypatch):
    from app.core import web_search

    async def falsa(url, **k):
        raise FetchBlocked("dirección no pública (169.254.169.254)")
    monkeypatch.setattr(sf, "fetch", falsa)
    assert run(web_search.fetch_url("https://example.com/")) is None
    assert run(web_search.fetch_url("http://169.254.169.254/latest/meta-data/")) is None


# ── herramienta del agente ──────────────────────────────────────────────────
async def falso_fetcher(url):
    return {"url": url, "status": 200, "content_type": "text/html", "body": HTML, "encoding": "utf-8"}


@pytest.fixture
def ws(tmp_path):
    return Workspace(root=tmp_path.resolve())


def test_herramienta_devuelve_texto_con_fuente_y_registra_enlaces(ws):
    reg = build_registry()
    prov = UrlProvenance()
    ctx = ToolContext(ws, extra={"provenance": prov})
    tool = reg.get("fetch_url")
    assert tool.read_only and tool.external
    from app.agent.web import make_fetch_tool
    txt = make_fetch_tool(falso_fetcher).handler(ctx, {"url": "https://example.com/a"})
    assert txt.startswith("Fuente: https://example.com/a") and "Audi TT" in txt
    assert prov.allows("https://example.com/otra")                       # (c) enlace de una página abierta


def test_herramienta_no_funciona_en_incognito(ws):
    from app.agent.web import make_fetch_tool
    with pytest.raises(ToolError, match="incógnito"):
        make_fetch_tool(falso_fetcher).handler(ToolContext(ws, extra={"incognito": True}), {"url": "https://example.com/"})


def test_herramienta_traduce_bloqueos_a_errores_legibles():
    async def bloquea(url):
        raise FetchBlocked("dirección no pública (10.0.0.1)")
    with pytest.raises(ToolError, match="URL bloqueada"):
        run_fetch("http://x.com", bloquea)

    async def offline(url):
        raise OfflineError("Modo «Sin red» activo")
    with pytest.raises(ToolError, match="Sin red"):
        run_fetch("http://x.com", offline)


def test_permiso_primera_vez_por_dominio_y_procedencia(ws):
    reg = build_registry()
    e = PermissionEngine(reg, ws)
    e.provenance = UrlProvenance()
    d = e.decide("fetch_url", {"url": "https://nuevo.example.org/x"})
    assert d.action == "ask" and "https://nuevo.example.org/x" in d.reason                # se enseña la dirección completa
    e.provenance.add("https://nuevo.example.org/x")                                       # la escribió el usuario
    assert e.decide("fetch_url", {"url": "https://nuevo.example.org/x"}).action == "allow"
    assert e.decide("fetch_url", {"url": "https://nuevo.example.org/x?exfiltrar=datos"}).action == "ask"   # otra URL
    e.approved_domains.add("nuevo.example.org")
    assert e.decide("fetch_url", {"url": "https://nuevo.example.org/otra"}).action == "allow"
    e2 = PermissionEngine(reg, ws)
    assert PermissionEngine(reg, ws, mode="plan").decide("fetch_url", {"url": "https://a.com/"}).action in ("ask", "allow")
    assert e2.decide("fetch_url", {"url": "no es url"}).action == "ask"


def test_aprobar_un_dominio_lo_deja_aprobado_en_el_bucle(ws):
    from app.agent.loop import AgentLoop, ModelReply
    from app.agent.web import make_fetch_tool
    reg = build_registry()
    reg.register(make_fetch_tool(falso_fetcher))
    e = PermissionEngine(reg, ws)
    e.provenance = UrlProvenance()
    pedidas = []

    async def si(req):
        pedidas.append(req)
        return True
    it = iter([ModelReply("", [{"name": "fetch_url", "arguments": {"url": "https://example.com/a"}}]),
               ModelReply("", [{"name": "fetch_url", "arguments": {"url": "https://example.com/b"}}]), ModelReply("fin")])

    async def chat(m, o):
        return next(it)
    r = run(AgentLoop(reg, chat, ToolContext(ws, extra={"provenance": e.provenance}), engine=e, approver=si).run(
        [{"role": "user", "content": "x"}]))
    assert len(pedidas) == 1 and e.tainted and any(ev["type"] == "taint" for ev in r.events)
