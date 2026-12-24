"""«Usado en esta sesión»: el backend informa de lo que de verdad entró en el prompt (webs, perfil de memoria)."""
import asyncio

from app.core import prompt_builder as pb


def test_web_results_dejan_las_fuentes_y_solo_http():
    p = pb.PromptParts(message="x")
    pb.add_web_results(p, [
        {"title": "A", "snippet": "s", "url": "https://a.es/1"},
        {"title": "Mala", "snippet": "s", "url": "javascript:alert(1)"},
        {"title": "Sin", "snippet": "s", "url": ""},
    ])
    assert p.meta["web_used"] is True
    assert p.meta["web_sources"] == [{"title": "A", "url": "https://a.es/1"}]


def test_pagina_compartida_cuenta_como_fuente():
    p = pb.PromptParts(message="x")
    pb.add_web_page(p, {"url": "https://b.es/p", "title": "B", "text": "t"})
    assert p.meta["web_sources"] == [{"title": "B", "url": "https://b.es/p"}]


def test_perfil_de_memoria_se_marca_y_en_incognito_no():
    class Prof:
        def render(self):
            return "Se llama Pau"

    p = pb.PromptParts(message="hola")
    asyncio.run(pb.add_memory_async(p, "hola", Prof(), None, incognito=False))
    assert p.meta.get("memory_profile") is True
    q = pb.PromptParts(message="hola")
    asyncio.run(pb.add_memory_async(q, "hola", Prof(), None, incognito=True))
    assert "memory_profile" not in q.meta


def test_el_chat_publica_las_nuevas_claves_en_la_metadata():
    src = (__import__("pathlib").Path(__file__).parent.parent / "backend/app/routes/chat.py").read_text(encoding="utf-8")
    for k in ('meta["web_sources"]', 'meta["memory_profile"]', 'meta["project_used"]'):
        assert k in src
