"""NEW-23 — autoconfirmación: repetir, recuperar o resumir no hace más cierta una idea. Linaje con raíz común y tipos de
evidencia; solo fuentes independientes (declaración del usuario, documento distinto) suman apoyo."""
import asyncio
import threading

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


def test_repetir_diez_veces_una_inferencia_no_sube_la_confianza(store):
    mid = run(store.add_fact("El usuario prefiere Vim", origin="ai", confidence=0.4))
    for _ in range(10):
        assert run(store.add_fact("El usuario prefiere Vim", origin="ai", confidence=0.4)) == mid
    sp = store.support(mid)
    assert sp["confidence"] == 0.4 and sp["independent_sources"] == 0 and sp["uses"] == 10
    assert sp["evidence"] == ["inference"]


def test_recuperar_no_es_apoyo(store):
    mid = run(store.add_fact("Mi editor es Helix", origin="ai", confidence=0.4))
    for _ in range(5):
        run(store.search("editor Helix"))
    assert store.support(mid)["confidence"] == 0.4


def test_repetir_una_declaracion_no_cuenta_como_dos_fuentes(store):
    mid = run(store.add_fact("Vivo en Girona"))
    run(store.add_fact("Vivo en Girona"))
    run(store.add_fact("Vivo en Girona"))
    assert store.support(mid)["independent_sources"] == 1


def test_original_y_resumenes_comparten_raiz(store):
    orig = run(store.add_fact("La API de pagos devuelve 429 por encima de 100 rps", origin="web", source_ref="doc:a"))
    r1 = run(store.add_fact("Pagos: límite de 100 rps", origin="ai", evidence_kind="derived", root_id=orig, decide=False))
    r2 = run(store.add_fact("Resumen: la API limita a 100 rps", origin="ai", evidence_kind="derived", root_id=orig, decide=False))
    assert store.support(r1)["root"] == store.support(r2)["root"] == orig
    assert store.support(r1)["independent_sources"] == 0                     # un derivado no es fuente nueva
    # el resumen repetido como «documento» con la misma referencia tampoco suma
    run(store.add_fact("La API de pagos devuelve 429 por encima de 100 rps", origin="web", source_ref="doc:a"))
    assert store.support(orig)["independent_sources"] == 1


def test_nueva_evidencia_valida_si_se_registra(store):
    mid = run(store.add_fact("El servidor de staging usa Debian 12", origin="ai", confidence=0.4))
    run(store.add_fact("El servidor de staging usa Debian 12", origin="web", source_ref="doc:inventario"))
    s1 = store.support(mid)
    run(store.add_fact("El servidor de staging usa Debian 12", origin="file", source_ref="doc:runbook"))
    s2 = store.support(mid)
    assert s1["independent_sources"] == 1 and s2["independent_sources"] == 2
    assert s2["confidence"] > s1["confidence"] >= 0.5
    assert set(s2["evidence"]) == {"inference", "document"}


def test_declaracion_del_usuario_convierte_la_hipotesis_en_declarada(store):
    mid = run(store.add_fact("Prefiere Python", origin="ai"))
    run(store.add_fact("Prefiere Python"))
    b = next(x for x in mb.list_blocks(store) if x.id == mid)
    assert b.belief == "declared" and store.support(mid)["independent_sources"] == 1


def test_fuente_revocada_deja_de_apoyar(store):
    solo = run(store.add_fact("El puerto del servicio es 8443", origin="web", source_ref="doc:viejo"))
    doble = run(store.add_fact("El backup es diario", origin="web", source_ref="doc:viejo"))
    run(store.add_fact("El backup es diario", origin="web", source_ref="doc:nuevo"))
    antes = store.support(doble)["confidence"]
    r = store.revoke_source("doc:viejo")
    assert r == {"retired": 1, "adjusted": 1}
    assert not run(store.search("puerto servicio 8443"))
    assert store.support(doble)["independent_sources"] == 1 and store.support(doble)["confidence"] < antes
    assert all("8443" not in h["content"] for h in run(store.search("puerto servicio 8443", include_history=True)))


def test_contradiccion_no_se_resuelve_por_frecuencia(store):
    a = run(store.add_fact("La reunión semanal es el lunes", origin="ai"))
    for _ in range(5):
        run(store.add_fact("La reunión semanal es el lunes", origin="ai"))
    b = run(store.add_fact("La reunión semanal es el martes", origin="user"))
    assert b and b != a
    # la declaración del usuario gana por ser declaración reciente, no porque la otra se repitiera menos
    vigentes = [h["content"] for h in run(store.search("reunión semanal", k=5))]
    assert "La reunión semanal es el martes" in vigentes
    assert store.support(a)["independent_sources"] == 0


def test_borrado_concurrente_con_evidencia(store):
    mid = run(store.add_fact("El repositorio principal es orion-core", origin="web", source_ref="doc:x"))
    errores = []

    def borrar():
        try:
            run(store.delete(mid))
        except Exception as e:  # noqa: BLE001
            errores.append(e)

    def evidencia():
        try:
            run(store.add_fact("El repositorio principal es orion-core", origin="file", source_ref="doc:y"))
        except Exception as e:  # noqa: BLE001
            errores.append(e)
    hs = [threading.Thread(target=borrar), threading.Thread(target=evidencia)]
    [h.start() for h in hs]
    [h.join() for h in hs]
    assert not errores
    with store._lock:
        huerfanas = store._db().execute("SELECT COUNT(*) FROM memory_evidence WHERE mem_id=?", (mid,)).fetchone()[0]
    assert huerfanas == 0                                                       # no queda apoyo de un dato borrado


def test_http_support(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    from fastapi.testclient import TestClient
    from app import create_app
    with TestClient(create_app()) as c:
        mid = run(c.app.state.memory_store.add_fact("Le gusta el ajedrez", origin="ai"))
        r = c.get(f"/api/memory/blocks/{mid}/support").json()
        assert r["independent_sources"] == 0 and r["evidence"] == ["inference"]
        assert c.get("/api/memory/blocks/nada/support").status_code == 404
