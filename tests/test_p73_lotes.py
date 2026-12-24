"""P73 — investigación por lotes recuperable."""
import asyncio

import pytest

from app.research import batch as b

F = ["sede", "fundada"]


def _src(u, q="cita"):
    return {"url": u, "title": "t", "quote": q}


def _ok(key):
    return {"claims": [{"campo": "sede", "valor": f"Ciudad {key}", "fuente": _src(f"https://www.ej.com/{key}/?utm_source=x")},
                       {"campo": "fundada", "valor": "1999", "fuente": _src(f"http://ej.com/{key}#a")}]}


def test_identidad_estable_y_sin_duplicados():
    st = b.new_batch(["Acme", " acme ", "Beta"], F)
    assert [i["key"] for i in st["items"]] == ["Acme", "Beta"] and st["items"][0]["id"] == b.item_id("ACME")


def test_fallo_y_resultado_desconocido_y_cobertura_parcial(tmp_path):
    st = b.new_batch(["a", "b", "c"], F)

    async def w(it):
        if it["key"] == "b":
            raise TimeoutError("lento")
        if it["key"] == "c":
            return {"claims": [{"campo": "sede", "valor": "X", "fuente": _src("https://c.org")},
                               {"campo": "fundada", "valor": "1990"}]}           # sin fuente → no cuenta
        return _ok(it["key"])
    asyncio.run(b.run(st, w, store=b.BatchStore(tmp_path / "l.json"), max_retries=0))
    est = {i["key"]: i["status"] for i in st["items"]}
    assert est == {"a": "done", "b": "failed", "c": "invalid"} and st["status"] == "partial"
    rep = b.report(st, synthesis="Todas fundadas antes de 2000.")
    assert "Cobertura PARCIAL" in rep and "(parcial) Todas" in rep and "b: failed" in rep and "falta fundada" in rep


def test_reinicio_tras_persistir_no_repite(tmp_path):
    store = b.BatchStore(tmp_path / "l.json")
    st = b.new_batch(["a", "b"], F)
    llamadas = []

    async def w(it):
        llamadas.append(it["key"])
        return _ok(it["key"])
    asyncio.run(b.run(st, w, store=store, on_item=lambda it: (_ for _ in ()).throw(RuntimeError("UI caída"))
                      if it["key"] == "a" else None))
    # el checkpoint de «a» se guardó ANTES de avisar a la UI; simulamos reinicio
    st2 = b.recover(store.load())
    llamadas.clear()
    asyncio.run(b.run(st2, w, store=store))
    assert "a" not in llamadas and st2["items"][0]["status"] == "done"


def test_running_tras_reinicio_es_desconocido_y_se_reintenta_solo_si_es_seguro():
    st = b.new_batch(["a"], F)
    st["items"][0]["status"] = "running"
    b.recover(st)
    assert st["items"][0]["status"] == "unknown"
    llamadas = []

    async def w(it):
        llamadas.append(1)
        return _ok("a")
    asyncio.run(b.run(st, w, safe_retry=False))
    assert llamadas == [] and st["status"] == "partial"
    asyncio.run(b.run(st, w))
    assert llamadas == [1] and st["status"] == "done"


def test_cancelacion_a_mitad_y_reanudacion(tmp_path):
    store = b.BatchStore(tmp_path / "l.json")
    st = b.new_batch([f"k{i}" for i in range(6)], F)
    hechos = []

    async def main():
        cancel = asyncio.Event()

        async def w(it):
            hechos.append(it["key"])
            if len(hechos) == 3:
                cancel.set()
            await asyncio.sleep(0.01)
            return _ok(it["key"])
        await b.run(st, w, store=store, cancel=cancel)
    asyncio.run(main())
    assert st["status"] == "cancelled" and 0 < b.coverage(st)["done"] < 6
    previos = {i["key"] for i in st["items"] if i["status"] == "done"}
    otra = []

    async def w2(it):
        otra.append(it["key"])
        return _ok(it["key"])
    asyncio.run(b.run(b.recover(store.load()), w2, store=store))
    assert not previos & set(otra) and store.load()["status"] == "done"


def test_fuentes_contradictorias_y_deduplicadas():
    st = b.new_batch(["a", "b"], F)

    async def w(it):
        if it["key"] == "a":
            return {"claims": [{"campo": "sede", "valor": "Madrid", "fuente": _src("https://x.com/p")},
                               {"campo": "sede", "valor": "Lisboa", "fuente": _src("https://y.com/p")},
                               {"campo": "fundada", "valor": "2001", "fuente": _src("https://www.x.com/p/")}]}
        return _ok("b")
    asyncio.run(b.run(st, w))
    a = st["items"][0]
    assert "sede" in a["contradictions"] and a["status"] == "invalid"
    assert sum(1 for s in st["sources"] if s["norm"].startswith("https://x.com")) == 1          # dedupe por URL
    assert "Contradicciones" in b.report(st)
    st2 = b.new_batch(["a"], F, dedupe="none")
    asyncio.run(b.run(st2, w))
    assert len(st2["sources"]) == 3
    with pytest.raises(ValueError):
        b.new_batch(["a"], F, dedupe="raro")


def test_concurrencia_uno_y_saturacion():
    st = b.new_batch([f"k{i}" for i in range(5)], F)
    activos, pico = [0], [0]

    async def w(it):
        activos[0] += 1
        pico[0] = max(pico[0], activos[0])
        await asyncio.sleep(0.01)
        activos[0] -= 1
        return _ok(it["key"])
    asyncio.run(b.run(st, w, concurrency=4, resource_ok=lambda: False))
    assert pico[0] == 1                                    # saturación → secuencial
    st = b.new_batch([f"k{i}" for i in range(5)], F)
    pico[0] = 0
    asyncio.run(b.run(st, w, concurrency=3))
    assert 1 < pico[0] <= 3 and st["status"] == "done"
    assert "Cobertura: 5/5" in b.report(st)


def test_rutas_de_lote_respetan_opt_in_y_red(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from app import create_app
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    app = create_app()
    h = {"Authorization": f"Bearer {app.state.session_token}"}
    with TestClient(app) as c:
        r = c.post("/api/research/batch/start", json={"items": ["a"], "fields": ["x"], "model": "m", "incognito": True}, headers=h)
        assert r.status_code == 403
        r = c.post("/api/research/batch/start", json={"items": ["a"], "fields": ["x"], "model": "m"}, headers=h)
        assert r.status_code == 403                          # opt-in apagado por defecto
        assert c.get("/api/research/batch/zzz", headers=h).status_code == 400
        assert c.get("/api/research/batch/abcdefabcdef", headers=h).status_code == 404
