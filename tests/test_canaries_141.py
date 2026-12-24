"""Fase 2.3 — canarios tipados de compactación y /compact manual."""
import asyncio

from app.agent.loop import ModelReply
from app.context import canaries as cn
from app.context.compact import SUMMARY_MARK, compact_messages, manual_compact


def run(c):
    return asyncio.run(c)


def U(t):
    return {"role": "user", "content": t}


def A(t):
    return {"role": "assistant", "content": t}


CONVO = [
    U("Siempre responde en catalán y nunca uses emojis."),
    A("Entendido."),
    U("Hemos decidido usar PostgreSQL 16 para la base de datos."),
    A("Perfecto, lo anoto."),
    U("El informe tiene un límite de 3 páginas como máximo."),
    {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "write_file", "arguments": {"path": "docs/informe.md", "content": "x"}}}]},
    {"role": "tool", "tool_name": "write_file", "content": "ok"},
    U("¿Y el color?"),
    A("Azul."),
    U("sigamos"), A("vale"), U("otra cosa"), A("claro"),
]


def test_se_extraen_los_cuatro_tipos():
    c = cn.extract(CONVO)
    por = {k: [x.text for x in c if x.kind == k] for k in ("rule", "path", "decision", "constraint")}
    assert any("catalán" in t for t in por["rule"]) and por["path"] == ["docs/informe.md"]
    assert any("PostgreSQL 16" in t for t in por["decision"]) and any("3 páginas" in t for t in por["constraint"])
    assert not any("?" in x.text for x in c)                      # las preguntas no son canarios


def test_un_resumen_flojo_pierde_canarios_y_la_reparacion_los_devuelve():
    c = cn.extract(CONVO)
    malo = f"{SUMMARY_MARK}\nSe habló de varias cosas."
    chk = cn.check(malo, c)
    assert chk["recall"] < 0.5 and chk["missing"]
    assert cn.check(cn.repair(malo, chk["missing"]), c)["recall"] == 1.0


def test_compact_messages_garantiza_los_canarios_aunque_el_resumidor_los_pierda():
    async def resumidor(prev, new):
        return "Resumen vago sin detalles."
    nuevos, info = run(compact_messages(CONVO, store=None, conv="c", keep_recent=3, summarizer=resumidor))
    bloque = next(m for m in nuevos if SUMMARY_MARK in m["content"])["content"]
    assert info["canary_recall"] < 1.0 and info["canaries_repaired"] >= 1                # se mide el resumen SIN reparar
    assert "PostgreSQL 16" in bloque and "3 páginas" in bloque and "docs/informe.md" in bloque and "catalán" in bloque
    assert cn.check(bloque, cn.extract(CONVO[:-3]))["recall"] == 1.0


def test_resumidor_bueno_no_repara_nada():
    async def resumidor(prev, new):
        return "Usar PostgreSQL 16; informe de 3 páginas como máximo."
    # los fragmentos literales ya están en el bloque por «fijadas»/«datos»; el resumen bueno no añade ruido de reparación de decisión/restricción
    _, info = run(compact_messages(CONVO, store=None, conv="c", keep_recent=3, summarizer=resumidor))
    assert info["canaries_repaired"] <= 2


def test_compact_manual_con_instrucciones_las_pasa_al_resumidor_y_solo_resume_lo_nuevo():
    prompts = []

    async def chat(msgs, opts):
        prompts.append(msgs[-1]["content"])
        return ModelReply("Resumen centrado.")
    nuevos, info = run(manual_compact(CONVO, chat=chat, store=None, conv="c", instructions="las decisiones de base de datos"))
    assert "Céntrate especialmente en: las decisiones de base de datos" in prompts[0] and info["compacted"]
    assert len(nuevos) < len(CONVO)


def test_compact_manual_sin_nada_que_resumir_no_toca_la_conversacion():
    corto = [U("hola"), A("hola")]
    nuevos, info = run(manual_compact(corto, chat=lambda *a: None, store=None, conv="c"))
    assert nuevos == corto and info["compacted"] is False


def test_api_compact_valida_la_entrada(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    from fastapi.testclient import TestClient

    from app import create_app
    with TestClient(create_app()) as c:
        assert c.post("/api/agent/compact", json={"messages": "x", "model": "m"}).status_code == 400
        assert c.post("/api/agent/compact", json={"messages": [], "model": ""}).status_code == 400
