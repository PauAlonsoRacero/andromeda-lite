"""NEW-11 — Revisión periódica ligera de aprendizajes.

Aceptación: sin cambios no se llama al modelo; dos disparadores no duplican trabajo; un reinicio no repite propuestas ya
aplicadas; una eliminación concurrente no resucita recuerdos ni derivados. Además: lo que propone el modelo queda como
PROPUESTA revisable (no se aplica solo), suspensión y frecuencia configurables y ruta HTTP real.
"""
import asyncio
import json

import pytest

from app.core import activity
from app.core.resource_budget import BUDGET
from app.memory import blocks as mb, consolidation_job as cj, review as rv, store as S


@pytest.fixture(autouse=True)
def _limpio(monkeypatch, tmp_path):
    cj._estado.clear()
    monkeypatch.setattr(activity, "idle_seconds", lambda now=None: 10_000.0)
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    BUDGET.cancel_background()
    yield
    cj._estado.clear()
    BUDGET.cancel_background()


def _store(tmp_path):
    s = S.SemanticMemoryStore(db_path=str(tmp_path / "m.db"), ollama_url="http://127.0.0.1:1")

    async def sin_vec(texts, kind="document"):
        return [None for _ in texts]
    s.embed.embed_batch = sin_vec
    return s


def _add(s, t):
    return asyncio.run(s.add_fact(t, decide=False))


class _App:
    def __init__(self, store):
        self.state = type("S", (), {"memory_store": store})()


def _modelo(llamadas, viejo_id, texto="Vive en Badalona"):
    async def modelo(msgs, opts):
        llamadas.append(1)
        return {"content": json.dumps({"acciones": [{"op": "update", "tipo": "user", "texto": texto, "ref_id": viejo_id,
                                                     "motivo": "contradicción"}]})}
    return modelo


def test_sin_cambios_no_llama_al_modelo_y_lo_propuesto_no_se_aplica(tmp_path):
    s = _store(tmp_path)
    viejo = _add(s, "Vive en Madrid")
    _add(s, "Vive en Badalona")
    llamadas = []
    app = _App(s)
    r = asyncio.run(cj.tick(app, now=1000.0, model_fn=_modelo(llamadas, viejo)))
    assert llamadas == [1] and r["propuestas"] == 1
    # NO se aplicó: el bloque sigue vivo con su texto
    assert any(b.id == viejo and b.value == "Vive en Madrid" for b in mb.list_blocks(s))
    pend = rv.ReviewStore(tmp_path / "datos").list(status="proposed")
    assert len(pend) == 1 and pend[0]["ref_id"] == viejo and pend[0]["after"] == "Vive en Badalona"
    # pasada la ventana pero sin cambios en la memoria: ni se sondea ni se llama al modelo
    sondas = []

    async def sonda(app_, store=None):
        sondas.append(1)
        return _modelo(llamadas, viejo)
    import app.memory.consolidation_job as m
    orig = m._modelo_pequeno
    m._modelo_pequeno = sonda
    try:
        assert asyncio.run(cj.tick(app, now=1000.0 + cj.EVERY_S + 1)) is None
    finally:
        m._modelo_pequeno = orig
    assert llamadas == [1] and sondas == []
    assert cj.status()[cj._clave(s)]["unchanged"] == 1
    s.close()


def test_dos_disparadores_no_duplican_trabajo(tmp_path):
    s = _store(tmp_path)
    viejo = _add(s, "Vive en Madrid")
    _add(s, "Vive en Badalona")
    llamadas = []
    lento = asyncio.Event()

    async def modelo(msgs, opts):
        llamadas.append(1)
        await lento.wait()
        return {"content": json.dumps({"acciones": [{"op": "update", "tipo": "user", "texto": "Vive en Badalona",
                                                     "ref_id": viejo, "motivo": "x"}]})}

    async def dos():
        a = asyncio.create_task(cj.tick(_App(s), now=1000.0, model_fn=modelo))
        await asyncio.sleep(0.05)
        b = await cj.tick(_App(s), now=1000.0, model_fn=modelo)       # segundo disparador mientras el primero trabaja
        lento.set()
        return await a, b
    ra, rb = asyncio.run(dos())
    assert llamadas == [1] and rb is None and ra["propuestas"] == 1
    # y aunque el modelo vuelva a proponer lo mismo, no se duplica la propuesta
    rv.ReviewStore(tmp_path / "datos").add_many([{"ref_id": viejo, "before": "Vive en Madrid", "after": "Vive en Badalona",
                                                    "kind": "user", "reason": "x"}], store_key="k")
    assert len(rv.ReviewStore(tmp_path / "datos").list(status="proposed")) == 1
    s.close()


def test_aplicar_y_reiniciar_no_repite_propuestas_aplicadas(tmp_path):
    s = _store(tmp_path)
    viejo = _add(s, "Vive en Madrid")
    _add(s, "Vive en Badalona")
    st = rv.ReviewStore(tmp_path / "datos")
    p = st.add_many([{"ref_id": viejo, "before": "Vive en Madrid", "after": "Vive en Sevilla", "kind": "user", "reason": "x"}],
                    store_key="k")[0]
    res = rv.apply(s, st, p["id"])
    assert res["status"] == "applied" and res["mem_id"]
    vivos = {b.value for b in mb.list_blocks(s)}
    assert "Vive en Sevilla" in vivos and "Vive en Madrid" not in vivos
    # «reinicio»: almacén nuevo sobre el mismo disco; el modelo propone lo mismo otra vez → no vuelve
    st2 = rv.ReviewStore(tmp_path / "datos")
    assert st2.add_many([{"ref_id": viejo, "before": "Vive en Madrid", "after": "Vive en Sevilla", "kind": "user",
                          "reason": "x"}], store_key="k") == []
    assert st2.list(status="proposed") == []
    # aplicar dos veces no hace nada
    assert rv.apply(s, st2, p["id"])["status"] == "applied"
    assert sum(1 for b in mb.list_blocks(s) if b.value == "Vive en Sevilla") == 1
    s.close()


def test_borrado_concurrente_no_resucita_ni_crea_derivados(tmp_path):
    s = _store(tmp_path)
    viejo = _add(s, "Vive en Madrid")
    _add(s, "Vive en Badalona")
    llamadas = []

    async def modelo(msgs, opts):
        llamadas.append(1)
        await s.delete(viejo)                          # el usuario borra mientras el modelo piensa
        return {"content": json.dumps({"acciones": [{"op": "update", "tipo": "user", "texto": "Vive en Toledo",
                                                     "ref_id": viejo, "motivo": "x"}]})}
    r = asyncio.run(cj.tick(_App(s), now=1000.0, model_fn=modelo))
    assert r["propuestas"] == 0 and r["obsoletos"] == 1
    # y si se borra DESPUÉS de proponer, aplicar no lo resucita ni crea el derivado
    otro = _add(s, "Trabaja en Aritex")
    st = rv.ReviewStore(tmp_path / "datos")
    p = st.add_many([{"ref_id": otro, "before": "Trabaja en Aritex", "after": "Trabaja en Otra", "kind": "user", "reason": "x"}],
                    store_key="k")[0]
    asyncio.run(s.delete(otro))
    assert rv.apply(s, st, p["id"])["status"] == "obsolete"
    vivos = {b.value for b in mb.list_blocks(s)}
    assert not ({"Vive en Madrid", "Vive en Toledo", "Trabaja en Aritex", "Trabaja en Otra"} & vivos)
    s.close()


def test_suspendida_no_trabaja_y_frecuencia_configurable(tmp_path):
    s = _store(tmp_path)
    _add(s, "Vive en Madrid")
    rv.save_config(tmp_path / "datos", {"enabled": False})
    assert asyncio.run(cj.tick(_App(s), now=1000.0, model_fn=None)) is None
    rv.save_config(tmp_path / "datos", {"enabled": True, "every_h": 2})
    assert asyncio.run(cj.tick(_App(s), now=1000.0, model_fn=None)) is not None
    assert cj.status()[cj._clave(s)]["next_retry"] == pytest.approx(1000.0 + 2 * 3600)
    with pytest.raises(ValueError):
        rv.save_config(tmp_path / "datos", {"every_h": 0})


def test_ruta_http_lista_aplica_y_rechaza(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from app import create_app
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    c = TestClient(create_app())
    with c:
        s = c.app.state.memory_store
        viejo = asyncio.run(s.add_fact("Vive en Madrid", decide=False))
        otro = asyncio.run(s.add_fact("Le gusta el té", decide=False))
        st = rv.ReviewStore(tmp_path / "datos")
        a, b = st.add_many([{"ref_id": viejo, "before": "Vive en Madrid", "after": "Vive en Girona", "kind": "user", "reason": "x"},
                            {"ref_id": otro, "before": "Le gusta el té", "after": "Le gusta el café", "kind": "user", "reason": "y"}],
                           store_key="k")
        r = c.get("/api/memory-review").json()
        assert {p["id"] for p in r["proposals"]} == {a["id"], b["id"]} and r["config"]["enabled"] is True
        assert c.post(f"/api/memory-review/{a['id']}/apply").json()["status"] == "applied"
        assert c.post(f"/api/memory-review/{b['id']}/reject").json()["status"] == "rejected"
        assert c.post("/api/memory-review/nope/apply").json()["error_key"] == "err.not_found"
        assert c.put("/api/memory-review/config", json={"every_h": 0}).json()["error_key"] == "err.invalid_request"
        assert c.put("/api/memory-review/config", json={"enabled": False, "every_h": 12}).json()["config"]["every_h"] == 12
        assert c.get("/api/memory-review").json()["proposals"] == []
