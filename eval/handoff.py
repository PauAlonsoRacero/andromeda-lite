"""NEW-109 · medición A/B del relevo capaz → eficiente dentro de una tarea (Lite: un solo LLM cargado; el relevo es SECUENCIAL).

Brazos (mismas tareas, mismo orden, temperatura 0 y semilla fija):
  solo_capaz · solo_eficiente · capaz→eficiente (planifica el capaz, ejecuta el eficiente) · eficiente→capaz (dirección inversa).
Cada brazo empieza en frío (se descargan los LLM con keep_alive 0) para que la carga cuente igual en todos.

Tareas propias y comprobables: el planificador ordena una lista de operaciones y el ejecutor las resuelve una a una respondiendo
SOLO con el número; la calidad es la fracción de resultados exactos (un PROXY de calidad, no una medida general del modelo).

    python -m eval.handoff --simulado                                  # A/B simulado con perfiles-modelos.json (NO es una medición)
    python -m eval.handoff --capaz gemma3:27b --eficiente lfm2.5:24b   # real contra el Ollama local (solo modelos locales)

Resultados en eval/results/handoff-sim-*.json o handoff-live-*.json. Un resultado real vale SOLO para esos modelos y ese equipo.
"""
from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
import time
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ / "backend"))
RESULTS = RAIZ / "eval" / "results"
SEED = 42
NOTE_SIM = "Simulación con tok/s medidos en perfiles-modelos.json y recarga/prefill estimados: NO es una medición del relevo."
NOTE_REAL = "Medición real: vale solo para estos modelos, este Ollama y este equipo; la calidad es un proxy (operaciones exactas)."

TASKS = [
    {"id": "ops-1", "ops": [(17, 23, 5), (48, 12, 9), (31, 7, 100), (64, 3, 11), (25, 25, 0), (19, 41, 3)]},
    {"id": "ops-2", "ops": [(13, 14, 15), (72, 8, 1), (90, 11, 7), (36, 36, 36), (5, 99, 2), (44, 6, 13)]},
    {"id": "ops-3", "ops": [(21, 22, 23), (8, 125, 4), (67, 9, 33), (15, 15, 15), (101, 7, 6), (12, 34, 56)]},
]


def expected(op: tuple[int, int, int]) -> int:
    a, b, c = op
    return a * b + c


def _plan_prompt(task: dict) -> str:
    lista = "; ".join(f"op{i + 1}: {a}×{b}+{c}" for i, (a, b, c) in enumerate(task["ops"]))
    return ("Vas a resolver una lista de operaciones paso a paso. Primero escribe un plan breve numerado (un paso por operación, "
            f"sin resolverlas todavía). Operaciones: {lista}")


def _step_prompt(i: int, op: tuple[int, int, int]) -> str:
    a, b, c = op
    return f"Paso {i + 1} del plan: calcula {a}×{b}+{c}. Responde SOLO con el número, sin texto."


def _number(text: str) -> int | None:
    m = re.findall(r"-?\d[\d.,]*", (text or "").replace(" ", ""))
    if not m:
        return None
    try:
        return int(m[-1].replace(".", "").replace(",", ""))
    except ValueError:
        return None


ARMS = ("solo_capaz", "solo_eficiente", "capaz→eficiente", "eficiente→capaz")


def roles(arm: str, capaz: str, eficiente: str) -> tuple[str, str]:
    return {"solo_capaz": (capaz, capaz), "solo_eficiente": (eficiente, eficiente),
            "capaz→eficiente": (capaz, eficiente), "eficiente→capaz": (eficiente, capaz)}[arm]


# ── simulación ────────────────────────────────────────────────────────────────
def simulate(capaz: str, eficiente: str, *, plan_tokens: int = 250, step_tokens: int = 350, ctx_tokens: int = 3000,
             profiles: dict | None = None) -> dict:
    """Tiempo por brazo con las cifras que usa el propio controlador (app.agent.model_handoff). Sin red."""
    from app.agent import model_handoff as mh
    profiles = mh.load_profiles() if profiles is None else profiles
    tps = {m: mh.gen_tps(profiles, m)[0] for m in (capaz, eficiente)}
    load = {m: mh.load_seconds(profiles, m)[0] for m in (capaz, eficiente)}
    ptps = {m: mh.prompt_tps(profiles, m)[0] for m in (capaz, eficiente)}
    if None in tps.values() or None in load.values() or None in ptps.values():
        return {"source": "simulated", "note": NOTE_SIM, "error": "faltan tok/s o tamaño de algún modelo en perfiles-modelos.json",
                "capaz": capaz, "eficiente": eficiente}
    arms = {}
    for arm in ARMS:
        planner, executor = roles(arm, capaz, eficiente)
        total = 0.0
        for t in TASKS:
            s = load[planner] + plan_tokens / tps[planner]
            if executor != planner:
                s += load[executor] + ctx_tokens / ptps[executor]
            s += len(t["ops"]) * step_tokens / tps[executor]
            total += s
        arms[arm] = {"planificador": planner, "ejecutor": executor, "segundos_estimados": round(total, 1)}
    ctl = {}
    for fmt in ("native", "structured"):                 # la calidad exigida depende del formato de herramientas de la tarea
        est = mh.estimate(capaz=capaz, eficiente=eficiente, remaining_rounds=12, pending_steps=6, tokens_per_round=step_tokens,
                          context_tokens=ctx_tokens, tool_mode=fmt, profiles=profiles)
        ctl[fmt] = {k: est[k] for k in ("compensa", "motivo", "ahorro_s", "coste_s", "fuentes")}
    return {"source": "simulated", "note": NOTE_SIM, "date": time.strftime("%Y-%m-%d %H:%M"), "capaz": capaz, "eficiente": eficiente,
            "supuestos": {"plan_tokens": plan_tokens, "step_tokens": step_tokens, "ctx_tokens": ctx_tokens, "tareas": len(TASKS)},
            "arms": arms, "controlador": ctl,
            "calidad": "no medida en simulación (usa --capaz/--eficiente en el equipo real)"}


# ── real ──────────────────────────────────────────────────────────────────────
def _unload_all(base: str) -> list[str]:
    import httpx

    from app.inference.single_model import is_embedding
    out = []
    try:
        for m in httpx.get(f"{base}/api/ps", timeout=10).json().get("models", []):
            name = m.get("name") or m.get("model")
            if name and not is_embedding(name):
                httpx.post(f"{base}/api/generate", json={"model": name, "keep_alive": 0}, timeout=30)
                out.append(name)
    except Exception:                                   # noqa: BLE001 — sin /api/ps se sigue
        pass
    return out


def _chat(base: str, model: str, messages: list[dict], num_ctx: int) -> dict:
    import httpx
    t0 = time.perf_counter()
    r = httpx.post(f"{base}/api/chat", json={"model": model, "messages": messages, "stream": False, "keep_alive": "5m",
                                             "options": {"temperature": 0, "seed": SEED, "num_ctx": num_ctx, "num_predict": 400}},
                   timeout=900)
    r.raise_for_status()
    d = r.json()
    ns = lambda k: (d.get(k) or 0) / 1e9   # noqa: E731
    return {"text": ((d.get("message") or {}).get("content") or ""), "wall_s": round(time.perf_counter() - t0, 3),
            "load_s": round(ns("load_duration"), 3), "prefill_s": round(ns("prompt_eval_duration"), 3),
            "prompt_tokens": d.get("prompt_eval_count"), "eval_tokens": d.get("eval_count"),
            "tok_s": round(d["eval_count"] / ns("eval_duration"), 2) if d.get("eval_count") and d.get("eval_duration") else None}


def run_arm(base: str, arm: str, capaz: str, eficiente: str, num_ctx: int = 8192, chat=_chat, unload=_unload_all) -> dict:
    planner, executor = roles(arm, capaz, eficiente)
    unload(base)                                           # frío en todos los brazos
    t_arm, ok, total, handoff = time.perf_counter(), 0, 0, []
    for t in TASKS:
        msgs = [{"role": "user", "content": _plan_prompt(t)}]
        r = chat(base, planner, msgs, num_ctx)
        msgs.append({"role": "assistant", "content": r["text"]})
        if executor != planner:
            unload(base)                                   # Lite: secuencial, nunca dos LLM cargados
        for i, op in enumerate(t["ops"]):
            msgs.append({"role": "user", "content": _step_prompt(i, op)})
            r2 = chat(base, executor, msgs, num_ctx)
            if i == 0 and executor != planner:
                handoff.append({"tarea": t["id"], "load_s": r2["load_s"], "prefill_s": r2["prefill_s"], "prompt_tokens": r2["prompt_tokens"]})
            msgs.append({"role": "assistant", "content": r2["text"]})
            total += 1
            ok += int(_number(r2["text"]) == expected(op))
        if executor != planner:
            unload(base)                                   # la siguiente tarea vuelve a planificar con el planificador
    return {"planificador": planner, "ejecutor": executor, "segundos": round(time.perf_counter() - t_arm, 2),
            "calidad_exactas": round(ok / total, 3) if total else None, "pasos": total, "handoff": handoff}


def run_live(base: str, capaz: str, eficiente: str, num_ctx: int = 8192, chat=_chat, unload=_unload_all) -> dict:
    from app.agent import model_handoff as mh
    if mh.is_cloud(capaz) or mh.is_cloud(eficiente):
        raise SystemExit("solo modelos locales: el relevo no envía datos a la nube")
    from eval.inference_bench import hardware
    arms = {a: run_arm(base, a, capaz, eficiente, num_ctx, chat, unload) for a in ARMS}
    base_t = arms["solo_capaz"]["segundos"] or None
    for a in arms.values():
        a["vs_solo_capaz"] = round(a["segundos"] / base_t, 3) if base_t else None
    hs = [h["load_s"] + h["prefill_s"] for h in arms["capaz→eficiente"]["handoff"]]
    return {"source": "real", "note": NOTE_REAL, "date": time.strftime("%Y-%m-%d %H:%M"), "hardware": hardware(),
            "capaz": capaz, "eficiente": eficiente, "num_ctx": num_ctx, "seed": SEED, "arms": arms,
            "coste_relevo_mediana_s": round(statistics.median(hs), 2) if hs else None}


def save(rep: dict, outdir: Path = RESULTS) -> Path:
    if rep.get("source") not in ("simulated", "real"):
        raise ValueError("source debe ser simulated o real")
    outdir.mkdir(parents=True, exist_ok=True)
    slug = lambda s: re.sub(r"[^A-Za-z0-9.-]", "_", s)   # noqa: E731
    stamp = time.strftime("%Y%m%d-%H%M%S")
    name = (f"handoff-sim-{stamp}.json" if rep["source"] == "simulated"
            else f"handoff-live-{slug(rep['capaz'])}-{slug(rep['eficiente'])}-{stamp}.json")
    p = outdir / name
    p.write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    return p


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--capaz")
    ap.add_argument("--eficiente")
    ap.add_argument("--simulado", action="store_true", help="sin Ollama: tiempos estimados con perfiles-modelos.json")
    ap.add_argument("--ollama", default="http://127.0.0.1:11434")
    ap.add_argument("--num-ctx", type=int, default=8192)
    ap.add_argument("--out", default=str(RESULTS))
    a = ap.parse_args(argv)
    if a.simulado or not (a.capaz and a.eficiente):
        rep = simulate(a.capaz or "gemma3:27b", a.eficiente or "lfm2.5:24b")
    else:
        rep = run_live(a.ollama.rstrip("/"), a.capaz, a.eficiente, a.num_ctx)
    p = save(rep, Path(a.out))
    print(p)
    print(json.dumps({k: rep.get(k) for k in ("source", "arms", "controlador", "coste_relevo_mediana_s", "error") if k in rep},
                     ensure_ascii=False, indent=1))
    return 0 if "error" not in rep else 1


if __name__ == "__main__":
    raise SystemExit(main())
