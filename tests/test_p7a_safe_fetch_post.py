"""P7a (corrección de privacidad P6a): Telegram envía los parámetros en el CUERPO de un POST, nunca en la query de la URL.
safe_fetch.post conserva la política de fetch (IP fijada, topes) y no sigue redirecciones. Sin red real: MockTransport."""
import asyncio

import httpx
import pytest

from app.core import safe_fetch as sf
from app.core import telegram as T
from tests.test_new16_correo import DictSecrets

TOKEN = "123456789:" + "A" * 35
SECRETO = "texto privado del usuario"


async def _pub(host):
    return ["93.184.216.34"]


def _cliente(handler):
    return lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=False)


def test_post_cuerpo_fuera_de_la_url_y_ip_fijada():
    vistas = []

    def h(req):
        vistas.append(req)
        return httpx.Response(200, json={"ok": True})
    r = asyncio.run(sf.post("https://api.example.com/x", {"chat_id": 1, "text": SECRETO}, _pub, _cliente(h),
                            allowed_ct=frozenset({"application/json"})))
    req = vistas[0]
    assert r["status"] == 200 and req.method == "POST"
    assert "privado" not in str(req.url) and req.url.query == b""
    assert b"privado" in req.content and req.headers["host"] == "api.example.com" and req.url.host == "93.184.216.34"


def test_post_no_sigue_redirecciones_ni_cuerpo_enorme():
    def h(req):
        return httpx.Response(307, headers={"location": "https://otro.example.com/"})
    with pytest.raises(sf.FetchBlocked, match="redirecci"):
        asyncio.run(sf.post("https://api.example.com/x", {"text": "a"}, _pub, _cliente(h)))
    with pytest.raises(sf.FetchBlocked, match="grande"):
        asyncio.run(sf.post("https://api.example.com/x", {"text": "a" * (sf.MAX_POST_BYTES + 1)}, _pub, _cliente(h)))
    with pytest.raises(sf.FetchBlocked):
        asyncio.run(sf.post("http://127.0.0.1/x", {"text": "a"}, _pub, _cliente(h)))


def test_telegram_sendmessage_texto_no_en_url(tmp_path, monkeypatch):
    capt = {}

    async def fake_post(url, data, **kw):
        capt["url"], capt["data"] = url, data
        return {"body": b'{"ok": true}'}

    async def no_get(*a, **k):
        raise AssertionError("Telegram no debe usar GET con parámetros")
    monkeypatch.setattr(sf, "post", fake_post)
    monkeypatch.setattr(sf, "fetch", no_get)
    c = T.TelegramChannel(tmp_path, secrets_backend=DictSecrets())
    c.set_token(TOKEN)
    assert asyncio.run(c.call("sendMessage", {"chat_id": 111, "text": SECRETO})) == {"ok": True}
    assert SECRETO not in capt["url"] and "?" not in capt["url"] and capt["url"].endswith("/sendMessage")
    assert capt["data"]["text"] == SECRETO
