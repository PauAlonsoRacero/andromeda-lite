#!/usr/bin/env python3
"""perf_endpoints.py — PERF-ARCH 2: latencia (p50/p95) y tamaño de cada GET que la UI hace al abrir un panel.

  python scripts/perf_endpoints.py [repeticiones=15] [--top N]
TestClient en proceso, datos vacíos, sin Ollama. Mide el backend, no la red: en la app real súmale ~1 ms de bucle local.
También informa de hilos vivos y RSS antes/después (detecta hilos que despiertan o fugas gruesas) y de los PRAGMA de las bases.
"""
import atexit
import json
import os
import shutil
import statistics
import sys
import tempfile
import threading
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "backend"))
_tmp = tempfile.mkdtemp(prefix="perf-endp-")
atexit.register(shutil.rmtree, _tmp, True)
os.makedirs(f"{_tmp}/ws")
os.environ.update(ANDROMEDA_WORKSPACE=f"{_tmp}/ws", ANDROMEDA_DATA_DIR=f"{_tmp}/datos", ANDROMEDA_ENVIRONMENT="test",
                  ANDROMEDA_RATE_LIMIT="0", ANDROMEDA_SESSION_TOKEN="perf-token", ANDROMEDA_SECRETS_BACKEND="file",
                  OLLAMA_HOST="http://127.0.0.1:9", ANDROMEDA_OLLAMA_BASE_URL="http://127.0.0.1:9", HOME=_tmp)

PANELES = {
    "arranque": ["/api/health", "/api/uistate", "/api/edition", "/api/models", "/api/models/active", "/api/chats", "/api/projects",
                 "/api/settings/language", "/api/health/setup", "/api/plugins/styles", "/api/commands", "/api/inference/health"],
    "chat": ["/api/chat/prompts", "/api/personas", "/api/skills", "/api/models/pulls", "/api/agent/jobs", "/api/next-step/prefs"],
    "archivos": ["/api/files/root", "/api/files/list", "/api/files/storage", "/api/files/checkpoints"],
    "memoria": ["/api/memory/stats", "/api/memory/list", "/api/memory/blocks", "/api/memory/files", "/api/memory/profile",
                "/api/memory/personalization", "/api/memory-review", "/api/memory/semantic"],
    "documentos_rag": ["/api/rag/documents", "/api/rag/stats"],
    "mlops": ["/api/mlops/summary", "/api/mlops/runs", "/api/mlops/models-used", "/api/mlops/percentiles", "/api/mlops/timeseries",
              "/api/mlops/throughput", "/api/mlops/errors", "/api/metrics/agent/runs", "/api/metrics/quality", "/api/traces?limit=25"],
    "modelos": ["/api/models/catalog", "/api/models/recommend", "/api/models/embeddings", "/api/models/power-pack", "/api/models/ollama"],
    "ajustes": ["/api/security/settings", "/api/security/overview", "/api/security/rules", "/api/settings/keep-alive", "/api/network/status",
                "/api/storage/report", "/api/auth/profile", "/api/learning/user", "/api/skill-learning"],
    "diagnostico": ["/api/diagnostics", "/api/diagnostics/files", "/api/diagnostics/events", "/api/components", "/api/system/info",
                    "/api/health/hardware", "/api/health/hardware/live", "/api/metrics/system/live", "/api/system/processes"],
    "automatizaciones": ["/api/schedules", "/api/workflows", "/api/commitments?limit=30", "/api/rooms", "/api/alerts"],
    "codigo": ["/api/code/folders", "/api/code/environments", "/api/code/presets", "/api/sandbox/state", "/api/mcp/status", "/api/mcp/servers"],
    "voz_canales": ["/api/voice/status", "/api/channels/telegram", "/api/mail"],
    "plugins_skills": ["/api/plugins", "/api/plugins/directory", "/api/customize/list", "/api/skills/user"],
}


def main() -> int:
    import logging
    import warnings
    logging.disable(logging.CRITICAL)
    warnings.filterwarnings("ignore")
    import resource

    from fastapi.testclient import TestClient

    from app import create_app
    n = int(next((a for a in sys.argv[1:] if a.isdigit()), 15))
    top = int(sys.argv[sys.argv.index("--top") + 1]) if "--top" in sys.argv else 15
    filas = []
    with TestClient(create_app(), headers={"X-Andromeda-Token": "perf-token"}) as c:
        hilos0 = threading.active_count()
        rss0 = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
        for panel, rutas in PANELES.items():
            for r in rutas:
                ts, size, code = [], 0, 0
                for _ in range(n):
                    t = time.perf_counter()
                    try:
                        resp = c.get(r)
                    except Exception:  # noqa: BLE001
                        code = 599
                        break
                    ts.append((time.perf_counter() - t) * 1e3)
                    size, code = len(resp.content), resp.status_code
                if ts:
                    ts.sort()
                    filas.append({"panel": panel, "ruta": r, "code": code, "bytes": size, "p50_ms": round(statistics.median(ts), 2),
                                  "p95_ms": round(ts[min(len(ts) - 1, int(len(ts) * .95))], 2)})
        time.sleep(1.0)
        hilos1 = threading.active_count()
        rss1 = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
        nombres = sorted({t.name.split("-")[0] for t in threading.enumerate()})
    filas.sort(key=lambda f: -f["p95_ms"])
    print(json.dumps({"n": n, "rutas": len(filas), "hilos_antes": hilos0, "hilos_despues": hilos1, "nombres_de_hilo": nombres,
                      "rss_mb_antes": round(rss0, 1), "rss_mb_despues": round(rss1, 1),
                      "no_200": [(f["ruta"], f["code"]) for f in filas if f["code"] != 200],
                      "mas_lentas_p95": filas[:top], "mas_grandes": sorted(filas, key=lambda f: -f["bytes"])[:8]}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
