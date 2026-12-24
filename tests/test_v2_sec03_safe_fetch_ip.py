"""V2-SEC-03 (maestro ver4.2), parte aplicable a core/safe_fetch: IPv6/mapped/NAT64, DNS cambiante y público→privado.
Todo local: sin sondeos a terceros."""
import asyncio

import httpx
import pytest

from app.core import safe_fetch as sf
from app.core.netpolicy import policy
from app.core.safe_fetch import FetchBlocked, fetch, ip_permitida, validar_url

PUBLICA = "93.184.216.34"


@pytest.fixture(autouse=True)
def _red_limpia():
    policy.set_offline(None)
    policy.clear()
    yield
    policy.set_offline(None)


def run(c):
    return asyncio.run(c)


@pytest.mark.parametrize("ip", [
    "::ffff:7f00:1", "::ffff:127.0.0.1", "::ffff:10.0.0.1", "::ffff:a9fe:a9fe",    # IPv4 mapeada (loopback/privada/metadatos)
    "64:ff9b::7f00:1", "64:ff9b::a00:1", "64:ff9b::a9fe:a9fe",                      # NAT64 con IPv4 privada/metadatos
    "::7f00:1", "::a00:1",                                                          # IPv4-compatible (obsoleta)
    "fec0::1", "fe80::1", "fc00::1", "fd00::1", "::1", "::",                        # site-local, link-local, ULA, loopback
    "2002:7f00:1::", "2002:a00:1::", "ff02::1",                                      # 6to4 con IP privada, multicast
])
def test_ipv6_y_mapeadas_privadas_bloqueadas(ip):
    assert not ip_permitida(ip), ip


@pytest.mark.parametrize("ip", ["::ffff:8.8.8.8", "2606:4700:4700::1111", "93.184.216.34"])
def test_publicas_siguen_permitidas(ip):
    assert ip_permitida(ip), ip


def test_nat64_se_bloquea_aunque_embeba_una_ip_publica():
    """Decisión conservadora: 64:ff9b::/96 (NAT64) cae en «reservado»; no se intenta distinguir la IPv4 embebida."""
    assert not ip_permitida("64:ff9b::808:808")


def test_nat64_privada_bloqueada_en_validar_url():
    async def nat64(h):
        return ["64:ff9b::a00:1"]
    with pytest.raises(FetchBlocked, match="no pública"):
        run(validar_url("https://example.com/", nat64))


def test_dns_cambiante_la_conexion_usa_la_ip_validada():
    """Rebinding: el resolver responde público a la 1ª consulta y privado a las siguientes. La conexión debe ir a la IP validada
    (la de la 1ª) y fetch NO debe volver a resolver para conectar."""
    llamadas = []

    async def cambiante(host):
        llamadas.append(host)
        return [PUBLICA] if len(llamadas) == 1 else ["10.0.0.9"]
    vistos = []

    def h(req):
        vistos.append(req.url.host)
        return httpx.Response(200, content=b"ok", headers={"content-type": "text/plain"})
    cl = lambda: httpx.AsyncClient(transport=httpx.MockTransport(h), follow_redirects=False)  # noqa: E731
    run(fetch("https://example.com/", cambiante, cl))
    assert vistos == [PUBLICA] and len(llamadas) == 1


def test_publico_a_privado_en_redireccion_se_bloquea_y_no_se_conecta_al_destino():
    vistos = []

    def h(req):
        vistos.append(req.headers["host"])
        return httpx.Response(302, headers={"location": "http://[64:ff9b::a9fe:a9fe]/latest/meta-data/"})

    async def res(host):
        return [PUBLICA]
    cl = lambda: httpx.AsyncClient(transport=httpx.MockTransport(h), follow_redirects=False)  # noqa: E731
    with pytest.raises(FetchBlocked, match="no pública"):
        run(fetch("https://example.com/", res, cl))
    assert vistos == ["example.com"]


def test_dominio_con_a_publico_y_aaaa_privado_se_rechaza():
    async def mixto(h):
        return [PUBLICA, "64:ff9b::7f00:1"]
    with pytest.raises(FetchBlocked, match="no pública"):
        run(validar_url("https://example.com/", mixto))


def test_constantes_publicas_existen():
    assert sf.DEADLINE > 0 and sf.DEADLINE >= sf.TIMEOUT
