#!/usr/bin/env python3
"""perf_arranque.py — PERF-ARCH: arranque del backend por fases, en un proceso limpio por repetición.

  python scripts/perf_arranque.py [repeticiones]
import_ms (import app) · create_ms (create_app: importa las rutas) · lifespan_ms (arranque: skills, plugins, MCP, bases) ·
health_ms (primera petición) · rss_mb · mods (módulos cargados). Mediana de las repeticiones. Para el detalle por módulo:
  cd backend && python -X importtime -c "import app; app.create_app()" 2> importtime.txt
"""
import json
import os
import statistics
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CODE = r'''
import json, resource, sys, time
t0 = time.perf_counter()
import app
t1 = time.perf_counter()
a = app.create_app()
t2 = time.perf_counter()
from fastapi.testclient import TestClient
with TestClient(a, headers={"X-Andromeda-Token": "perf-token"}) as c:
    t3 = time.perf_counter()
    c.get("/api/health")
    t4 = time.perf_counter()
print(json.dumps({"import_ms": (t1 - t0) * 1e3, "create_ms": (t2 - t1) * 1e3, "lifespan_ms": (t3 - t2) * 1e3,
                  "health_ms": (t4 - t3) * 1e3, "rss_mb": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024,
                  "mods": len(sys.modules)}))
'''


def main() -> int:
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 3
    res = []
    for _ in range(n):
        with tempfile.TemporaryDirectory(prefix="perf-arranque-") as d:
            env = {"PATH": os.environ.get("PATH", ""), "HOME": d, "ANDROMEDA_DATA_DIR": d, "ANDROMEDA_ENVIRONMENT": "test",
                   "ANDROMEDA_RATE_LIMIT": "0", "ANDROMEDA_SESSION_TOKEN": "perf-token", "ANDROMEDA_SECRETS_BACKEND": "file",
                   "OLLAMA_HOST": "http://127.0.0.1:9", "PYTHONDONTWRITEBYTECODE": "1"}
            out = subprocess.run([sys.executable, "-c", CODE], cwd=os.path.join(REPO, "backend"), env=env,
                                 capture_output=True, text=True, timeout=180)
        line = [ln for ln in out.stdout.splitlines() if ln.startswith("{")]
        if not line:
            print(out.stderr[-2000:])
            return 1
        res.append(json.loads(line[-1]))
    print(json.dumps({k: round(statistics.median(r[k] for r in res), 1) for k in res[0]}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
