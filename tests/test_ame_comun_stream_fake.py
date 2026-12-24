"""Ayudas comunes (no son tests) para los tests AME-005..009 del camino streaming."""
import asyncio
import json
import logging
import types

logging.disable(logging.CRITICAL)


def spec():
    from app.specialists.registry import SpecialistRegistry
    reg = SpecialistRegistry("config/specialists.yaml")
    reg.set_available_models(["qwen3:14b"])
    return [s for s in reg.get_all() if s.model_name][:1]


def run_stream(prompt, config):
    from app.core.streaming import staircase_stream

    async def main():
        trozos, final = [], None
        async for ch in staircase_stream(spec(), prompt, config, "r1"):
            if ch.get("is_final"):
                final = ch
            elif ch.get("content"):
                trozos.append(ch["content"])
        return trozos, final
    return asyncio.run(main())


def lineas(trozos, eval_count=None, eval_duration=None):
    out = [json.dumps({"message": {"content": t}, "done": False}) for t in trozos]
    done = {"message": {"content": ""}, "done": True}
    if eval_count is not None:
        done.update(eval_count=eval_count, prompt_eval_count=3)
    if eval_duration is not None:
        done["eval_duration"] = eval_duration
    return out + [json.dumps(done)]


def fake_session(monkeypatch, filas, alerta=None):
    """Sustituye ollama_http.session por un servidor falso que sirve `filas`; `alerta()` se llama dentro del POST."""
    from app.inference import ollama_http

    class Resp:
        status_code = 200

        def raise_for_status(self): pass

        async def aread(self): return b""

        async def aiter_lines(self):
            for f in filas:
                await asyncio.sleep(0)
                yield f

    class Stream:
        async def __aenter__(self):
            if alerta:
                alerta()
            return Resp()

        async def __aexit__(self, *a): return False

    class Client:
        def stream(self, *a, **k): return Stream()

    class Sess:
        async def __aenter__(self): return Client()

        async def __aexit__(self, *a): return False
    monkeypatch.setattr(ollama_http, "session", lambda: Sess())


def fake_mcp(monkeypatch, stream_with_tools):
    import app.core.model_catalog as mc
    import app.mcp.executor as mx
    monkeypatch.setattr(mx.MCPExecutor, "stream_with_tools", stream_with_tools)
    monkeypatch.setattr(mc, "supports_tools", lambda m: True)
    herramienta = types.SimpleNamespace(name="get_current_time", description="Get the current time in a timezone", server_id="time")
    return types.SimpleNamespace(tools=[herramienta], has_external_tools=True)
