"""N3-025 (maestro ver4.2): deadline TOTAL (DNS+redirects+cuerpo), tipo MIME por igualdad, Content-Length inválido
como bloqueo controlado, byte cap y pinning intactos, pin=False auditable."""
import asyncio
import logging

import httpx
import pytest

from app.core import safe_fetch as sf
from app.core.netpolicy import policy
from app.core.safe_fetch import FetchBlocked, fetch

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


def cliente(handler):
    return lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=False)


class Goteo(httpx.AsyncByteStream):
    """Cuerpo que entrega un byte cada `pausa` s: cada lectura cumple el timeout por fase, el total no."""

    def __init__(self, pausa: float, n: int = 200):
        self.pausa, self.n = pausa, n

    async def __aiter__(self):
        for _ in range(self.n):
            await asyncio.sleep(self.pausa)
            yield b"x"


def test_deadline_total_corta_el_cuerpo_en_goteo(monkeypatch):
    monkeypatch.setattr(sf, "DEADLINE", 0.4)

    def h(req):
        return httpx.Response(200, stream=Goteo(0.05), headers={"content-type": "text/plain"})
    with pytest.raises(FetchBlocked, match="tiempo"):
        run(fetch("https://example.com/", res_publica, cliente(h)))


def test_deadline_total_cubre_el_dns(monkeypatch):
    monkeypatch.setattr(sf, "DEADLINE", 0.3)

    async def dns_lento(host):
        await asyncio.sleep(5)
        return [PUBLICA]
    with pytest.raises(FetchBlocked, match="tiempo"):
        run(fetch("https://example.com/", dns_lento, cliente(lambda r: httpx.Response(200))))


def test_deadline_total_cubre_las_redirecciones(monkeypatch):
    monkeypatch.setattr(sf, "DEADLINE", 0.4)

    async def dns_algo_lento(host):
        await asyncio.sleep(0.15)
        return [PUBLICA]

    def h(req):
        return httpx.Response(302, headers={"location": f"https://example.com/{len(str(req.url))}x"})
    with pytest.raises(FetchBlocked, match="tiempo|redirecciones"):
        run(fetch("https://example.com/", dns_algo_lento, cliente(h)))


def test_deadline_por_parametro_gana_a_la_constante():
    def h(req):
        return httpx.Response(200, stream=Goteo(0.05), headers={"content-type": "text/plain"})
    with pytest.raises(FetchBlocked, match="tiempo"):
        run(fetch("https://example.com/", res_publica, cliente(h), deadline=0.3))


@pytest.mark.parametrize("ct", ["text/plain-evil", "text/htmlx", "application/jsonp", "application/pdfx",
                                "text/html.evil", "application/xhtml+xmlx"])
def test_mime_por_igualdad_no_por_prefijo(ct):
    def h(req):
        return httpx.Response(200, content=b"x", headers={"content-type": ct})
    with pytest.raises(FetchBlocked, match="tipo de contenido"):
        run(fetch("https://example.com/", res_publica, cliente(h)))


@pytest.mark.parametrize("ct", ["text/html; charset=utf-8", "TEXT/PLAIN", "application/json", "application/pdf"])
def test_mime_permitidos_siguen_pasando(ct):
    def h(req):
        return httpx.Response(200, content=b"ok", headers={"content-type": ct})
    assert run(fetch("https://example.com/", res_publica, cliente(h)))["body"] == b"ok"


def test_sin_content_type_se_rechaza():
    def h(req):
        return httpx.Response(200, content=b"ok")
    with pytest.raises(FetchBlocked, match="tipo de contenido"):
        run(fetch("https://example.com/", res_publica, cliente(h)))


@pytest.mark.parametrize("cl", ["abc", "-5", "1e3", "12 34"])
def test_content_length_invalido_es_bloqueo_controlado_no_valueerror(cl):
    class Falso(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b"ok"

    def h(req):
        return httpx.Response(200, stream=Falso(), headers={"content-type": "text/plain", "content-length": cl})
    with pytest.raises(FetchBlocked, match="Content-Length"):
        run(fetch("https://example.com/", res_publica, cliente(h)))


def test_byte_cap_y_pinning_siguen_activos():
    vistos = []

    def h(req):
        vistos.append((req.url.host, req.headers["host"]))
        return httpx.Response(200, content=b"x" * (sf.MAX_BYTES + 1), headers={"content-type": "text/plain"})
    with pytest.raises(FetchBlocked, match="grande"):
        run(fetch("https://example.com/", res_publica, cliente(h)))
    assert vistos == [(PUBLICA, "example.com")]


def test_pin_false_queda_auditado(caplog):
    def h(req):
        return httpx.Response(200, content=b"ok", headers={"content-type": "text/plain"})
    with caplog.at_level(logging.WARNING, logger="app.core.safe_fetch"):
        r = run(fetch("https://example.com/", res_publica, cliente(h), pin=False))
    assert r["pinned"] is False and any("pin=False" in m for m in caplog.messages)
    assert run(fetch("https://example.com/", res_publica, cliente(h)))["pinned"] is True
