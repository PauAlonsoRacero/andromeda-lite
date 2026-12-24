"""Mide consultas de metadatos de desarrollo en un mismo proceso, como en MCP."""

from pathlib import Path
import json
import statistics
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "cli"))
from andromeda_cli import studio_index, studio_root


def measure(action, terms):
    root = studio_root()
    times = []
    counts = {}
    for i in range(31):
        term = terms[i % len(terms)]
        start = time.perf_counter()
        row = studio_index(root, action, term)
        times.append((time.perf_counter() - start) * 1000)
        assert row["total"] and row["total"] == counts.setdefault(term, row["total"])
    return dict(
        first_ms=round(times[0], 3),
        median_ms=round(statistics.median(times[1:]), 3),
        p95_ms=round(sorted(times[1:])[28], 3),
        counts=counts,
    )


if __name__ == "__main__":
    print(
        json.dumps(
            dict(
                symbols=measure("symbols", ["AgentLoop", "_schemas", "studio_index"]),
                routes=measure("routes", ["code", "agent"]),
            )
        )
    )
