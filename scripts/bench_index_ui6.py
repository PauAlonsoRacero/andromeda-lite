"""Measure unchanged-index work, with deterministic local vectors and a temporary directory."""
import statistics
import sys
import tempfile
import time
from pathlib import Path

if len(sys.argv) == 1:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
else:
    sys.path.insert(0, str(Path(sys.argv[1]) / "backend"))
from app.capabilities.embedder import HashEmbedder, VersionedIndex


class Counter(HashEmbedder):
    calls = 0

    def embed_docs(self, texts):
        self.calls += 1
        return super().embed_docs(texts)


with tempfile.TemporaryDirectory() as folder:
    emb = Counter(256)
    path = Path(folder) / "index.json"
    idx = VersionedIndex("bench", path)
    items = {str(i): (str(i), [f"recurso número {i}", f"descripción del recurso {i}"]) for i in range(281)}
    idx.sync(items, emb)
    print("first batch calls", emb.calls)
    elapsed = []
    writes = 0
    for _ in range(30):
        before = path.stat().st_mtime_ns
        t0 = time.perf_counter()
        idx.sync(items, emb)
        elapsed.append(1000 * (time.perf_counter() - t0))
        writes += path.stat().st_mtime_ns != before
    print("warm n=30 writes", writes, "p50/p95 ms", round(statistics.median(elapsed), 3), round(sorted(elapsed)[28], 3))
