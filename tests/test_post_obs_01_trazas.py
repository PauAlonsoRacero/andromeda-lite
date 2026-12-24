"""POST-OBS-01: ids de ejecución/paso/intento y parentesco, causa de finalización, span huérfano tras cancelar, sin secretos."""
import asyncio

from app.observability.tracer import AndromedalTracer


class Store:
    def __init__(self):
        self.saved = []

    async def save(self, trace):
        self.saved.append(trace)


class T:
    def __init__(self, success=None, error=None):
        self.success, self.error, self.spans = success, error, None


def test_ids_parentesco_paso_e_intento():
    st = Store()
    tr = AndromedalTracer(st)
    tr.start_span("req-1", "process_request")
    tr.add_child_span("req-1", "specialist:a", 10.0, {"model": "m", "attempt": 2})
    tr.add_child_span("req-1", "merger:x", 5.0)
    t = T(success=True)
    asyncio.run(tr.end_span("req-1", t))
    raiz = t.spans[0]
    assert raiz["status"] == "completed" and raiz["run_id"] == "req-1" and raiz["span_id"]
    h1, h2 = raiz["children"]
    assert h1["parent_id"] == h2["parent_id"] == raiz["span_id"]
    assert (h1["step"], h1["attempt"], h2["step"], h2["attempt"]) == (1, 2, 2, 1)
    assert h1["span_id"] != h2["span_id"] and "attempt" not in h1["attributes"]


def test_causa_de_finalizacion_distinta_para_fallo_y_sin_resultado():
    tr = AndromedalTracer(Store())
    for rid, t, esperado in (("a", T(False, "boom"), "failed"), ("b", T(False, None), "incomplete")):
        tr.start_span(rid, "p")
        asyncio.run(tr.end_span(rid, t))
        assert t.spans[0]["status"] == esperado


def test_cancelar_cierra_el_span_y_no_queda_huerfano():
    st = Store()
    tr = AndromedalTracer(st)
    tr.start_span("c", "p")
    t = T()
    assert asyncio.run(tr.cancel_span("c", t)) is True
    assert t.spans[0]["status"] == "cancelled" and st.saved == [t] and "c" not in tr._active_spans
    assert asyncio.run(tr.cancel_span("c", t)) is False                 # idempotente


def test_drop_stale_limpia_spans_que_nadie_cerro():
    tr = AndromedalTracer(Store())
    tr.start_span("viejo", "p")
    tr._active_spans["viejo"]["start_time"] -= 7200
    tr.start_span("nuevo", "p")
    assert tr.drop_stale(3600) == 1 and set(tr._active_spans) == {"nuevo"}


def test_secreto_en_excepcion_y_args_se_sanea_al_persistir_y_exportar():
    from app.observability.store import sanitize
    from app.core.errors import _internal_roots
    casa = sorted(_internal_roots(), key=len)[-1]
    rec = {"error": f"fallo con token sk-abcdefghijklmnopqrstuvwxyz123456 en {casa}/privado/x.py",
           "spans": [{"name": "p", "children": [{"name": "t", "attributes": {"password": "hunter2", "args": "contenido privado", "ms": 3}}]}]}
    out = sanitize(rec, keep_content=False)
    crudo = str(out)
    assert "sk-abcdefghijklmnop" not in crudo and "hunter2" not in crudo and "contenido privado" not in crudo
    assert f"{casa}/privado" not in crudo
    assert out["spans"][0]["children"][0]["attributes"]["ms"] == 3        # métricas se conservan
