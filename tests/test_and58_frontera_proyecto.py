"""AND-58 — el proyecto es frontera de contexto: borrarlo purga memoria, wiki, memoria de proyecto y vectores."""
import asyncio

import pytest

from app.core import project_memory as pm
from app.core import project_store as ps
from app.core import projects as pj
from app.memory import store as S
from app.memory import wiki


def run(c):
    return asyncio.run(c)


@pytest.fixture
def entorno(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    s = S.SemanticMemoryStore(db_path=str(tmp_path / "m.db"), ollama_url="http://127.0.0.1:1")
    yield tmp_path, s
    s.close()


def _proyecto(pid):
    ps.create({"id": pid, "name": pid})


def _paginas(data_dir, *scopes):
    wiki._save_pages(data_dir, [{"id": f"p{i}", "kind": "k", "title": "t", "scope": sc, "body": "b", "sources": [], "status": "published"}
                                for i, sc in enumerate(scopes)])


def test_borrar_proyecto_purga_memoria_wiki_y_memoria_de_proyecto(entorno):
    data, mem = entorno
    _proyecto("proyecto-aaa1")
    _proyecto("proyecto-bbb2")
    run(mem.add_fact("el contrato de A vence en mayo", decide=False, scope="project:proyecto-aaa1"))
    run(mem.add_fact("el contrato de B vence en junio", decide=False, scope="project:proyecto-bbb2"))
    run(mem.add_fact("vivo en badalona", decide=False))
    _paginas(data, "project:proyecto-aaa1", "project:proyecto-bbb2", "global")
    pm.write("proyecto-aaa1", "nota de A")
    pm.write("proyecto-bbb2", "nota de B")
    assert ps.delete("proyecto-aaa1", mem) is True
    textos = {r["content"] for r in run(mem.list_all(limit=100, include_superseded=True))}
    assert textos == {"el contrato de B vence en junio", "vivo en badalona"}
    assert {p["scope"] for p in wiki.pages(data)} == {"project:proyecto-bbb2", "global"}
    assert pm.read("proyecto-aaa1") == "" and pm.read("proyecto-bbb2").strip() == "nota de B"
    assert ps.get("proyecto-aaa1") is None and ps.get("proyecto-bbb2") is not None


def test_borrar_proyecto_purga_vectores_evidencias_y_log(entorno):
    data, mem = entorno
    _proyecto("proyecto-aaa1")
    mid = run(mem.add_fact("dato privado del proyecto", decide=False, scope="project:proyecto-aaa1"))
    ps.delete("proyecto-aaa1", mem)
    with mem._lock:
        c = mem._db()
        assert c.execute("SELECT COUNT(*) FROM memories").fetchone()[0] == 0
        assert c.execute("SELECT COUNT(*) FROM memory_evidence WHERE mem_id=?", (mid,)).fetchone()[0] == 0
        assert c.execute("SELECT COUNT(*) FROM memory_log WHERE mem_id=?", (mid,)).fetchone()[0] == 0
        assert c.execute("SELECT COUNT(*) FROM memory_vec_shadow").fetchone()[0] == 0
    assert "dato privado" not in " ".join(run(mem.export("md")).split())


def test_id_falsificado_se_rechaza_y_no_purga_nada(entorno):
    data, mem = entorno
    _proyecto("proyecto-bbb2")
    run(mem.add_fact("dato de B", decide=False, scope="project:proyecto-bbb2"))
    for malo in ("../x", "a b", "", "x", "project:proyecto-bbb2", "proyecto-bbb2/../.."):
        with pytest.raises(pj.ProjectError):
            ps.delete(malo, mem)
    assert ps.delete("proyecto-zzz9", mem) is False            # válido pero inexistente: no purga nada
    assert [r["content"] for r in run(mem.list_all())] == ["dato de B"]
    with pytest.raises(ValueError):
        mem.purge_scope_sync("global")
    with pytest.raises(ValueError):
        mem.purge_scope_sync("project:../x")
    with pytest.raises(ValueError):
        wiki.purge_scope(data, "global")


def test_dos_proyectos_con_documentos_contradictorios_no_mezclan_citas(entorno):
    data, mem = entorno
    from app.core import project_rag as pr
    a = pr.split_chunks("contrato.md", "# Plazo\nEl plazo de entrega es de 10 días.")
    b = pr.split_chunks("contrato.md", "# Plazo\nEl plazo de entrega es de 30 días.")
    assert a[0].doc_id == b[0].doc_id and a[0].version != b[0].version        # misma ruta, versión distinta
    from app.core.rag_tool import DocIndex
    ha = DocIndex(a).search("plazo entrega días")
    hb = DocIndex(b).search("plazo entrega días")
    assert "10" in ha[0].extracto and "30" not in ha[0].extracto
    assert "30" in hb[0].extracto and "10" not in hb[0].extracto


def test_ruta_http_borra_con_el_almacen_de_la_app(entorno):
    data, mem = entorno
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.routes import projects as rp
    app = FastAPI()
    app.include_router(rp.router)
    app.state.memory_store = mem
    _proyecto("proyecto-aaa1")
    run(mem.add_fact("dato de A", decide=False, scope="project:proyecto-aaa1"))
    cl = TestClient(app)
    assert cl.delete("/api/projects/proyecto-aaa1").json() == {"deleted": True}
    assert run(mem.list_all()) == []
    assert cl.delete("/api/projects/..%2Fx").status_code in (400, 404)
