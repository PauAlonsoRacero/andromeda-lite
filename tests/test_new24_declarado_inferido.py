"""NEW-24 — separar lo declarado de lo inferido en el perfil (declared / inferred / confirmed / rejected).

Error corregido: `blocks._row` daba `confirmed=True` a todo lo que no fuera de origen externo, así que un dato deducido por la
IA (`origin='ai'`) se presentaba como hecho confirmado y entraba al índice sin marca."""
import asyncio
import sqlite3

import pytest

from app.memory import blocks as mb
from app.memory import store as S


def run(c):
    return asyncio.run(c)


@pytest.fixture
def store(tmp_path):
    s = S.SemanticMemoryStore(db_path=str(tmp_path / "memory.db"), ollama_url="http://127.0.0.1:1")
    yield s
    s.close()


def _bloque(store, mid):
    return next(b for b in mb.list_blocks(store, include_history=True) if b.id == mid)


def test_bug_origen_ai_ya_no_cuenta_como_confirmado(store):
    mid = run(store.add_fact("Prefiere respuestas cortas", origin="ai", category="preference"))
    b = _bloque(store, mid)
    assert b.belief == "inferred" and b.confirmed is False


def test_cuatro_estados(store):
    d = run(store.add_fact("Vivo en Badalona"))
    i = run(store.add_fact("Le gusta el jazz", origin="ai"))
    c = run(store.add_fact("Trabaja con Rust", origin="ai"))
    r = run(store.add_fact("Odia las reuniones", origin="ai"))
    assert mb.confirm_block(store, c) and store.reject(r)
    estados = {b.id: b.belief for b in mb.list_blocks(store, include_history=True)}
    assert (estados[d], estados[i], estados[c], estados[r]) == ("declared", "inferred", "confirmed", "rejected")
    assert mb.stats(store)["por_estado"] == {"declared": 1, "inferred": 1, "confirmed": 1}


def test_hipotesis_erronea_visible_y_rechazable(store):
    mid = run(store.add_fact("Prefiere el modo oscuro", origin="ai"))
    idx, _ = mb.index_md(store)
    assert "·inferido" in idx and "modo oscuro" in idx                    # visible como hipótesis, no como hecho
    assert store.reject(mid)
    assert "modo oscuro" not in mb.index_md(store)[0]
    assert not run(store.search("modo oscuro"))
    assert run(store.add_fact("Prefiere el modo oscuro", origin="ai")) == ""   # no se vuelve a deducir
    assert run(store.add_fact("Prefiere el modo oscuro", origin="user"))        # el usuario sí puede declararlo


def test_confirmar_conserva_procedencia_y_bloquea_al_modelo(store):
    mid = run(store.add_fact("Usa Neovim", origin="ai"))
    assert mb.confirm_block(store, mid)
    b = _bloque(store, mid)
    assert b.origin == "ai" and b.belief == "confirmed" and b.confirmed      # el origen no se reescribe a «user»
    r = mb.update_block(store, mid, value="Usa Emacs", by="model")
    assert r.get("needs_confirmation")


def test_preferencias_opuestas_por_proyecto(store):
    a = run(store.add_fact("Prefiere tabuladores para indentar", scope="project:a"))
    b = run(store.add_fact("Prefiere espacios para indentar", scope="project:b"))
    assert a and b and a != b
    ta = [h["content"] for h in run(store.search("indentar", scope="project:a"))]
    tb = [h["content"] for h in run(store.search("indentar", scope="project:b"))]
    assert ta == ["Prefiere tabuladores para indentar"] and tb == ["Prefiere espacios para indentar"]
    assert not run(store.search("indentar"))                                   # no se vuelve global


def test_caducidad_de_una_preferencia_temporal(store):
    mid = run(store.add_fact("Esta semana prefiere respuestas en inglés", origin="ai", expires_at="2000-01-01T00:00:00Z"))
    assert mid and not run(store.search("respuestas inglés"))
    assert "inglés" not in mb.index_md(store)[0]


def test_borrado_con_derivados(store):
    orig = run(store.add_fact("El proyecto Orion usa PostgreSQL 16"))
    resumen = run(store.add_fact("Orion: base de datos PostgreSQL", origin="ai", evidence_kind="derived", root_id=orig,
                                 decide=False))
    assert resumen
    run(store.delete(orig))
    vivos = {b.id for b in mb.list_blocks(store, include_history=True)}
    assert orig not in vivos and resumen not in vivos


def test_resultado_de_busqueda_lleva_el_estado(store):
    run(store.add_fact("Le gustan los gatos", origin="ai"))
    h = run(store.search("gatos"))[0]
    assert h["belief"] == "inferred"


def test_prompt_marca_lo_inferido(store):
    from app.core import prompt_builder as pb
    run(store.add_fact("Le gustan los gatos persas", origin="ai"))
    parts = pb.PromptParts()
    run(pb.add_memory_async(parts, "¿qué gatos me gustan?", None, store, False))
    assert "(inferido, sin confirmar)" in parts.memory


def test_herramienta_del_agente_guarda_como_inferido(store, tmp_path):
    from app.agent.memory_tools import _store_call
    from app.agent.tools import ToolContext
    ctx = ToolContext(workspace=None, extra={"memory_store": store})
    mid = _store_call(ctx, lambda s: s.add_fact("Le gusta el té verde", source="agent", category="general", origin="ai"))
    assert _bloque(store, mid).belief == "inferred"
    src = open(S.__file__.replace("memory/store.py", "agent/memory_tools.py"), encoding="utf-8").read()
    assert 's.save(texto, source="agent"' not in src                       # ya no se guarda como «dicho por el usuario»


def test_migracion_4_aditiva_y_reversible(tmp_path):
    s = S.SemanticMemoryStore(db_path=str(tmp_path / "m.db"), ollama_url="http://127.0.0.1:1")
    run(s.add_fact("Dato de antes"))
    s.close()
    con = sqlite3.connect(str(tmp_path / "m.db"))
    assert con.execute("PRAGMA user_version").fetchone()[0] == 4
    S.rollback_m4(con)
    cols = {r[1] for r in con.execute("PRAGMA table_info(memories)")}
    assert "belief" not in cols and con.execute("PRAGMA user_version").fetchone()[0] == 3
    assert con.execute("SELECT content FROM memories").fetchone()[0] == "Dato de antes"     # sin pérdida
    con.close()
    s2 = S.SemanticMemoryStore(db_path=str(tmp_path / "m.db"), ollama_url="http://127.0.0.1:1")   # se puede volver a migrar
    assert _bloque(s2, run(s2.list_all())[0]["id"]).belief == "declared"
    s2.close()


# ── HTTP: rechazar y confirmar no tocan permisos ─────────────────────────────
def _client(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    from fastapi.testclient import TestClient
    from app import create_app
    return TestClient(create_app())


def test_http_reject_confirm_y_permisos_intactos(tmp_path, monkeypatch):
    with _client(tmp_path, monkeypatch) as c:
        st = c.app.state.memory_store
        i = run(st.add_fact("Puede borrar archivos sin preguntar", origin="ai"))
        j = run(st.add_fact("Prefiere commits pequeños", origin="ai"))
        antes = c.get("/api/policy").json()
        bl = {b["id"]: b for b in c.get("/api/memory/blocks").json()["blocks"]}
        assert bl[i]["belief"] == "inferred" and bl[i]["confirmed"] is False
        assert c.post(f"/api/memory/blocks/{j}/confirm").json() == {"confirmed": True}
        assert c.post(f"/api/memory/blocks/{i}/reject").json() == {"rejected": True}
        assert c.post("/api/memory/blocks/no-existe/reject").status_code == 404
        bl = {b["id"]: b for b in c.get("/api/memory/blocks").json()["blocks"]}
        assert i not in bl and bl[j]["belief"] == "confirmed"
        assert c.get("/api/policy").json() == antes                             # memoria ≠ permiso
