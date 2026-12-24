#!/usr/bin/env python3
"""perf_turno_agente.py — PERF-ARCH: latencia por turno del agente FUERA del modelo.

POST /api/agent/jobs con un modelo falso instantáneo (sin Ollama): mide el tiempo de pared por turno (POST → done), el tiempo
hasta la 1.ª llamada al modelo (registro de herramientas, prompt, memoria, skills) y la latencia de las rutas que la UI sondea.
  python scripts/perf_turno_agente.py [n_turnos] [--tools] [--profile]
--tools: cada turno hace una llamada a herramienta (list_dir) y luego responde. --profile: cProfile de backend/app.
Los números dependen del equipo: compara antes/después en la MISMA máquina.
"""
import atexit
import json
import os
import shutil
import statistics
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "backend"))
_tmp = tempfile.mkdtemp(prefix="perf-turno-")
atexit.register(shutil.rmtree, _tmp, True)
os.makedirs(f"{_tmp}/ws")
os.environ.update(ANDROMEDA_WORKSPACE=f"{_tmp}/ws", ANDROMEDA_DATA_DIR=f"{_tmp}/datos", ANDROMEDA_ENVIRONMENT="test",
                  ANDROMEDA_RATE_LIMIT="0", ANDROMEDA_SESSION_TOKEN="perf-token", ANDROMEDA_SINGLE_MODEL="0",
                  ANDROMEDA_SECRETS_BACKEND="file", OLLAMA_HOST="http://127.0.0.1:9", ANDROMEDA_OLLAMA_BASE_URL="http://127.0.0.1:9",
                  HOME=_tmp)


def main() -> int:
    import logging
    import warnings
    logging.disable(logging.CRITICAL)
    warnings.filterwarnings("ignore")
    import app.routes.agent as ar
    from app.agent import capabilities as caps_mod
    from app.agent.loop import ModelReply
    n = int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].isdigit() else 20
    tools = "--tools" in sys.argv

    class St:
        t0 = 0.0
        first = None
        k = 0

    def fabrica(base, model, **k):
        async def chat(messages, opts):
            if St.first is None:
                St.first = time.perf_counter() - St.t0
            St.k += 1
            if tools and St.k % 2 == 1:
                return ModelReply("", [{"name": "list_dir", "arguments": {"path": "."}}])
            return ModelReply("hecho")
        return chat

    async def caps(*a, **k):
        return caps_mod.ModelCaps(tools=True)

    async def sin_digest(*a, **k):
        return ""
    ar.make_chat = fabrica
    ar.model_capabilities = caps
    try:
        import app.core.model_class as mc
        mc.digest_of = sin_digest
    except ImportError:
        pass
    from fastapi.testclient import TestClient

    from app import create_app
    c = TestClient(create_app(), headers={"X-Andromeda-Token": "perf-token"})
    walls, firsts = [], []
    prof = None
    if "--profile" in sys.argv:
        import cProfile
        prof = cProfile.Profile()
    with c:
        hist = []
        for i in range(n + 2):                       # 2 turnos de calentamiento
            hist.append({"role": "user", "content": f"turno {i}: explica algo sobre el archivo notas.md y recuerda el contexto"})
            St.t0, St.first = time.perf_counter(), None
            if prof and i >= 2:
                prof.enable()
            r = c.post("/api/agent/jobs", json={"messages": hist, "model": "qwen3:8b", "conv_id": "perf"})
            if "job_id" not in r.json():
                print(r.status_code, r.text[:500])
                return 1
            jid = r.json()["job_id"]
            while True:
                p = c.get(f"/api/agent/jobs/{jid}").json()
                if p["status"] in ("done", "error", "cancelled"):
                    break
                time.sleep(0.002)
            w = time.perf_counter() - St.t0
            if prof and i >= 2:
                prof.disable()
            if i >= 2:
                walls.append(w * 1e3)
                firsts.append((St.first or 0) * 1e3)
            hist.append({"role": "assistant", "content": "hecho"})
            if p["status"] != "done":
                print("estado", p["status"], p.get("error"))
                return 1
        lat = {}
        for path in ["/api/session/perf/events?after=0&limit=1000", "/api/agent/jobs", "/api/inference/health", "/api/models/pulls",
                     "/api/browser/handoff", "/api/uistate"]:
            ts = []
            for _ in range(30):
                t = time.perf_counter()
                rr = c.get(path)
                ts.append((time.perf_counter() - t) * 1e3)
            lat[path] = {"p50_ms": round(statistics.median(ts), 2), "max_ms": round(max(ts), 2), "code": rr.status_code}
    print(json.dumps({"turnos": len(walls), "turno_p50_ms": round(statistics.median(walls), 1),
                      "turno_p90_ms": round(sorted(walls)[max(0, int(len(walls) * .9) - 1)], 1),
                      "hasta_modelo_p50_ms": round(statistics.median(firsts), 1), "sondeos": lat}, indent=1))
    if prof:
        import io
        import pstats
        s = io.StringIO()
        pstats.Stats(prof, stream=s).sort_stats("cumulative").print_stats("backend/app", 50)
        print(s.getvalue()[-12000:])
    return 0


if __name__ == "__main__":
    sys.exit(main())
