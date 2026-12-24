#!/usr/bin/env python3
"""perf_reposo_fugas.py — PERF-ARCH 2: CPU en reposo, hilos que despiertan y fugas de memoria en una sesión larga.

  python scripts/perf_reposo_fugas.py [turnos=150] [segundos_reposo=15]
1. Arranca la app en proceso (modelo falso instantáneo, sin Ollama) y la deja ociosa: CPU consumida (user+sys) por segundo y hilos vivos.
2. Encadena N turnos del agente (con una llamada a herramienta cada uno): RSS (pico y actual), objetos vivos y las líneas que más
   memoria retienen según tracemalloc (diferencia entre el turno 20 y el final). Una pendiente de RSS ≈ 0 tras el calentamiento = sin fuga.
"""
import atexit
import gc
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import tracemalloc

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "backend"))
_tmp = tempfile.mkdtemp(prefix="perf-reposo-")
atexit.register(shutil.rmtree, _tmp, True)
os.makedirs(f"{_tmp}/ws")
os.environ.update(ANDROMEDA_WORKSPACE=f"{_tmp}/ws", ANDROMEDA_DATA_DIR=f"{_tmp}/datos", ANDROMEDA_ENVIRONMENT="test",
                  ANDROMEDA_RATE_LIMIT="0", ANDROMEDA_SESSION_TOKEN="perf-token", ANDROMEDA_SINGLE_MODEL="0",
                  ANDROMEDA_SECRETS_BACKEND="file", OLLAMA_HOST="http://127.0.0.1:9", ANDROMEDA_OLLAMA_BASE_URL="http://127.0.0.1:9", HOME=_tmp)


def rss_mb() -> float:
    from app.core.footprint import rss_bytes
    rss = rss_bytes()
    if rss is None:
        raise RuntimeError("RSS actual no disponible. Instala psutil para este banco.")
    return rss / 2**20


def cpu_s() -> float:
    t = os.times()
    return t.user + t.system


def main() -> int:
    import logging
    import warnings
    logging.disable(logging.CRITICAL)
    warnings.filterwarnings("ignore")
    import app.routes.agent as ar
    from app.agent import capabilities as caps_mod
    from app.agent.loop import ModelReply
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 150
    reposo = float(sys.argv[2]) if len(sys.argv) > 2 else 15.0
    st = {"k": 0}

    def fabrica(base, model, **k):
        async def chat(messages, opts):
            st["k"] += 1
            if st["k"] % 2 == 1:
                return ModelReply("", [{"name": "list_dir", "arguments": {"path": "."}}])
            return ModelReply("hecho")
        return chat

    async def caps(*a, **k):
        return caps_mod.ModelCaps(tools=True)

    async def sin_digest(*a, **k):
        return ""
    ar.make_chat, ar.model_capabilities = fabrica, caps
    import app.core.model_class as mc
    mc.digest_of = sin_digest
    from fastapi.testclient import TestClient

    from app import create_app
    out: dict = {}
    with TestClient(create_app(), headers={"X-Andromeda-Token": "perf-token"}) as c:
        c.get("/api/health")
        time.sleep(1.0)
        h0, c0, t0 = threading.active_count(), cpu_s(), time.time()
        time.sleep(reposo)
        out["reposo"] = {"segundos": reposo, "cpu_s_por_s": round((cpu_s() - c0) / (time.time() - t0), 4), "hilos": h0,
                         "hilos_nombres": sorted(t.name for t in threading.enumerate())}
        hist, rss, snap = [], [], None
        gc.collect()
        from app.observability import diagnostics
        tracemalloc.start(1)  # La comparación solo utiliza la línea de asignación.
        for i in range(n):
            hist.append({"role": "user", "content": f"turno {i}: explica algo sobre el archivo notas.md"})
            hist[:] = hist[-12:]                                 # historial acotado como haría la UI tras compactar
            jid = c.post("/api/agent/jobs", json={"messages": hist, "model": "qwen3:8b", "conv_id": "perf"}).json()["job_id"]
            deadline = time.monotonic() + 30
            while (status := c.get(f"/api/agent/jobs/{jid}").json()["status"]) not in ("done", "error", "cancelled"):
                if time.monotonic() > deadline:
                    raise RuntimeError(f"El turno {i + 1} excedió los 30 s")

                time.sleep(0.002)
            if status != "done":
                raise RuntimeError(f"El turno {i + 1} terminó con estado {status}")
            hist.append({"role": "assistant", "content": "hecho"})
            if i == 19:
                gc.collect()
                snap = tracemalloc.take_snapshot()
            if i % 10 == 0:
                rss.append(round(rss_mb(), 1))
        gc.collect()
        fin = tracemalloc.take_snapshot()
        out["fugas"] = {"turnos": n, "rss_mb_cada_10_turnos": rss, "objetos_gc": len(gc.get_objects()), "hilos_final": threading.active_count()}
        out["fugas"]["diagnostico"] = {k:v for k,v in diagnostics.stats().items() if k in ("total","approx_bytes","max_bytes")}
        if snap:
            dif = fin.compare_to(snap, "lineno")[:8]
            out["fugas"]["mayor_crecimiento_tras_turno_20"] = [f"{d.traceback[0].filename.replace(REPO, '')}:{d.traceback[0].lineno} "
                                                              f"+{d.size_diff / 1024:.0f} KiB (+{d.count_diff} obj)" for d in dif]
        xs = rss[2:]
        if len(xs) > 3:
            out["fugas"]["pendiente_mb_por_100_turnos"] = round((xs[-1] - xs[0]) / ((len(xs) - 1) * 10) * 100, 2)
    print(json.dumps(out, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
