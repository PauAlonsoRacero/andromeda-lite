"""V2-MEM-01 (maestro ver4.2): consolidación coordinada. Elegibilidad antes de sondear, URL configurada del store,
attempt/success/retry por store con backoff visible y saneado, inferencia sin lock DB y revisión al aplicar."""
import asyncio
import json
import threading
import types

import pytest

from app.core import activity
from app.memory import blocks as mb, consolidation_job as cj, store as S


@pytest.fixture(autouse=True)
def _limpio(monkeypatch):
    cj._estado.clear()
    monkeypatch.setattr(activity, "idle_seconds", lambda now=None: 10_000.0)
    yield
    cj._estado.clear()


def _store(tmp_path, nombre="m.db"):
    s = S.SemanticMemoryStore(db_path=str(tmp_path / nombre), ollama_url="http://127.0.0.1:1")

    async def sin_vec(texts, kind="document"):
        return [None for _ in texts]
    s.embed.embed_batch = sin_vec
    return s


def _add(s, t):
    return asyncio.run(s.add_fact(t, decide=False))


def _app(store):
    return types.SimpleNamespace(state=types.SimpleNamespace(memory_store=store))


def test_no_se_sondea_el_modelo_si_el_store_no_es_elegible(tmp_path, monkeypatch):
    s = _store(tmp_path)
    s.degraded = True
    llamadas = []

    async def sonda(app, store=None):
        llamadas.append(1)
        return None
    monkeypatch.setattr(cj, "_modelo_pequeno", sonda)
    assert asyncio.run(cj.tick(_app(s), now=1e6)) is None
    assert asyncio.run(cj.tick(types.SimpleNamespace(state=types.SimpleNamespace()), now=1e6)) is None
    monkeypatch.setattr(activity, "idle_seconds", lambda now=None: 1.0)
    s.degraded = False
    assert asyncio.run(cj.tick(_app(s), now=1e6)) is None
    assert llamadas == []                                  # elegibilidad ANTES del sondeo
    s.close()


def test_el_sondeo_usa_la_url_configurada_del_store(tmp_path, monkeypatch):
    s = _store(tmp_path)
    s.ollama_url = "http://ollama.test:11434"
    vistas = []
    from app.providers import gateway

    async def lista(self):
        vistas.append(self.base_url)
        return []
    monkeypatch.setattr(gateway.OllamaBackend, "list_models", lista)
    from app.core import flags
    monkeypatch.setattr(flags, "get_flag", lambda *_a, **_k: True)
    assert asyncio.run(cj._modelo_pequeno(_app(s), s)) is None
    assert vistas == ["http://ollama.test:11434"]          # antes: cliente compartido sin base_url → fallaba en silencio
    s.close()


def test_fallo_http500_backoff_visible_y_saneado_sin_marcar_exito(tmp_path):
    from app.providers.base import ProviderError
    s = _store(tmp_path)
    _add(s, "Vive en Madrid")
    _add(s, "Vive en Badalona")

    async def modelo(msgs, opts):
        raise ProviderError("HTTP 500 secreto-canario-123 contenido privado", 500)
    r = asyncio.run(cj.tick(_app(s), now=1000.0, model_fn=modelo))
    st = cj.status()[cj._clave(s)]
    assert st["attempts"] == 1 and st["failures"] == 1 and st["last_success"] == 0
    assert st["last_error"] == "ProviderError HTTP 500" and "canario" not in json.dumps(st)
    assert st["next_retry"] == pytest.approx(1000.0 + cj.BACKOFF_BASE_S)
    assert r is not None and r.get("modelo_error") == "ProviderError HTTP 500"   # las reglas sí se aplicaron
    # dentro del backoff no se reintenta; pasado el backoff sí, con backoff creciente
    assert asyncio.run(cj.tick(_app(s), now=1001.0, model_fn=modelo)) is None
    asyncio.run(cj.tick(_app(s), now=1000.0 + cj.BACKOFF_BASE_S + 1, model_fn=modelo))
    st = cj.status()[cj._clave(s)]
    assert st["attempts"] == 2 and st["failures"] == 2
    assert st["next_retry"] - (1000.0 + cj.BACKOFF_BASE_S + 1) == pytest.approx(2 * cj.BACKOFF_BASE_S)
    s.close()


def test_dos_stores_estado_independiente_y_exito_resetea(tmp_path):
    a, b = _store(tmp_path, "a.db"), _store(tmp_path, "b.db")

    async def malo(msgs, opts):
        raise RuntimeError("x")
    asyncio.run(cj.tick(_app(a), now=500.0, model_fn=malo))
    asyncio.run(cj.tick(_app(b), now=500.0, model_fn=None))
    sa, sb = cj.status()[cj._clave(a)], cj.status()[cj._clave(b)]
    assert sa["failures"] == 1 and sa["last_success"] == 0
    assert sb["failures"] == 0 and sb["last_success"] == 500.0 and sb["next_retry"] == 500.0 + cj.EVERY_S
    # b está en su ventana de 6 h; a sigue su propio backoff
    assert asyncio.run(cj.tick(_app(b), now=600.0, model_fn=None)) is None
    r = asyncio.run(cj.tick(_app(a), now=500.0 + cj.BACKOFF_BASE_S + 1, model_fn=None))
    assert r is not None and cj.status()[cj._clave(a)]["failures"] == 0
    a.close()
    b.close()


def test_la_inferencia_no_retiene_el_lock_de_la_db(tmp_path):
    s = _store(tmp_path)
    _add(s, "Vive en Madrid")
    _add(s, "Vive en Badalona")
    libre = []

    async def modelo(msgs, opts):
        def probar():                                       # otro hilo debe poder tomar el lock mientras «infiere»
            libre.append(s._lock.acquire(timeout=1))
            if libre[-1]:
                s._lock.release()
        t = threading.Thread(target=probar)
        t.start()
        t.join()
        return {"content": json.dumps({"acciones": []})}
    asyncio.run(mb.consolidate(s, model=modelo))
    assert libre == [True]
    s.close()


def test_la_accion_del_modelo_se_descarta_si_el_bloque_cambio_durante_la_inferencia(tmp_path):
    s = _store(tmp_path)
    viejo = _add(s, "Vive en Madrid")
    _add(s, "Vive en Badalona")

    async def modelo(msgs, opts):
        mb.update_block(s, viejo, value="Vive en Sevilla")           # el usuario edita mientras el modelo piensa
        return {"content": json.dumps({"acciones": [{"op": "update", "tipo": "user", "texto": "Vive en Badalona",
                                                     "ref_id": viejo, "motivo": "contradicción"}]})}
    r = asyncio.run(mb.consolidate(s, model=modelo))
    assert r["contradicciones"] == 0 and r["obsoletos"] == 1
    vivo = next(b for b in mb.list_blocks(s) if b.id == viejo)
    assert vivo.value == "Vive en Sevilla"                           # la edición humana no se pisa
    s.close()
