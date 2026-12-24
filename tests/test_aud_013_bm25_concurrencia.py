"""AUD-013: consultas concurrentes con borrado/reindexado ven un estado coherente; entrada y top-k acotados."""
import threading

from app.rag.bm25 import BM25Index


def test_consulta_concurrente_no_cita_borrado_ni_falla():
    ix = BM25Index("x.json", persist=False)
    errores, parar = [], threading.Event()

    def escritor():
        i = 0
        while not parar.is_set():
            ix.add_document(f"d{i % 5}", f"alfa beta gamma documento {i % 5}\n\nmás texto alfa")
            if i % 3 == 0:
                ix.remove_document(f"d{(i + 1) % 5}")
            i += 1

    def lector():
        try:
            for _ in range(400):
                for h in ix.query("alfa beta", k=3):
                    assert h["text"] and h["doc_id"].startswith("d")
                    assert h["score"] >= 0
        except Exception as e:                                # noqa: BLE001
            errores.append(e)

    w = threading.Thread(target=escritor)
    w.start()
    ls = [threading.Thread(target=lector) for _ in range(3)]
    [t.start() for t in ls]
    [t.join() for t in ls]
    parar.set()
    w.join()
    assert not errores, errores
    # coherencia final: df cuadra con los fragmentos
    esperado = {}
    for c in ix.chunks:
        for t in c["tf"]:
            esperado[t] = esperado.get(t, 0) + 1
    assert dict(ix.df) == esperado


def test_borrado_no_se_recupera():
    ix = BM25Index("x.json", persist=False)
    ix.add_document("a", "pingüino antártico")
    ix.remove_document("a")
    assert ix.query("pingüino") == []


def test_entrada_y_topk_acotados():
    ix = BM25Index("x.json", persist=False)
    for i in range(80):
        ix.add_document(f"d{i}", f"tema común número {i}")
    assert len(ix.query("tema " * 5000, k=10_000)) <= 50
    assert ix.query("") == [] and ix.query(None) == []
