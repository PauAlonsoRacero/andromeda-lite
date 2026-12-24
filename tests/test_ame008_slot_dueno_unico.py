"""AME-008: la generación streaming vive dentro del turno del endpoint; un solo dueño, sin deadlock al anidar."""
import asyncio

from tests.test_ame_comun_stream_fake import fake_mcp, fake_session, lineas, run_stream

from app.inference import single_model as sm

CFG = {"ollama_url": "http://127.0.0.1:1", "timeout": 5}


def _sin_red(monkeypatch):
    async def loaded(base):
        return {"llms": [], "embeddings": [], "available": True, "status": 200, "reason": ""}
    monkeypatch.setattr(sm, "loaded", loaded)
    monkeypatch.setenv("ANDROMEDA_SINGLE_MODEL", "1")
    sm._last_ok.clear()


def test_anidado_no_se_bloquea(monkeypatch):
    _sin_red(monkeypatch)

    async def main():
        async with sm.generation_slot("http://x:1", "m"):
            assert sm.holds("http://x:1")
            await asyncio.wait_for(sm.ensure("http://x:1", "m", force=True), 1)
            await asyncio.wait_for(sm.ensure_logged("http://x:1", "m"), 1)
            async with sm.generation_slot("http://x:1", "m"):
                pass
            assert sm._gen_lock("http://x:1").locked()
        assert not sm._gen_lock("http://x:1").locked() and not sm.holds("http://x:1")
    asyncio.run(main())


def test_streaming_directo_mantiene_el_candado_durante_el_http(monkeypatch):
    _sin_red(monkeypatch)
    visto = {}

    def en_post():
        visto["lock"] = sm._gen_lock(CFG["ollama_url"]).locked()
        visto["dueno"] = sm.holds(CFG["ollama_url"])
    fake_session(monkeypatch, lineas(["hola"]), alerta=en_post)
    trozos, _ = run_stream("hola", CFG)
    assert visto == {"lock": True, "dueno": True} and "".join(trozos) == "hola"


def _stream_y_candado(prompt, cfg):
    """Recorre el stream y devuelve (trozos, final, ¿candado libre al terminar?) dentro del MISMO bucle."""
    from app.core.streaming import staircase_stream
    from tests.test_ame_comun_stream_fake import spec

    async def main():
        trozos, final = [], None
        async for ch in staircase_stream(spec(), prompt, cfg, "r1"):
            if ch.get("is_final"):
                final = ch
            elif ch.get("content"):
                trozos.append(ch["content"])
        return trozos, final, not sm._gen_lock(cfg["ollama_url"]).locked()
    return asyncio.run(main())


def test_rama_mcp_dentro_del_turno_y_ensure_interno_no_bloquea(monkeypatch):
    _sin_red(monkeypatch)
    visto = {}

    async def swt(self, *, on_token, **kw):
        visto["dueno"] = sm.holds(CFG["ollama_url"])
        await asyncio.wait_for(sm.ensure_logged(CFG["ollama_url"], "qwen3:14b"), 1)      # lo que hace el ejecutor real
        await on_token("ok")
        return "ok", []
    mcp = fake_mcp(monkeypatch, swt)
    trozos, final, libre = _stream_y_candado("qué hora es", {**CFG, "mcp_manager": mcp})
    assert visto == {"dueno": True} and "".join(trozos) == "ok" and libre


def test_candado_liberado_tras_error_en_stream(monkeypatch):
    _sin_red(monkeypatch)

    def falla():
        raise RuntimeError("caído")
    fake_session(monkeypatch, lineas(["x"]), alerta=falla)
    _, final, libre = _stream_y_candado("hola", CFG)
    assert final["metadata"]["error"] and libre
