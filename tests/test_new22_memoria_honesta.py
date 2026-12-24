"""NEW-22 — distinguir memoria vacía (no_match), omitida (skipped), no disponible (unavailable) y parcial (partial).

Contrato único `app.memory.recall`: estado + reason_code saneado + alcance + query_ref + complete + retryable. Lo usan el
almacén de memoria, la herramienta del agente, las rutas de memoria y RAG y el constructor del prompt."""
import asyncio
import json

import pytest

from app.memory import embeddings as emb
from app.memory import store as S
from app.memory.recall import STATUSES, RecallList, RecallResult, found_or_empty, query_ref, status_of


def run(c):
    return asyncio.run(c)


@pytest.fixture
def store(tmp_path):
    s = S.SemanticMemoryStore(db_path=str(tmp_path / "memory.db"), ollama_url="http://127.0.0.1:1")
    yield s
    s.close()


# ── contrato ────────────────────────────────────────────────────────────────
def test_contrato_tiene_los_cinco_estados_y_campos():
    assert set(STATUSES) == {"found", "no_match", "skipped", "unavailable", "partial"}
    rr = RecallResult("unavailable", [], "store_degraded", "project:p1", query_ref("hola"), False, True)
    m = rr.meta()
    assert set(m) >= {"status", "reason_code", "scope", "query_ref", "complete", "retryable"}
    assert m["query_ref"].startswith("q_") and "hola" not in m["query_ref"]          # referencia sin el texto
    with pytest.raises(ValueError):
        RecallResult("vacio")


def test_reason_code_saneado_sin_rutas_ni_excepciones():
    rr = RecallResult("unavailable", [], "/home/u/.andromeda/memory.db: OperationalError('disk I/O')")
    assert all(ch.isalnum() or ch == "_" for ch in rr.reason_code) and len(rr.reason_code) <= 40
    assert "/" not in rr.reason_code and "'" not in rr.reason_code


def test_no_match_exige_consulta_completa():
    assert found_or_empty([], complete=True).status == "no_match"
    assert found_or_empty([], complete=True).absent
    inc = found_or_empty([], complete=False, reason="semantic_timeout", retryable=True)
    assert inc.status == "partial" and not inc.absent and inc.retryable


def test_compatibilidad_recalllist_se_comporta_como_lista():
    r = RecallList([{"id": "1", "content": "x"}])
    assert r == [{"id": "1", "content": "x"}] and len(r) == 1 and json.loads(json.dumps(r))[0]["id"] == "1"
    assert status_of(r).status == "found" and status_of([]) is None


# ── almacén ─────────────────────────────────────────────────────────────────
def test_indice_caido_no_es_vacio(store):
    run(store.add_fact("Mi gato se llama Nube"))
    store.degraded = True
    res = run(store.search("gato", k=3))
    assert res == [] and res.recall.status == "unavailable" and res.recall.reason_code == "store_degraded"
    rr = run(store.search_status("gato"))
    assert rr.status == "unavailable" and rr.retryable and not rr.absent
    assert "NO pude consultar" in rr.explain()


def test_busqueda_completa_vacia_es_sin_coincidencias_en_el_alcance(store):
    run(store.add_fact("Mi gato se llama Nube"))
    rr = run(store.search_status("zanahoria", scope="project:p1"))
    assert rr.status == "no_match" and rr.complete and rr.scope == "project:p1"
    assert "Sin coincidencias en el alcance consultado (project:p1)" in rr.explain()


def test_timeout_con_datos_es_parcial(store):
    async def rapido(texts, kind="document"):
        return [emb.normalize([1.0, 0.5, 0.25, 0.1]) for _ in texts]
    store.embed.embed_batch = rapido
    run(store.add_fact("Mi gato se llama Nube"))

    async def lento(texts, kind="document"):
        await asyncio.sleep(2)
        return [None for _ in texts]
    store.embed.embed_batch = lento
    rr = run(store.search_status("gato Nube", embed_timeout=0.05))
    assert rr.status == "partial" and rr.reason_code == "semantic_timeout" and not rr.complete and rr.retryable
    assert any("Nube" in h["content"] for h in rr.items)                          # lo encontrado por palabras se usa


def test_consulta_vacia_es_omitida(store):
    rr = run(store.search_status("   "))
    assert rr.status == "skipped" and not rr.absent


def test_privacidad_el_alcance_no_revela_otros_proyectos(store):
    run(store.add_fact("El cliente de Acme paga en 60 días", scope="project:acme"))
    rr = run(store.search_status("cliente Acme paga", scope="project:otro"))
    assert rr.status == "no_match" and rr.items == [] and rr.scope == "project:otro"
    assert "acme" not in json.dumps(rr.meta()).lower()


# ── herramienta del agente ─────────────────────────────────────────────────
def _tool_ctx(store, **extra):
    from app.agent.tools import ToolContext
    return ToolContext(workspace=None, extra={"memory_store": store, **extra})


def test_herramienta_memory_search_dice_no_pude_consultar(store):
    from app.agent.memory_tools import _t_search
    store.degraded = True
    out = _t_search(_tool_ctx(store), {"query": "gato"})
    assert "[memoria: unavailable]" in out and "sin coincidencias" not in out.lower()


def test_herramienta_memory_search_sin_coincidencias_completa(store):
    from app.agent.memory_tools import _t_search
    run(store.add_fact("Mi gato se llama Nube"))
    out = _t_search(_tool_ctx(store), {"query": "zanahoria"})
    assert "búsqueda fue completa" in out


# ── prompt ──────────────────────────────────────────────────────────────────
def test_prompt_avisa_si_la_memoria_no_estaba_disponible(store):
    from app.core import prompt_builder as pb
    store.degraded = True
    parts = pb.PromptParts()
    run(pb.add_memory_async(parts, "¿cómo se llama mi gato?", None, store, False))
    assert parts.meta["memory_status"] == "unavailable"
    assert "NO pude consultar" in parts.memory


def test_prompt_fallo_inesperado_no_es_vacio():
    from app.core import prompt_builder as pb

    class Roto:
        async def search_status(self, q, k=3):
            raise RuntimeError("boom")
    parts = pb.PromptParts()
    run(pb.add_memory_async(parts, "¿cómo se llama mi gato?", None, Roto(), False))
    assert parts.meta["memory_status"] == "unavailable" and "NO pude consultar" in parts.memory


def test_prompt_incognito_y_generica_son_omitidas(store):
    from app.core import prompt_builder as pb
    p1, p2 = pb.PromptParts(), pb.PromptParts()
    run(pb.add_memory_async(p1, "¿cómo se llama mi gato?", None, store, True))
    run(pb.add_memory_async(p2, "hola", None, store, False))
    assert p1.meta["memory_status"] == "skipped" and p2.meta["memory_status"] == "skipped"


def test_prompt_omision_por_presupuesto_es_omitida():
    from app.core import prompt_builder as pb
    parts = pb.PromptParts()
    parts.memory = "RECUERDOS RELEVANTES:\n" + "- dato largo " * 4000
    parts.meta.update({"memory_status": "found", "num_ctx": 512})
    parts.render()
    assert parts.meta["memory_status"] in ("skipped", "partial") and parts.meta["memory_reason"] == "budget"


def test_documentos_indice_caido_en_el_prompt():
    from app.core import prompt_builder as pb

    class Roto:
        def query(self, q, k=3):
            raise OSError("índice corrupto")
    parts = pb.PromptParts()
    pb.add_documents(parts, "presupuesto", Roto(), False)
    assert parts.meta["rag_status"] == "unavailable"


# ── rutas HTTP ──────────────────────────────────────────────────────────────
def _client(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    from fastapi.testclient import TestClient
    from app import create_app
    return TestClient(create_app())


def test_http_memory_search_estado(tmp_path, monkeypatch):
    with _client(tmp_path, monkeypatch) as c:
        st = c.app.state.memory_store
        r = c.get("/api/memory/search", params={"q": "zanahoria"}).json()
        assert r["status"] == "no_match" and r["complete"] is True and r["results"] == [] and "count" in r
        st.degraded = True
        r = c.get("/api/memory/search", params={"q": "zanahoria"}).json()
        assert r["status"] == "unavailable" and r["reason_code"] == "store_degraded" and r["retryable"] is True
        assert c.get("/api/memory/search", params={"q": "x", "scope": "../../etc"}).status_code == 422


def test_http_rag_query_estado(tmp_path, monkeypatch):
    with _client(tmp_path, monkeypatch) as c:
        idx = c.app.state.rag_index
        r = c.get("/api/rag/query", params={"q": "zanahoria"}).json()
        assert r["status"] == "no_match" and r["results"] == []                   # consulta completa
        assert c.get("/api/rag/query", params={"q": ""}).json()["status"] == "skipped"

        def roto(q, k=4):
            raise OSError("/ruta/secreta corrupta")
        monkeypatch.setattr(idx, "query", roto)
        r = c.get("/api/rag/query", params={"q": "zanahoria"}).json()
        assert r["status"] == "unavailable" and r["reason_code"] == "query_failed" and "secreta" not in json.dumps(r)
        c.app.state.rag_index = None
        r = c.get("/api/rag/query", params={"q": "zanahoria"})
        assert r.status_code == 503 and r.json()["status"] == "unavailable"


def test_herramienta_rag_indice_caido_no_es_sin_documentos(monkeypatch):
    from app.agent import rag_tools as rt
    from app.agent.tools import ToolContext

    def roto(ctx):
        raise OSError("caído")
    monkeypatch.setattr(rt, "_index", roto)
    out = rt._t_search(ToolContext(workspace=None, extra={"project_id": "p1"}), {"query": "contrato"})
    assert "[documentos: unavailable]" in out and "no hay base documental" not in out
