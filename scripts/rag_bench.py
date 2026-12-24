import json, random, sys, tempfile, time
from pathlib import Path
sys.path.insert(0, "backend")
from app.rag.bm25 import BM25Index
random.seed(7)
pal = [f"pal{i}" for i in range(6000)] + "el la de que y en los se del las un por con no una su para es al lo como más pero sus le ya o este sí porque esta entre cuando muy sin sobre también me hasta hay donde quien desde todo nos durante todos uno les ni contra otros ese eso ante ellos e esto mí antes algunos qué unos yo otro otras otra él tanto esa estos mucho quienes nada muchos cual poco ella estar estas algunas algo nosotros".split()
def doc(nw): return " ".join(random.choice(pal) for _ in range(nw))
res = []
for ndocs in (50, 200, 500):
    d = Path(tempfile.mkdtemp())
    ix = BM25Index(d / "rag.json")
    t0 = time.perf_counter(); tiempos = []
    for i in range(ndocs):
        a = time.perf_counter(); ix.add_document(f"d{i}", doc(3000)); tiempos.append(time.perf_counter() - a)
    total = time.perf_counter() - t0
    q0 = time.perf_counter()
    for _ in range(20):
        ix.query(" ".join(random.choice(pal) for _ in range(6)))
    qms = (time.perf_counter() - q0) / 20 * 1000
    l0 = time.perf_counter(); BM25Index(d / "rag.json"); lms = (time.perf_counter() - l0) * 1000
    st = ix.stats()
    res.append({"docs": ndocs, "chunks": st.get("chunks") or len(ix.chunks), "json_mb": round((d / "rag.json").stat().st_size / 1e6, 2),
                "indexar_total_s": round(total, 2), "ultimo_add_ms": round(tiempos[-1] * 1000, 1),
                "consulta_ms": round(qms, 1), "carga_ms": round(lms, 1)})
    print(res[-1], flush=True)
Path(sys.argv[1] if len(sys.argv) > 1 else "rag-bench.json").write_text(json.dumps(res, indent=1))
