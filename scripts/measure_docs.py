"""Coste de búsquedas repetidas en un proyecto de 300 fragmentos."""

import json
from pathlib import Path
import statistics
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.core.project_rag import split_chunks
from app.core.rag_tool import DocIndex

chunks = [
    split_chunks(f"nota{i}.txt", f"Expedición astro{i}. " + "El planeta rojo tiene dos satélites. " * 10)[0]
    for i in range(300)
]
times = []
start = time.perf_counter()
idx = DocIndex(chunks)
build = time.perf_counter() - start
for i in range(50):
    t = time.perf_counter()
    hits = idx.search(f"astro{i}")
    times.append((time.perf_counter() - t) * 1000)
    assert hits
print(
    json.dumps(
        dict(build_ms=build * 1000, first_ms=times[0], median_ms=statistics.median(times[1:]), p95_ms=sorted(times)[47])
    )
)
