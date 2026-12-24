"""Mediciones locales, datos sintéticos, sin iniciar un LLM."""
import statistics
import sys
import tempfile
import time
from pathlib import Path

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "backend"))
from app.code.threads import ThreadStore
from app.routes.browser import _reader
from app.skills.loader import SkillRegistry


def measure(label, fn, n=60):
    samples = []
    for _ in range(n):
        start = time.perf_counter()
        fn()
        samples.append(1000 * (time.perf_counter() - start))
    print(label, n, "p50/p95 ms", round(statistics.median(samples), 3),
          round(sorted(samples)[int(n*.95)-1], 3))


if __name__ == "__main__":
    reg = SkillRegistry(root / "config/skills")
    measure("reload", reg.reload, 20)
    measure("match", lambda: reg.match("depura un error con traceback y TypeError"))
    page = {"url": "https://example.org/", "body": b'<p>A paragraph of text.</p>'*4000, "content_type": "text/html"}
    measure("reader 108kB", lambda: _reader(page), 20)
    with tempfile.TemporaryDirectory() as folder:
        st = ThreadStore(Path(folder) / "bench.db")
        for i in range(100):
            tid = st.create("project", str(i))["id"]
            st.add_message(tid, "agent", "a" * 250)
            st.update(tid, resolved=1)
        measure("threads 100", lambda: st.list("project", include_resolved=True))
