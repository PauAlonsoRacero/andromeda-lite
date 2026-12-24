"""V2-REL-01 (parte verificable en Linux): las descargas del comprobador de actualizaciones tienen tope duro en streaming."""
import asyncio

import httpx

from app.routes import updates as up


def _get(handler, limit):
    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            return await up._get(c, "https://github.com/x/y/releases/download/v1/SHA256SUMS", limit)
    return asyncio.run(go())


def test_respuesta_dentro_del_tope_se_devuelve():
    assert _get(lambda r: httpx.Response(200, content=b"abc"), 10) == b"abc"


def test_respuesta_sobre_el_tope_se_descarta():
    assert _get(lambda r: httpx.Response(200, content=b"x" * 50), 10) is None


def test_content_length_mentiroso_o_corte_de_red_no_lanza():
    assert _get(lambda r: httpx.Response(200, content=b"x", headers={"content-length": "99999"}), 10) is None
    def roto(r):
        raise httpx.ConnectError("sin red")
    assert _get(roto, 10) is None
    assert _get(lambda r: httpx.Response(404), 10) is None
