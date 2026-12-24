"""Lote HARNESS-RONDA2 · decisión 1: límite de generación en la APP (num_predict por defecto + tope de pared por llamada).

Evidencia (banco 24-nov): una llamada de mimo-v2.6:9b generó 262 580 tokens en 2 h 15 min. Ahora: 16 000 tokens por respuesta y
10 min por llamada por defecto, configurables (Ajustes y perfil por modelo); sin pasarse del contexto; si se corta, el bucle lo trata
como respuesta truncada (aviso al modelo y al usuario), nunca un cuelgue. Ollama FALSO; nada real.
"""
from __future__ import annotations

import asyncio
import json
import time

import httpx
import pytest


@pytest.fixture(autouse=True)
def _limpio(monkeypatch, tmp_path):
    for v in ("ANDROMEDA_NUM_PREDICT", "ANDROMEDA_MAX_CALL_SECONDS", "ANDROMEDA_KEEP_ALIVE", "ANDROMEDA_STREAM"):
        monkeypatch.setenv(v, "x")                    # así monkeypatch restaura lo que la ruta de Ajustes escriba en el entorno
        monkeypatch.delenv(v)
    monkeypatch.setenv("ANDROMEDA_SINGLE_MODEL", "0")
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    from app.inference.load_profile import PROFILES
    PROFILES.reset()


def test_valores_por_defecto_y_configurables(monkeypatch, tmp_path):
    from app.inference import gen_limits as gl
    r = gl.resolve("m:7b", path=tmp_path / "no.json")
    assert (r["num_predict"], r["max_call_seconds"], r["source"]) == (0, 600, "default")          # 0 = lo que cabe
    monkeypatch.setenv("ANDROMEDA_NUM_PREDICT", "8000")
    monkeypatch.setenv("ANDROMEDA_MAX_CALL_SECONDS", "120")
    r = gl.resolve("m:7b", path=tmp_path / "no.json")
    assert (r["num_predict"], r["max_call_seconds"], r["source"]) == (8000, 120, "settings")
    perfiles = tmp_path / "model_profiles.json"
    perfiles.write_text(json.dumps({"m:7b": {"gen_limits": {"num_predict": 4000, "max_call_seconds": 0}}}), encoding="utf-8")
    r = gl.resolve("m:7b", path=perfiles)
    assert (r["num_predict"], r["max_call_seconds"], r["source"]) == (4000, 0, "model")       # 0 = sin tope de tiempo
    assert gl.resolve("otro:1b", path=perfiles)["num_predict"] == 8000


def test_no_pide_mas_de_lo_que_cabe_en_el_contexto():
    from app.inference import gen_limits as gl
    assert gl.fit_num_predict(16000, num_ctx=8192, prompt_tokens=6000) == 2192
    assert gl.fit_num_predict(16000, num_ctx=32768, prompt_tokens=1000) == 16000
    assert gl.fit_num_predict(16000, num_ctx=4096, prompt_tokens=5000) == 1    # sin sitio: no reservar más contexto para la salida
    assert gl.fit_num_predict(0, num_ctx=4096, prompt_tokens=100) is None                          # 0 = sin límite: no se manda


def test_cuerpo_de_ollama_lleva_num_predict_y_respeta_uno_explicito():
    from app.inference.backend import OllamaBackend
    b = OllamaBackend("http://x", "m:7b", options={"num_ctx": 8192})
    body = b.build_chat_body([{"role": "user", "content": "a" * 3500}], {})
    assert 1 <= body["options"]["num_predict"] <= 8192 - 900
    b2 = OllamaBackend("http://x", "m2:7b", options={"num_ctx": 8192, "num_predict": 300})
    assert b2.build_chat_body([{"role": "user", "content": "hola"}], {})["options"]["num_predict"] == 300


def _patch_http(monkeypatch, handler):
    from app.inference import ollama_http
    real = httpx.AsyncClient
    monkeypatch.setattr(ollama_http, "session", lambda *a, **k: real(transport=httpx.MockTransport(handler), base_url="http://x"))


class _Lento(httpx.AsyncByteStream):
    async def __aiter__(self):
        for i in range(10_000):
            yield (json.dumps({"message": {"content": f"t{i} "}, "done": False}) + "\n").encode()
            await asyncio.sleep(0.01)

    async def aclose(self):
        pass


def test_stream_desbocado_se_corta_limpio_por_tiempo(monkeypatch):
    from app.inference.backend import OllamaBackend
    monkeypatch.setenv("ANDROMEDA_MAX_CALL_SECONDS", "0.3")
    _patch_http(monkeypatch, lambda req: httpx.Response(200, stream=_Lento()))
    trozos = []
    t0 = time.monotonic()
    r = asyncio.run(OllamaBackend("http://x", "m:7b").chat([{"role": "user", "content": "hola"}], {"on_delta": trozos.append}))
    assert time.monotonic() - t0 < 3
    assert r.usage.get("truncated") == "time" and r.content.startswith("t0 ") and r.tool_calls == []


def test_sin_stream_se_corta_por_tiempo_sin_colgarse(monkeypatch):
    from app.inference.backend import OllamaBackend
    monkeypatch.setenv("ANDROMEDA_MAX_CALL_SECONDS", "0.2")
    monkeypatch.setenv("ANDROMEDA_STREAM", "0")

    async def lento(req):
        await asyncio.sleep(5)
        return httpx.Response(200, json={"message": {"content": "tarde"}, "done": True})
    _patch_http(monkeypatch, lento)
    t0 = time.monotonic()
    r = asyncio.run(OllamaBackend("http://x", "m:7b").chat([{"role": "user", "content": "hola"}], {}))
    assert time.monotonic() - t0 < 3 and r.usage.get("truncated") == "time"


def test_done_reason_length_se_marca_como_truncada(monkeypatch):
    from app.inference.backend import OllamaBackend
    monkeypatch.setenv("ANDROMEDA_STREAM", "0")
    _patch_http(monkeypatch, lambda req: httpx.Response(200, json={"message": {"content": "mitad"}, "done": True, "done_reason": "length",
                                                                   "eval_count": 16000}))
    r = asyncio.run(OllamaBackend("http://x", "m:7b").chat([{"role": "user", "content": "hola"}], {}))
    assert r.usage.get("truncated") == "length"


def _loop(respuestas, tool_mode="native"):
    from tests.test_lote_harness_r2_tool_calling import loop_falso
    return loop_falso(respuestas, tool_mode=tool_mode)


def test_bucle_avisa_al_modelo_una_vez_y_luego_entrega_con_aviso_al_usuario():
    from app.agent.loop import ModelReply
    loop, vistos = _loop([ModelReply(content="Empiezo el informe largo...", usage={"done_reason": "length", "truncated": "length"}),
                          ModelReply(content="Sigo y sigo...", usage={"done_reason": "length", "truncated": "length"})])
    res = asyncio.run(loop.run([{"role": "user", "content": "escribe un informe"}]))
    assert any("se cortó" in str(m.get("content")) for m in vistos[1] if m.get("role") == "user")
    avisos = [e for e in res.events if e.get("type") == "warning" and e.get("key") == "generation_truncated"]
    assert len(avisos) == 2
    assert "Sigo y sigo" in res.text and "límite de generación" in res.text
    assert res.rounds == 2


def test_bucle_structured_truncado_no_ejecuta_llamadas_a_medias():
    from app.agent.loop import ModelReply
    roto = '{"message": "voy", "tool_calls": [{"name": "write_file", "arguments": {"path": "a.txt", "content": "xxxx'
    loop, vistos = _loop([ModelReply(content=roto, usage={"truncated": "time"}),
                          ModelReply(content='{"message": "hecho", "tool_calls": []}')], tool_mode="structured")
    res = asyncio.run(loop.run([{"role": "user", "content": "escribe a.txt"}]))
    assert res.text == "hecho"
    assert not any(e.get("type") == "tool_result" for e in res.events)


def test_ajustes_http_keep_alive_incluye_limites(monkeypatch, tmp_path):
    from tests.test_desktop_path import _client
    c = _client(tmp_path, monkeypatch)
    d = c.get("/api/settings/keep-alive").json()
    assert d["num_predict"] == 0 and d["max_call_seconds"] == 600
    r = c.put("/api/settings/keep-alive", json={"num_predict": 8000, "max_call_seconds": 300})
    assert r.status_code == 200, r.text
    d = c.get("/api/settings/keep-alive").json()
    assert (d["num_predict"], d["max_call_seconds"], d["keep_alive"]) == (8000, 300, "30m")
    r = c.put("/api/settings/keep-alive", json={"num_predict": -5})
    assert r.status_code == 400 and r.json().get("error_key") == "err.gen_limit_invalid"
    r = c.put("/api/settings/keep-alive", json={"keep_alive": "5m"})                  # lo de siempre sigue funcionando
    assert r.status_code == 200 and c.get("/api/settings/keep-alive").json()["num_predict"] == 8000
