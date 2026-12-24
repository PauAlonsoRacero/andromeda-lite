"""23-dic: límite, temperatura y filtros de memoria salen de cada modelo; un bucle o un razonamiento sin fin se cortan con motivo."""
from __future__ import annotations

import random
from contextlib import asynccontextmanager

import pytest

from app.memory import embeddings as emb
from app.providers import guarded_stream as gs
from app.providers import ollama_wire


def _alimenta(texto: str, *, loose: bool) -> bool:
    g = gs.LoopGuard(loose=loose)
    return any(g.feed(texto[i:i + 4]) for i in range(0, len(texto), 4))


def test_detecta_repeticion_exacta_y_deja_pasar_texto_variado():
    assert _alimenta("Espera, lo compruebo otra vez: 3 + 4 son 7 y sigue sin cuadrar. " * 60, loose=False)
    r = random.Random(1)
    palabras = "casa perro mesa correr azul rápido tren número agua libro contar suma resta".split()
    assert not _alimenta(" ".join(r.choice(palabras) + str(r.randint(0, 99)) for _ in range(3000)), loose=True)


@pytest.mark.parametrize("codigo", [
    "".join(f'<li class="item"><a href="/p/{i}">Producto {i}</a><span>{i * 3} €</span></li>\n' for i in range(300)),
    "".join(f"| {i} | {i * i} | {i * 7 % 13} |\n" for i in range(600)),
    "-" * 6000, "0, " * 2500,
])
def test_listas_tablas_y_separadores_no_son_un_bucle(codigo):
    assert not _alimenta(codigo, loose=False)


def _ollama(monkeypatch, *respuestas):
    peticiones, cola = [], list(respuestas)

    class R:
        status_code = 200

        def __init__(self, marcos):
            self.marcos = marcos

        def raise_for_status(self):
            return None

    @asynccontextmanager
    async def stream(base, payload, timeout, **k):
        peticiones.append(payload)
        yield R(cola.pop(0))

    async def frames(response, **k):
        for m in response.marcos:
            yield m

    monkeypatch.setattr(ollama_wire, "stream", stream)
    monkeypatch.setattr(ollama_wire, "frames", frames)
    return peticiones


def _idea(t):
    return {"message": {"thinking": t}}


def _texto(t):
    return {"message": {"content": t}}


FIN = {"message": {"content": ""}, "done": True, "done_reason": "stop"}
PIDE = {"model": "qwen3.5:9b", "think": True, "options": {"num_predict": 200}}


async def _todo(payload):
    return [m async for m in gs.frames("http://x", payload, 5)]


async def test_si_solo_piensa_se_repite_sin_razonar_y_hay_respuesta(monkeypatch):
    pide = _ollama(monkeypatch, [_idea(f"idea {i} ") for i in range(500)], [_texto("Son 12."), FIN])
    out = await _todo(PIDE)
    assert [p["think"] for p in pide] == [True, False]
    assert out[-2:] == [_texto("Son 12."), FIN] and len(out) <= 102


async def test_pensar_en_bucle_se_corta_antes_del_presupuesto(monkeypatch):
    pide = _ollama(monkeypatch, [_idea("no cuadra, repito la cuenta entera; ") for _ in range(9000)], [_texto("Listo"), FIN])
    out = await _todo({**PIDE, "options": {"num_predict": 60000}})
    assert len(pide) == 2 and len(out) < 400


async def test_pensar_y_luego_responder_no_se_toca(monkeypatch):
    marcos = [_idea("a ver "), _texto("Hola"), FIN]
    pide = _ollama(monkeypatch, marcos)
    assert await _todo(PIDE) == marcos and len(pide) == 1


async def test_respuesta_en_bucle_termina_con_su_motivo(monkeypatch):
    _ollama(monkeypatch, [_texto("Y así una y otra vez, sin acabar. ") for _ in range(9000)])
    out = await _todo({**PIDE, "think": False})
    assert out[-1] == {"done": True, "done_reason": "loop"} and len(out) < 400


def test_el_presupuesto_para_pensar_deja_sitio_y_tiene_techo():
    assert gs.think_budget({"num_predict": 10_000}) == 5_000
    assert gs.think_budget({"num_predict": 250_000}) == gs.THINK_MAX


def test_sin_temperatura_elegida_manda_la_del_modelo():
    from app.models.schemas import ChatRequest
    from app.providers.inference_tuning import build_options
    p = ChatRequest(prompt="x")
    assert p.temperature is None and p.max_tokens is None
    assert "temperature" not in build_options({"temperature": p.temperature}, vram_gb=24)
    assert build_options({"temperature": 0.0}, vram_gb=24)["temperature"] == 0.0


def test_cada_modelo_de_embeddings_usa_su_filtro_y_uno_sin_medir_el_general():
    assert emb.cutoffs("qwen3-embedding:0.6b", 0.55, 0.72) == (0.33, 0.45)
    assert emb.cutoffs("bge-m3:latest", 0.55, 0.72) == (0.50, 0.58)
    assert emb.cutoffs("qwen3-embedding:8b", 0.55, 0.72) == (0.55, 0.72)
    assert emb.cutoffs("bge-m3", 0.10, 0.72)[0] == 0.10                 # quien pide menos exigencia, la tiene


def test_instrucciones_de_busqueda_de_las_fichas():
    assert emb.spec_for("snowflake-arctic-embed2").query_prefix == "query: "
    assert emb.spec_for("qwen3-embedding:0.6b").query_prefix.endswith("\nQuery:")
