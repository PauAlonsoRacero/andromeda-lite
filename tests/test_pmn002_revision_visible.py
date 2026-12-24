"""PMN-002 — La revisión diferida existente, visible y controlable (sin motor nuevo).

Caracteriza `consolidation_job.tick` (reglas deterministas + propuestas del modelo, sin cambios no sondea) y fija: estado explicable
(`describe`: por qué espera/pausada/próxima elegibilidad/qué se revisó), «Revisar ahora» (`run_now`) con las mismas restricciones
(huella sin cambios, presupuesto de fondo, sin duplicar propuestas), cuota entre revisiones manuales, cancelación y modo sin modelo.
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


def test_estado_explica_por_que_no_trabaja(tmp_path):
    s = _store(tmp_path)
    _add(s, "Vive en Madrid")
    d = cj.describe(s, now=1000.0)
    assert d["state"] == "ready" and d["reason"] == "ready" and d["pending_proposals"] == 0
    rv.save_config(tmp_path / "datos", {"enabled": False})
    assert cj.describe(s, now=1000.0)["state"] == "paused" and cj.describe(s, now=1000.0)["reason"] == "paused_by_user"
    rv.save_config(tmp_path / "datos", {"enabled": True, "every_h": 2})
    asyncio.run(cj.tick(_App(s), now=1000.0, model_fn=None))                  # una pasada buena sin cambios posteriores
    d = cj.describe(s, now=1100.0)
    assert d["state"] == "unchanged" and d["next_eligible"] == pytest.approx(1000.0 + 2 * 3600) and d["last_success"] == 1000.0
    cj._estado[cj._clave(s)]["next_retry"] = 5000.0
    cj._estado[cj._clave(s)]["failures"] = 2
    cj._estado[cj._clave(s)]["last_error"] = "ConnectError"
    d = cj.describe(s, now=1100.0)
    assert d["state"] == "backoff" and d["next_eligible"] == 5000.0 and d["last_error"] == "ConnectError"
    s.close()


def test_estado_interactivo_y_sin_almacen(tmp_path, monkeypatch):
    s = _store(tmp_path)
    monkeypatch.setattr(activity, "idle_seconds", lambda now=None: 5.0)
    d = cj.describe(s, now=1000.0)
    assert d["state"] == "waiting_idle" and d["idle_needed_s"] == cj.IDLE_S
    assert cj.describe(None, now=1000.0)["state"] == "unavailable"
    s.close()


def test_estado_separa_reglas_deterministas_de_propuestas_del_modelo(tmp_path):
    s = _store(tmp_path)
    viejo = _add(s, "Vive en Madrid")
    with s._lock:                                                  # duplicado exacto (add_fact lo evitaría): regla determinista, deshacible
        c = s._db()
        c.execute("CREATE TEMP TABLE t_dup AS SELECT * FROM memories WHERE id=?", (viejo,))
        c.execute("UPDATE t_dup SET id='dup-0001', created_at='2099-01-01T00:00:00Z'")
        c.execute("INSERT INTO memories SELECT * FROM t_dup")
        c.execute("DROP TABLE t_dup")
        c.commit()
    otro = _add(s, "Vive en Badalona")
    llamadas = []
    asyncio.run(cj.tick(_App(s), now=1000.0, model_fn=_modelo(llamadas, otro, 'Vive en Madrid y Badalona')))
    d = cj.describe(s, now=1001.0)
    assert d["last_result"]["deterministic"]["duplicados"] == 1
    assert d["last_result"]["model"]["propuestas"] == 1 and d["pending_proposals"] == 1
    assert "propuestas_items" not in json.dumps(d)                 # nada de contenido de usuario en el estado
    s.close()


def test_revisar_ahora_sin_cambios_no_sondea_ni_llama_al_modelo(tmp_path):
    s = _store(tmp_path)
    viejo = _add(s, "Vive en Madrid")
    _add(s, "Vive en Badalona")
    llamadas = []
    app = _App(s)
    asyncio.run(cj.tick(app, now=1000.0, model_fn=_modelo(llamadas, viejo)))
    assert llamadas == [1]
    r = asyncio.run(cj.run_now(app, now=1000.0 + cj.MANUAL_COOLDOWN_S + 1, model_fn=_modelo(llamadas, viejo)))
    assert r["status"] == "unchanged" and llamadas == [1]
    s.close()


def test_revisar_ahora_trabaja_aunque_la_ventana_no_haya_llegado_y_no_duplica(tmp_path):
    s = _store(tmp_path)
    viejo = _add(s, "Vive en Madrid")
    _add(s, "Vive en Badalona")
    llamadas = []
    app = _App(s)
    r = asyncio.run(cj.run_now(app, now=1000.0, model_fn=_modelo(llamadas, viejo)))
    assert r["status"] == "done" and r["result"]["model"]["propuestas"] == 1 and llamadas == [1]
    _add(s, "Le gusta el té")                                      # cambia la memoria → hay trabajo
    r2 = asyncio.run(cj.run_now(app, now=1000.0 + cj.MANUAL_COOLDOWN_S + 1, model_fn=_modelo(llamadas, viejo)))
    assert r2["status"] == "done"
    assert len(rv.ReviewStore(tmp_path / "datos").list(status="proposed")) == 1       # la misma propuesta no se duplica
    s.close()


def test_revisar_ahora_tiene_cuota_y_respeta_el_presupuesto_de_fondo(tmp_path):
    s = _store(tmp_path)
    viejo = _add(s, "Vive en Madrid")
    app = _App(s)
    asyncio.run(cj.run_now(app, now=1000.0, model_fn=None))
    _add(s, "Cambia algo")
    r = asyncio.run(cj.run_now(app, now=1010.0, model_fn=None))
    assert r["status"] == "cooldown" and r["retry_after_s"] > 0
    lease = BUDGET.try_background("memory_review")                  # otra pasada ya trabaja
    r = asyncio.run(cj.run_now(app, now=1000.0 + cj.MANUAL_COOLDOWN_S + 5, model_fn=None))
    assert r["status"] == "busy"
    lease.release()
    s.close()


def test_modo_sin_modelo_solo_aplica_reglas(tmp_path):
    s = _store(tmp_path)
    viejo = _add(s, "Vive en Madrid")
    _add(s, "Vive en Badalona")
    llamadas = []

    async def sondeo(app_, store=None):
        llamadas.append("sondeo")
        return _modelo(llamadas, viejo)
    import app.memory.consolidation_job as m
    orig = m._modelo_pequeno
    m._modelo_pequeno = sondeo
    try:
        r = asyncio.run(cj.run_now(_App(s), now=1000.0, use_model=False))
    finally:
        m._modelo_pequeno = orig
    assert r["status"] == "done" and llamadas == [] and r["result"]["model"]["propuestas"] == 0
    s.close()


def test_cancelar_una_revision_en_curso(tmp_path):
    s = _store(tmp_path)
    viejo = _add(s, "Vive en Madrid")
    _add(s, "Vive en Badalona")
    llamadas = []

    async def lento(msgs, opts):
        llamadas.append(1)
        await asyncio.sleep(30)

    async def escenario():
        t = asyncio.create_task(cj.run_now(_App(s), now=1000.0, model_fn=lento))
        await asyncio.sleep(0.1)
        assert cj.describe(s, now=1000.0)["state"] == "running"
        assert cj.cancel_run(s) is True
        return await t
    r = asyncio.run(escenario())
    assert r["status"] == "cancelled" and llamadas == [1]
    assert rv.ReviewStore(tmp_path / "datos").list(status="proposed") == []
    assert BUDGET.active().get("memory_review", 0) == 0                 # el permiso de fondo se liberó
    assert cj.cancel_run(s) is False
    s.close()
