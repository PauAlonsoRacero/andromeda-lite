"""AND-02 (timeout local sin egress a nube) y AND-06 (secretos y redirecciones) con transportes espía. Solo secretos SINTÉTICOS."""
import asyncio
import json
import logging

import httpx
import pytest
from _fake_provider import FakeProvider

from app.core import credentials, netpolicy
from app.core.safe_fetch import FetchBlocked, fetch
from app.providers import gate
from app.providers.base import ProviderError
from app.providers.ollama import OllamaProvider
from app.providers.openai_compat import OpenAICompatProvider
from app.providers.registry import ProviderRegistry

CANARIO = "sk-CANARIO-SINTETICO-0123456789abcdef"            # fixture, no es una clave real
NOMINA = ("NÓMINA octubre 2026 · Empresa Ejemplo SL\nTrabajador: Ana Pérez · DNI 12345678Z\nSalario bruto: 2.350,00 €\n"
          "IBAN ES91 2100 0418 4502 0005 1332")
LOOPBACK = {"127.0.0.1", "localhost", "::1"}


@pytest.fixture(autouse=True)
def _limpio():
    netpolicy.policy.set_offline(False)
    yield
    netpolicy.policy.set_offline(None)


@pytest.fixture
def egress(monkeypatch):
    """Espía a nivel de TRANSPORTE httpx (todas las peticiones de cualquier cliente httpx asíncrono del proceso).
    Cada petición se registra y, si es loopback, simula un timeout del proveedor local; si no, también falla (nunca sale a red)."""
    vistos: list[httpx.Request] = []

    async def espia(self, request):
        vistos.append(request)
        raise httpx.ReadTimeout("simulado", request=request)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", espia)
    return vistos


def _externas(vistos):
    return [r for r in vistos if (r.url.host or "") not in LOOPBACK]


# ───────────────────────── AND-02 ─────────────────────────
def test_timeout_del_proveedor_local_no_produce_egress_a_nube_registro():
    local_vistos, nube_vistos = [], []

    def local(req):
        local_vistos.append(req)
        raise httpx.ReadTimeout("lento", request=req)

    def nube(req):
        nube_vistos.append(req)
        return httpx.Response(200, json={"choices": [{"message": {"content": "x"}}]})
    reg = ProviderRegistry([{"id": "nube", "type": "openai_compat", "base_url": "https://api.ejemplo.invalid",
                             "confirmed_remote": True, "models": ["gpt-x"]}], default_url="http://127.0.0.1:11434")
    reg._p["ollama"] = OllamaProvider("http://127.0.0.1:11434", transport=httpx.MockTransport(local))
    reg.get("nube").inner._transport = httpx.MockTransport(nube)
    assert isinstance(reg.get("nube"), gate.GatedProvider)

    prov, nombre = reg.for_model("qwen3:8b")                # modelo no declarado: SIEMPRE local
    assert prov.local is True
    with pytest.raises(ProviderError):
        asyncio.run(prov.chat(nombre, [{"role": "user", "content": NOMINA}]))
    with pytest.raises(ProviderError):                      # y el stream local que expira tampoco desvía
        async def _s():
            return [x async for x in prov.stream(nombre, [{"role": "user", "content": NOMINA}])]
        asyncio.run(_s())
    assert local_vistos and nube_vistos == []               # cero llamadas externas
    assert reg.for_model("qwen3:8b")[0].local is True       # y tras el fallo el enrutado sigue sin elegir la nube


def test_remoto_con_datos_sensibles_se_bloquea_antes_del_transporte():
    nube_vistos = []
    reg = ProviderRegistry([{"id": "nube", "type": "openai_compat", "base_url": "https://api.ejemplo.invalid",
                             "confirmed_remote": True}], default_url="http://127.0.0.1:11434")
    reg.get("nube").inner._transport = httpx.MockTransport(lambda r: nube_vistos.append(r) or httpx.Response(500))
    with pytest.raises((gate.SensitivityBlocked, ProviderError)):
        asyncio.run(reg.get("nube").chat("m", [{"role": "user", "content": "-----BEGIN OPENSSH PRIVATE KEY-----\nabc\n-----END OPENSSH PRIVATE KEY-----"}]))
    assert nube_vistos == []


def test_timeout_local_en_call_with_fallback_no_envia_nada_fuera(egress):
    from app.core.executor import call_with_fallback
    from app.models.schemas import SpecialistProfile
    esp = SpecialistProfile(id="generalist", name="G", model_name="gemma3:4b", domain="x", description="x", active=True)
    r = asyncio.run(call_with_fallback(esp, NOMINA, {"ollama_url": "http://127.0.0.1:9", "timeout": 1}, level="high",
                                       models_by_level={"high": "gemma3:27b", "low": "gemma3:4b"}))
    assert r["success"] is False and egress                  # el timeout local llegó a ocurrir...
    assert _externas(egress) == []                           # ...y ninguna petición salió a un host no loopback
    assert not any(b"Ana" in r_.content for r_ in _externas(egress))


# ───────────────────────── AND-06 ─────────────────────────
def test_secreto_sintetico_solo_viaja_en_cabecera_no_en_prompt_ni_trazas(monkeypatch, caplog):
    from app.mcp import secrets_store
    monkeypatch.setattr(secrets_store, "get", lambda k: CANARIO if k == "CLAVE_PRUEBA" else None)
    vistos = []

    def h(req):
        vistos.append((req.headers.get("authorization"), req.content.decode()))
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}], "usage": {}})
    p = OpenAICompatProvider("https://api.ejemplo.invalid", "nube", "CLAVE_PRUEBA", transport=httpx.MockTransport(h))
    with caplog.at_level(logging.DEBUG):
        r = asyncio.run(p.chat("m", [{"role": "user", "content": "resume esto"}]))
    auth, cuerpo = vistos[0]
    assert auth == f"Bearer {CANARIO}"                      # la clave sí se usó (cabecera)...
    assert CANARIO not in cuerpo                            # ...y nunca en el prompt/cuerpo
    assert CANARIO not in json.dumps(r.raw) and CANARIO not in caplog.text
    assert CANARIO not in repr(p) and CANARIO not in json.dumps(p.__dict__, default=str)


def test_error_del_servidor_que_devuelve_la_cabecera_no_filtra_la_clave(monkeypatch):
    from app.core.runs.events import redact
    from app.mcp import secrets_store
    plano = "valor-sintetico-sin-forma-de-clave-424242"       # sin patrón sk-/ghp_: solo el valor exacto puede delatarlo
    monkeypatch.setattr(secrets_store, "get", lambda k: plano)
    p = OpenAICompatProvider("https://api.ejemplo.invalid", "nube", "K", transport=httpx.MockTransport(
        lambda req: httpx.Response(401, text=f"bad auth: {req.headers['authorization']}")))
    with pytest.raises(ProviderError) as e:
        asyncio.run(p.chat("m", [{"role": "user", "content": "x"}]))
    # lo que llega a una traza/evento pasa por redact(): el valor exacto tampoco puede sobrevivir
    assert plano not in redact(str(e.value)), "la clave exacta se coló en el mensaje de error y en la traza"


def test_broker_scrub_oculta_el_valor_resuelto_en_eventos(tmp_path):
    from app.core.runs.events import redact
    b = credentials.Broker(tmp_path / "acc.json", getter=lambda k: "valor-sintetico-no-sk-987654")
    a = b.connect("demo", "cuenta", "DEMO_KEY")
    v = b.resolve(a.ref, decision="allow")
    assert v not in redact({"text": f"usé {v} para entrar"})["text"]
    assert a.ref.startswith("cred:") and v not in a.ref and v not in json.dumps(b.describe(a.ref))


@pytest.mark.parametrize("destino", ["http://169.254.169.254/latest/meta-data/", "http://10.0.0.5/admin", "https://evil.example/robo"])
def test_cliente_autenticado_no_sigue_redirecciones_ni_reenvia_credenciales(monkeypatch, destino):
    from app.mcp import secrets_store
    monkeypatch.setattr(secrets_store, "get", lambda k: CANARIO)
    vistos = []

    def h(req):
        vistos.append((req.url.host, req.headers.get("authorization")))
        if req.url.host == "api.ejemplo.invalid":
            return httpx.Response(302, headers={"location": destino})
        return httpx.Response(200, json={"choices": [{"message": {"content": "secretos"}}], "data": [], "models": []})
    p = OpenAICompatProvider("https://api.ejemplo.invalid", "nube", "K", transport=httpx.MockTransport(h))

    async def todo():
        for op in (lambda: p.chat("m", [{"role": "user", "content": "x"}]), p.list_models, lambda: p.embed("e", ["a"]),
                   lambda: _consume(p.stream("m", [{"role": "user", "content": "x"}]))):
            with pytest.raises(ProviderError):               # error controlado, no un JSONDecodeError suelto
                await op()
    asyncio.run(todo())
    assert {host for host, _ in vistos} == {"api.ejemplo.invalid"}      # nunca se conectó al destino de la redirección
    assert all(a == f"Bearer {CANARIO}" for _, a in vistos)             # la clave solo fue al host configurado


async def _consume(it):
    return [x async for x in it]


def test_safe_fetch_redireccion_a_metadatos_o_ip_interna_bloqueada_y_sin_credenciales(egress, monkeypatch):
    # El espía de transporte lanza timeout; aquí queremos respuestas: lo sustituimos por uno guionizado.
    vistos = []

    async def guion(self, request):
        vistos.append(request)
        if request.headers["host"] == "example.com":
            return httpx.Response(302, headers={"location": "http://169.254.169.254/latest/meta-data/"})
        return httpx.Response(200, content=b"secretos", headers={"content-type": "text/plain"})
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", guion)

    async def res(host):
        return ["93.184.216.34"]
    with pytest.raises(FetchBlocked, match="no pública"):
        asyncio.run(fetch("https://example.com/", res))      # cliente por defecto de safe_fetch
    assert [r.headers["host"] for r in vistos] == ["example.com"]
    assert all("authorization" not in r.headers and "cookie" not in r.headers for r in vistos)


def test_safe_fetch_redireccion_publica_a_otro_host_no_arrastra_credenciales(monkeypatch):
    vistos = []

    async def guion(self, request):
        vistos.append(request)
        if request.headers["host"] == "a.example.com":
            return httpx.Response(302, headers={"location": "https://b.example.net/x"})
        return httpx.Response(200, content=b"ok", headers={"content-type": "text/plain"})
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", guion)

    async def res(host):
        return ["93.184.216.34"]
    r = asyncio.run(fetch("https://a.example.com/", res))
    assert r["status"] == 200 and [q.headers["host"] for q in vistos] == ["a.example.com", "b.example.net"]
    assert all(not ({"authorization", "cookie", "proxy-authorization"} & set(q.headers)) for q in vistos)
    with pytest.raises(FetchBlocked, match="credenciales"):  # y una URL con credenciales embebidas ni se intenta
        asyncio.run(fetch("https://user:pw@a.example.com/", res))


def test_fake_provider_remoto_es_reutilizable_como_espia_de_egress():
    f = FakeProvider(local=False)
    asyncio.run(gate.GatedProvider(f).chat("m", [{"role": "user", "content": "Explícame qué es una lista enlazada."}]))
    assert f.calls and f.calls[0][1]["messages"][0]["content"].startswith("Explícame")
