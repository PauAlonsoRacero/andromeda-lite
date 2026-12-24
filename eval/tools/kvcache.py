"""Prueba de la caché KV de Ollama frente a la carga diferida de herramientas — Fase 13.

    python eval/tools/kvcache.py --model qwen3:8b [--reps 3] [--url http://127.0.0.1:11434]

NOTA (Ollama 0.13.3 probado a mano): `prompt_eval_count` cuenta el prompt ENTERO aunque venga de caché, así que la señal fiable es el
TIEMPO de pared: un cambio al final del prompt cuesta ≈70-200 ms; uno al principio, 1,4-4 s (prompt de ≈1500 tokens).

Idea: Ollama reutiliza el prefijo idéntico del prompt entre peticiones. Se envían DOS peticiones seguidas y se mira cuántos tokens del
prompt tuvo que evaluar la SEGUNDA (`prompt_eval_count`; tiempo en `prompt_eval_duration`). Cuanto menor, más prefijo se reutilizó.
Escenarios (cada uno con un prefijo único para que la primera petición sea siempre en frío):
  estable        mismo system, la conversación crece                         → referencia: lo mejor posible
  diferida_nuevo se carga una herramienta entre turnos, diseño ACTUAL (anuncio primero, cargadas al final)
  diferida_viejo se carga una herramienta entre turnos, diseño ANTERIOR (cargadas antes del anuncio)
  select_cambia  el selector ofrece OTRAS herramientas en el segundo mensaje  → lo que pasa hoy en modo `select`
Resultado: `reutilizado = 1 - evaluados_2 / evaluados_en_frío_del_mismo_prompt`. LÍMITES: depende de la versión de Ollama (algunas no
informan `prompt_eval_count` cuando todo está en caché → sale None); catálogo sintético; mide el efecto en Ollama, no en la calidad.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import random
import statistics
import sys
import time
import uuid
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, os.environ.get("ANDROMEDA_EVAL_BACKEND") or str(ROOT / "backend"))
sys.path.insert(0, str(Path(__file__).parent))

from ondemand_tasks import CATALOG  # noqa: E402

from app.mcp.deferred import SEARCH_NAME, DeferredToolbox  # noqa: E402
from app.mcp.executor import MCPExecutor  # noqa: E402

BASE = "Eres Andromeda, un asistente local. Responde en español, breve y directo."
RELLENO_CAR = 6000          # ≈1500 tokens de instrucciones/memoria ANTES de las herramientas, como en el prompt real de Andromeda


def _relleno(n_car: int) -> str:
    base = "Contexto fijo del usuario y del proyecto que no cambia entre turnos: preferencias de estilo, reglas de seguridad y notas. "
    return "\n" + (base * (n_car // len(base) + 1))[:n_car] + "\n"
Q1 = "¿Qué archivos he modificado en el repositorio?"
A1 = "Voy a mirarlo."
Q2 = "Ahora enséñame los últimos commits."


class _Mgr:
    tools = CATALOG
    _all_tools = CATALOG


def _sys_deferred(loaded: list[str], viejo: bool) -> str:
    box = DeferredToolbox(CATALOG, "")
    for n in loaded:
        box.search(f"select:{n}")
    ex = MCPExecutor(_Mgr(), deferred=box)
    if not viejo:
        return BASE + ex._tools_system_injection()
    # Diseño anterior a esta fase: herramientas cargadas ANTES del anuncio de nombres (el anuncio queda después del cambio).
    cargadas = "\n".join(f'- "{t.name}": {t.description}' for t in box.loaded_tools())
    return (f"{BASE}\n\nTIENES ACCESO A ESTAS HERRAMIENTAS:\n{cargadas}\n{box.search_tool_description()}\n"
            f"\nOTRAS HERRAMIENTAS (solo nombres):\n{box.announce()}\n\nCÓMO USARLAS: <tool_call>{{\"tool\": \"x\", \"input\": {{}}}}</tool_call>\n")


def _sys_select(names: list[str]) -> str:
    return BASE + MCPExecutor(_Mgr(), tools=[t for t in CATALOG if t.name in names])._tools_system_injection()


def escenarios() -> dict:
    """nombre → (system_1, system_2, mensajes_1, mensajes_2)"""
    m1 = [{"role": "user", "content": Q1}]
    m2 = [*m1, {"role": "assistant", "content": A1}, {"role": "user", "content": Q2}]
    est = _sys_deferred([], False)
    return {
        "estable": (est, est, m1, m2),
        "diferida_nuevo": (_sys_deferred([], False), _sys_deferred(["git_status"], False), m1, m2),
        "diferida_viejo": (_sys_deferred([], True), _sys_deferred(["git_status"], True), m1, m2),
        "select_cambia": (_sys_select(["git_status", "git_log"]), _sys_select(["git_log", "git_diff"]), m1, m2),
    }


async def _chat(c, url, model, system, messages, num_ctx):
    t0 = time.perf_counter()
    r = await c.post(f"{url}/api/chat", json={"model": model, "stream": False, "keep_alive": "30m",
                                              "options": {"temperature": 0, "num_predict": 1, "num_ctx": num_ctx},
                                              "messages": [{"role": "system", "content": system}, *messages]}, timeout=300.0)
    r.raise_for_status()
    wall = (time.perf_counter() - t0) * 1000          # tiempo real de pared: no depende de qué campos informe esta versión de Ollama
    d = r.json()
    return d.get("prompt_eval_count"), wall


async def medir(url, model, reps, num_ctx, relleno=RELLENO_CAR, seed=11):
    out = {}
    async with httpx.AsyncClient(trust_env=False) as c:
        await _chat(c, url, model, "calentamiento " + uuid.uuid4().hex, [{"role": "user", "content": "hola"}], num_ctx)     # carga el modelo
        esc = list(escenarios().items())
        random.Random(seed).shuffle(esc)              # el orden no debe favorecer a ningún escenario (calentamiento de la GPU, temperatura)
        pad = _relleno(relleno)
        for nombre, (s1, s2, m1, m2) in esc:
            s1, s2 = s1.replace(BASE, BASE + pad, 1), s2.replace(BASE, BASE + pad, 1)
            filas = []
            for _ in range(reps):
                nonce = f"[sesión {uuid.uuid4().hex}]\n"                      # prefijo único: la 1.ª petición es siempre en frío
                _p, primero = await _chat(c, url, model, nonce + s1, m1, num_ctx)
                # Ollama 0.13 no siempre reutiliza a la primera: se repite la 1.ª petición hasta que baja de la mitad (o 4 veces) para
                # medir el coste del SIGUIENTE turno con el prefijo ya caliente, que es lo que ocurre en una conversación real.
                for _ in range(4):
                    _p, t = await _chat(c, url, model, nonce + s1, m1, num_ctx)
                    if t < 0.5 * primero:
                        break
                p2, ms2 = await _chat(c, url, model, nonce + s2, m2, num_ctx)
                frio, ms_frio = await _chat(c, url, model, f"[frío {uuid.uuid4().hex}]\n" + s2, m2, num_ctx)     # mismo prompt 2, sin caché
                filas.append({"evaluados_2": p2, "evaluados_frio": frio, "ms_2": round(ms2, 1), "ms_frio": round(ms_frio, 1)})      # ms = tiempo de pared de la petición (≈ prompt, num_predict=1)
            ok = [f for f in filas if f["evaluados_2"] is not None and f["evaluados_frio"]]
            med = lambda k: round(statistics.median(f[k] for f in ok), 1) if ok else None      # noqa: E731
            e2, ef = med("evaluados_2"), med("evaluados_frio")
            m2, mf = med("ms_2"), med("ms_frio")
            out[nombre] = {"evaluados_2": e2, "evaluados_frio": ef, "ms_2": m2, "ms_frio": mf,
                           "reutilizado": round(1 - e2 / ef, 3) if e2 is not None and ef else None,
                           "ahorro_tiempo": round(1 - m2 / mf, 3) if m2 is not None and mf else None, "reps": filas}
    # Control: en «estable» DEBE haber reutilización. Si ni el contador ni el tiempo la muestran, esta medición no es fiable.
    c = out.get("estable", {})
    out["_senal_valida"] = bool((c.get("reutilizado") or 0) > 0.2 or (c.get("ahorro_tiempo") or 0) > 0.2)
    return out


def tabla(r: dict) -> str:
    l = ["| Escenario | Tokens evaluados (2.ª) | En frío | Reutilizado (tokens) | ms 2.ª | ms frío | Ahorro de tiempo |", "|---|---:|---:|---:|---:|---:|---:|"]
    for n, v in r.items():
        if n.startswith("_"):
            continue
        l.append(f'| {n} | {v["evaluados_2"]} | {v["evaluados_frio"]} | {v["reutilizado"]} | {v["ms_2"]} | {v["ms_frio"]} | {v["ahorro_tiempo"]} |')
    if not r.get("_senal_valida", True):
        l.append("\n⚠ El control «estable» no muestra reutilización (ni en tokens ni en tiempo): esta medición NO permite concluir nada sobre la caché.")
    return "\n".join(l)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="qwen3:8b")
    ap.add_argument("--url", default="http://127.0.0.1:11434")
    ap.add_argument("--reps", type=int, default=5)
    ap.add_argument("--relleno", type=int, default=RELLENO_CAR, help="caracteres de contexto fijo antes de las herramientas (0 = ninguno)")
    ap.add_argument("--num-ctx", type=int, default=8192)
    ap.add_argument("--out", default="")
    a = ap.parse_args()
    from ondemand_live import check_ollama          # mensaje claro si Ollama no está en marcha o falta el modelo
    asyncio.run(check_ollama(a.url, a.model))
    res = asyncio.run(medir(a.url, a.model, a.reps, a.num_ctx, a.relleno))
    print(tabla(res))
    out = a.out or str(ROOT / "eval/results" / f"kvcache-{a.model.replace(':', '_')}-{time.strftime('%Y%m%d-%H%M')}.json")
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    Path(out).write_text(json.dumps({"modelo": a.model, "resultados": res, "buscar": SEARCH_NAME}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nGuardado en {out}  ← envíame este archivo")
