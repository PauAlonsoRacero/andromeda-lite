"""Mide la copia y el cálculo de las diferencias sobre un proyecto temporal sintético."""

import json
from pathlib import Path
import statistics
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.agent import isolated_ws


def measure(root, count=1000, rounds=7):
    for i in range(count):
        folder = root / str(i // 100)
        folder.mkdir(exist_ok=True)
        (folder / f"{i}.py").write_bytes(b"x = 1\n" * 256)
    copy, diff = [], []
    for _ in range(rounds):
        start = time.perf_counter()
        iso = isolated_ws.make(root)
        try:
            copy.append((time.perf_counter() - start) * 1000)
            assert len(iso.baseline) == count
            (iso.root / "0/0.py").write_bytes(b"x = 2\n")
            start = time.perf_counter()
            changes = iso.changes()
            assert len(changes) == 1 and "+x = 2" in iso.patch(changes)
            diff.append((time.perf_counter() - start) * 1000)
        finally:
            iso.cleanup()
    return dict(
        files=count, rounds=rounds, copy_ms=round(statistics.median(copy), 2), diff_ms=round(statistics.median(diff), 2)
    )


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        print(json.dumps(measure(Path(tmp))))
