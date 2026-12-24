#!/usr/bin/env python3
"""perf_prefijo.py: cuánto prompt vuelve a leer el modelo en cada paso del agente (E14, caché de prefijo).

Ejecuta el camino real de Andromeda Code (POST /api/agent/jobs) con un modelo de guion y aplica a cada petición las reglas de la
caché de prefijo de Ollama: solo vale el prefijo idéntico y, en modelos híbridos (Mamba) sobre MLX, solo se retoma en un punto guardado
(cada 8192 tokens, cerca del final de cada prompt y donde dos prompts se separan). No usa Ollama ni la red.

  python scripts/perf_prefijo.py [--pasos 20] [--ctx 32768] [--turnos 2] [--detalle] [--json]

Los tokens son estimados (trozos de palabra y signos): sirve para comparar dos versiones, no para predecir segundos exactos.
"""
import argparse
import atexit
import dataclasses
import json
import os
import re
import shutil
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TROZO = re.compile(r"\w{1,5}|[^\w\s]|\n")
INTERVALO = 8192            # mlxrunner/prefix_cache.go: prefillSnapshotInterval
COLA = 4                    # punto que se guarda justo antes del final de cada prompt (prefillSnapshotOffsets)
MODELO = "nemotron-3.5-lightning:30b"


def render(messages: list[dict], opts: dict) -> str:
    """Mismo orden que la plantilla de Nemotron en Ollama: system[0] + herramientas, y después cada mensaje en su sitio."""
    out, resto = [], list(messages)
    base = resto.pop(0)["content"] if resto and resto[0].get("role") == "system" else ""
    out.append("<|im_start|>system\n" + str(base) + "\n\n# Tools\n" + json.dumps(opts.get("tools") or [], ensure_ascii=False) + "<|im_end|>\n")
    for m in resto:
        tc = "".join(json.dumps(t, ensure_ascii=False) for t in m.get("tool_calls") or [])
        out.append(f"<|im_start|>{m.get('role')}\n{m.get('content') or ''}{tc}<|im_end|>\n")
    return "".join(out) + "<|im_start|>assistant\n<think>\n"


def tokens(texto: str) -> int:
    return sum(1 for _ in TROZO.finditer(texto))


def comun(a: str, b: str) -> int:
    lo, hi = 0, min(len(a), len(b))
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if a[:mid] == b[:mid]:
            lo = mid
        else:
            hi = mid - 1
    return lo


class Cache:
    """Puntos de retorno del motor. `comun` = lo que se ahorraría un motor que puede volver a cualquier token."""

    def __init__(self):
        self.vistos: list[tuple[str, set[int]]] = []

    def pide(self, texto: str) -> dict:
        n = tokens(texto)
        mejor, prefijo = 0, 0
        for previo, puntos in self.vistos:
            c = tokens(texto[:comun(previo, texto)])
            prefijo = max(prefijo, c)
            mejor = max([mejor, *(p for p in puntos if p <= c)])
        puntos = {k for k in range(INTERVALO - 1, n, INTERVALO)} | {max(0, n - COLA)} | ({prefijo} if prefijo else set())
        self.vistos.append((texto, puntos))
        return {"prompt": n, "comun": prefijo, "cache": mejor, "releido": n - mejor}


def guion(paso: int, pasos: int):
    """Una tarea de Code parecida a la del diagnóstico del 23-dic: plan, lecturas, una escritura larga, ediciones y comandos."""
    items = ["leer el proyecto", "escribir el informe", "revisar y cerrar"]

    def plan(h):
        return {"name": "update_plan", "arguments": {"items": [
            {"text": t, "status": "done" if i < h else "in_progress" if i == h else "pending"} for i, t in enumerate(items)]}}
    if paso == pasos:
        return []
    if paso == 1:
        return [plan(0)]
    if paso == 10:
        return [{"name": "write_file", "arguments": {"path": "informe.md", "content": "\n".join(f"Línea {i} del informe." for i in range(700))}}]
    if paso == 11:
        return [plan(1)]
    if paso == pasos - 2:
        return [plan(2)]
    if paso > 11 and paso % 3 == 0:
        return [{"name": "edit_file", "arguments": {"path": "informe.md", "old_string": f"Línea {paso} del informe.",
                                                    "new_string": f"Línea {paso} revisada."}}]
    if paso > 11 and paso % 3 == 1:
        return [{"name": "list_dir", "arguments": {"path": "."}}]
    return [{"name": "read_file", "arguments": {"path": f"modulo_{paso}.py"}}]


def medir(pasos: int, ctx: int, turnos: int) -> list[dict]:
    tmp = tempfile.mkdtemp(prefix="perf-prefijo-")
    atexit.register(shutil.rmtree, tmp, True)
    proy = os.path.join(tmp, "ws", "proyecto")
    os.makedirs(proy)
    for i in range(1, pasos + 2):
        with open(os.path.join(proy, f"modulo_{i}.py"), "w", encoding="utf-8") as f:
            f.write("\n".join(f"def funcion_{i}_{j}(valor):\n    return valor * {j} + {i}  # paso {j} del módulo" for j in range(60)))
    with open(os.path.join(proy, "ANDROMEDA.md"), "w", encoding="utf-8") as f:
        f.write("# Reglas del proyecto\n" + "\n".join(f"- Regla {i}: mantén el módulo {i} con nombres claros y sin dependencias nuevas."
                                                       for i in range(160)))
    os.environ.update(ANDROMEDA_WORKSPACE=os.path.join(tmp, "ws"), ANDROMEDA_DATA_DIR=os.path.join(tmp, "datos"),
                      ANDROMEDA_ENVIRONMENT="test", ANDROMEDA_RATE_LIMIT="0", ANDROMEDA_SESSION_TOKEN="perf-token",
                      ANDROMEDA_SINGLE_MODEL="0", ANDROMEDA_SECRETS_BACKEND="file", OLLAMA_HOST="http://127.0.0.1:9",
                      ANDROMEDA_OLLAMA_BASE_URL="http://127.0.0.1:9", HOME=tmp)
    sys.path.insert(0, os.path.join(REPO, "backend"))
    import logging
    import warnings
    logging.disable(logging.CRITICAL)
    warnings.filterwarnings("ignore")
    import app.routes.agent as ar
    from app.agent import capabilities as caps_mod
    from app.agent.loop import ModelReply
    from app.context import numctx
    from app.providers import model_class as mc
    cache, filas, st = Cache(), [], {"paso": 0, "turno": 0}

    def fabrica(base, model, **k):
        async def chat(messages, opts):
            st["paso"] += 1
            texto = render(messages, opts)
            fila = {"turno": st["turno"], "paso": st["paso"], "mensajes": len(messages), **cache.pide(texto)}
            filas.append(fila)
            calls = [] if "ÚLTIMO TURNO" in str(messages[-1].get("content")) else guion(st["paso"], pasos)
            return ModelReply("" if calls else "Hecho.", calls,
                              {"prompt_eval_count": fila["prompt"], "eval_count": 80, "prompt_eval_cached_count": fila["cache"]})
        return chat

    async def caps(*a, **k):
        return caps_mod.ModelCaps(tools=True)

    async def sin_digest(*a, **k):
        return ""
    elegir = numctx.SessionNumCtx.get

    def fijo(self, *a, **k):
        return dataclasses.replace(elegir(self, *a, **k), num_ctx=ctx)
    ar.make_chat, ar.model_capabilities, mc.digest_of, numctx.SessionNumCtx.get = fabrica, caps, sin_digest, fijo
    from fastapi.testclient import TestClient

    from app import create_app
    with TestClient(create_app(), headers={"X-Andromeda-Token": "perf-token"}) as c:
        fid = c.post("/api/code/folders", json={"path": proy, "trusted": True}).json()["id"]
        c.post(f"/api/code/folders/{fid}/trust", json={"trusted": True})
        hist = []
        for t in range(turnos):
            st.update(paso=0, turno=t + 1)
            hist.append({"role": "user", "content": "Lee el proyecto y escribe un informe completo en informe.md." if t == 0
                         else "Ahora revisa el informe y corrige lo que falte."})
            r = c.post("/api/agent/jobs", json={"messages": hist, "model": MODELO, "conv_id": "perf-prefijo", "folder_id": fid,
                                                "permission_mode": "accept_edits", "max_rounds": pasos + 5}).json()
            if "job_id" not in r:
                raise SystemExit(f"no se pudo lanzar el trabajo: {r}")
            limite = time.time() + 120
            while True:
                p = c.get(f"/api/agent/jobs/{r['job_id']}").json()
                for a in p.get("pending") or p.get("approvals") or []:
                    c.post(f"/api/agent/jobs/{r['job_id']}/approve", json={"id": a["id"], "allow": True, "decision": "allow"})
                if p["status"] in ("done", "error", "cancelled"):
                    break
                if time.time() > limite:
                    raise SystemExit(f"el trabajo no termina: {json.dumps(p, ensure_ascii=False)[-800:]}")
                time.sleep(0.02)
            if p["status"] != "done":
                raise SystemExit(f"trabajo {p['status']}: {p.get('error')}")
            hist.append({"role": "assistant", "content": "Hecho."})
    medir.peticiones = [t for t, _ in cache.vistos]
    return filas


def resumen(filas: list[dict]) -> dict:
    total = sum(f["prompt"] for f in filas)
    return {"llamadas": len(filas), "prompt_tokens": total, "releidos": sum(f["releido"] for f in filas),
            "releido_pct": round(100 * sum(f["releido"] for f in filas) / max(total, 1), 1),
            "releidos_sin_puntos": sum(f["prompt"] - f["comun"] for f in filas)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pasos", type=int, default=20)
    ap.add_argument("--ctx", type=int, default=32768)
    ap.add_argument("--turnos", type=int, default=2)
    ap.add_argument("--detalle", action="store_true")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--volcar", help="carpeta donde guardar cada prompt")
    a = ap.parse_args()
    filas = medir(a.pasos, a.ctx, a.turnos)
    if a.volcar:
        os.makedirs(a.volcar, exist_ok=True)
        for i, t in enumerate(medir.peticiones):
            with open(os.path.join(a.volcar, f"{i:03d}.txt"), "w", encoding="utf-8") as f:
                f.write(t)
    if a.json:
        print(json.dumps({"filas": filas, "resumen": resumen(filas)}, ensure_ascii=False, indent=1))
        return 0
    if a.detalle:
        for f in filas:
            print(f"turno {f['turno']} paso {f['paso']:2}  mensajes {f['mensajes']:3}  prompt {f['prompt']:6}  común {f['comun']:6}"
                  f"  en caché {f['cache']:6}  releído {f['releido']:6}")
    print(json.dumps(resumen(filas), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
