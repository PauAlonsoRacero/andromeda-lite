"""§4.6 — extractor con modelo pequeño en segundo plano: esquema, umbral, filtros, origen «ai» y deshacer."""
import asyncio

import pytest

from app.agent.loop import ModelReply
from app.memory import llm_extractor as lx
from app.memory.profile import MemoryProfile
from app.memory.store import SemanticMemoryStore


def run(c):
    return asyncio.run(c)


def test_parse_acepta_json_con_vallas_y_descarta_lo_malo():
    raw = '```json\n{"facts":[{"text":"Estudia ASIR en Monlau","topic":"estudios","confidence":0.9},' \
          '{"text":"Quizá se mude","topic":"otro","confidence":0.4},' \
          '{"text":"Hoy tiene examen","topic":"otro","confidence":0.95},' \
          '{"text":"x","topic":"otro","confidence":0.9},' \
          '{"text":"Vive en Badalona","topic":"inventado","confidence":"alta"},' \
          '{"text":"Estudia ASIR en Monlau","topic":"estudios","confidence":0.8}]}\n```'
    f = lx.parse_reply(raw)
    assert f == [{"text": "Estudia ASIR en Monlau", "topic": "estudios", "confidence": 0.9}]


@pytest.mark.parametrize("raw", ["", "no sé", "[]", '{"facts": 3}', '{"facts": [1, "a"]}', "{roto"])
def test_parse_basura_no_lanza(raw):
    assert lx.parse_reply(raw) == []


def test_parse_limita_a_tres():
    items = ",".join(f'{{"text":"Hecho número {i} largo","topic":"otro","confidence":0.9}}' for i in range(6))
    assert len(lx.parse_reply('{"facts":[' + items + ']}')) == lx.MAX_FACTS


def test_modelo_pequeno_solo_si_esta_instalado():
    assert lx.pick_small_model(["llama3.1:70b", "nomic-embed-text:latest"]) is None
    assert lx.pick_small_model(["llama3.1:70b", "llama3.2:3b", "qwen3:4b"]) == "qwen3:4b"
    assert lx.pick_small_model(["llama3.2:3b"], forced="otro:7b") is None
    assert lx.pick_small_model(["llama3.2:3b"], forced="LLAMA3.2:3b") == "llama3.2:3b"


def test_should_run_salta_mensajes_cortos_y_preguntas():
    assert not lx.should_run("hola")
    assert not lx.should_run("¿Cuál es la capital de Francia, por favor?")
    assert lx.should_run("Estoy preparando el acceso a un grado superior en Monlau")


def _fixtures(tmp_path):
    prof = MemoryProfile(tmp_path / "perfil.json")
    store = SemanticMemoryStore(str(tmp_path / "m.db"), "http://127.0.0.1:9")      # sin Ollama: memoria por palabras
    return prof, store


def _todos(store):
    return run(store.list_all())


def chat_con(json_text, vistos=None):
    async def chat(messages, opts):
        if vistos is not None:
            vistos.append((messages, opts))
        return ModelReply(json_text)
    return chat


def test_guarda_como_ia_con_confianza_y_se_puede_deshacer(tmp_path):
    prof, store = _fixtures(tmp_path)
    vistos = []
    chat = chat_con('{"facts":[{"text":"Estudia ASIR en Monlau","topic":"estudios","confidence":0.92}]}', vistos)
    n = run(lx.run_background(chat=chat, user_msg="Estoy cursando ASIR en Monlau y busco prácticas", store=store,
                              profile=prof, allow_sensitive=True))
    assert n == 1
    assert vistos[0][1]["format"] == lx.SCHEMA                      # salida con esquema
    fila = next(f for f in _todos(store) if "ASIR" in f["content"])
    assert fila["origin"] == "ai" and fila["confidence"] == pytest.approx(0.92)
    assert "ai" in prof.get()["origin"].values()
    log = store.history(10)
    entrada = next(e for e in log if e["by"] == "extractor-llm")
    assert store.undo(entrada["id"])
    assert not any("ASIR" in f["content"] for f in _todos(store))


def test_respeta_el_filtro_de_sensibles(tmp_path):
    prof, store = _fixtures(tmp_path)
    chat = chat_con('{"facts":[{"text":"Tiene diabetes tipo 2","topic":"otro","confidence":0.99}]}')
    n = run(lx.run_background(chat=chat, user_msg="Me han diagnosticado diabetes tipo 2 hace poco tiempo", store=store,
                              profile=prof, allow_sensitive=False))
    assert n == 0


def test_un_fallo_del_modelo_no_rompe_nada(tmp_path):
    prof, store = _fixtures(tmp_path)

    async def chat(messages, opts):
        raise RuntimeError("Ollama caído")
    assert run(lx.run_background(chat=chat, user_msg="Trabajo de técnico de sistemas en una empresa de Badalona",
                                 store=store, profile=prof, allow_sensitive=True)) == 0
    assert lx._pending == 0                                          # el contador se libera siempre


def test_mensaje_corto_ni_llama_al_modelo(tmp_path):
    prof, store = _fixtures(tmp_path)
    vistos = []
    assert run(lx.run_background(chat=chat_con("{}", vistos), user_msg="vale", store=store, profile=prof,
                                 allow_sensitive=True)) == 0 and not vistos


def test_el_flag_esta_apagado_por_defecto():
    from app.core.flags import _DEFAULTS
    assert _DEFAULTS["andromeda_mem_llm_extract"] is False


def test_el_chat_lanza_la_tarea_solo_con_el_flag_y_con_modelo_instalado(tmp_path, monkeypatch):
    from types import SimpleNamespace

    import app.agent.ollama_chat as oc
    import app.routes.chat as rc
    from app.memory import embeddings as emb

    prof, store = _fixtures(tmp_path)
    llamadas = []

    async def instalados(self):
        return ["llama3.2:3b"]
    monkeypatch.setattr(emb.EmbedClient, "list_installed", instalados)
    monkeypatch.setattr(oc, "make_chat", lambda base, modelo, **k: (llamadas.append(modelo),
                        chat_con('{"facts":[{"text":"Vive en Badalona desde siempre","topic":"ubicacion","confidence":0.9}]}'))[1])
    req = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(memory_store=store)))
    cr = SimpleNamespace(prompt="Llevo toda la vida viviendo en Badalona, cerca del mar")
    settings = SimpleNamespace(ollama_base_url="http://127.0.0.1:9")

    async def main():
        rc._lanzar_extraccion_llm(req, cr, settings, prof, lambda s, k: True)
        await asyncio.gather(*list(rc._TAREAS_EXTRACTOR))
    run(main())
    assert llamadas == ["llama3.2:3b"] and any("Badalona" in f["content"] for f in _todos(store))
