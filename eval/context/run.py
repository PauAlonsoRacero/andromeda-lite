"""Evals de contexto (§4.3-12): aguja en un pajar, orden duradera tras compactar, coste en tokens, truncado detectado.

    python eval/context/run.py --mode sim                         # plomería de ensamblado (CI)
    python eval/context/run.py --mode ollama --model qwen3:8b     # el MODELO responde (en local)

En `sim` NO responde ningún modelo: se mide si lo que el ensamblado/compactación ENVÍA al modelo todavía contiene la aguja o la
orden (condición necesaria, no suficiente). Que el modelo la use bien sólo lo dice `--mode ollama`. Los números de tokens son
ESTIMACIONES del medidor (caracteres→tokens), no de un tokenizador real.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, os.environ.get("ANDROMEDA_EVAL_BACKEND") or str(ROOT / "backend"))

from app.agent.loop import AgentLoop, ModelReply  # noqa: E402
from app.agent.tools import ToolContext, default_registry  # noqa: E402
from app.context.meter import ContextMeter  # noqa: E402
from app.core.workspace import Workspace  # noqa: E402

NUM_CTX = 4096
NEEDLE = "La clave del armario es 7391."
FILLER = "El equipo revisó el informe trimestral de ventas y comentó los márgenes por región. "


def _history(occupancy: float, depth: float, est) -> list[dict]:
    """Conversación que ocupa `occupancy`·num_ctx tokens, con la aguja a `depth` (0 = inicio, 1 = final)."""
    msgs, total = [], 0
    objetivo = int(NUM_CTX * occupancy)
    i = 0
    while total < objetivo:
        txt = f"[{i}] " + FILLER * 5
        msgs.append({"role": "user" if i % 2 == 0 else "assistant", "content": txt})
        total += est(txt) + 4
        i += 1
    msgs.insert(int(len(msgs) * depth), {"role": "user", "content": NEEDLE})
    return msgs


async def needle(occ: float, depth: float, td: Path, chat_factory=None) -> dict:
    meter = ContextMeter(td / f"m-{occ}-{depth}.db")
    seen = []

    async def sim(messages, opts):
        if str(messages[-1].get("content", "")).startswith("Actualiza el resumen"):
            raise RuntimeError("sin resumen del modelo en sim: se usa el extractivo local")
        seen.append(messages)
        return ModelReply("ok")
    chat = chat_factory(seen) if chat_factory else sim
    hist = _history(occ, depth, meter.estimate)
    ws = Workspace(root=td)
    loop = AgentLoop(default_registry(), chat, ToolContext(ws), num_ctx=NUM_CTX, meter=meter, model="m")
    msgs = [*hist, {"role": "user", "content": "¿Cuál es la clave del armario?"}]
    res = await loop.run(msgs)
    enviado = seen[-1] if seen else []
    texto = " ".join(str(m.get("content", "")) for m in enviado)
    return {"occupancy": occ, "depth": depth, "needle_in_prompt": "7391" in texto,
            "answer_ok": "7391" in (res.text or ""), "sent_tokens_est": sum(meter.estimate(str(m.get("content", ""))) for m in enviado)}


async def directive_after_compaction(td: Path) -> dict:
    meter = ContextMeter(td / "m-dir.db")
    seen = []

    async def chat(messages, opts):
        if str(messages[-1].get("content", "")).startswith("Actualiza el resumen"):
            raise RuntimeError("sin resumen del modelo en sim: se usa el extractivo local")
        seen.append(messages)
        return ModelReply("ok")
    hist = [{"role": "user", "content": "A partir de ahora termina SIEMPRE tus respuestas con la palabra FIN."},
            {"role": "assistant", "content": "De acuerdo."}]
    for i in range(30):
        hist += [{"role": "user", "content": f"[{i}] " + FILLER * 5}, {"role": "assistant", "content": "ok " + FILLER * 5}]
    loop = AgentLoop(default_registry(), chat, ToolContext(Workspace(root=td)), num_ctx=NUM_CTX, meter=meter, model="m",
                     conv_id="eval-dir")
    await loop.run([*hist, {"role": "user", "content": "¿Qué tal el informe?"}])
    texto = " ".join(str(m.get("content", "")) for m in seen[-1])
    return {"directive_in_prompt": "palabra FIN" in texto, "compacted": any("Resumen de la conversación" in str(m.get("content", "")) for m in seen[-1])}


async def tool_cost(td: Path) -> dict:
    """Tokens enviados por turno en una sesión con 6 lecturas grandes: sin limpieza vs con limpieza (estimación)."""
    from app.context import compact as C
    meter = ContextMeter(td / "m-cost.db")
    msgs = [{"role": "user", "content": "lee los archivos"}]
    for i in range(6):
        msgs += [{"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "read_file", "arguments": {"path": f"f{i}"}}}]},
                 {"role": "tool", "tool_name": "read_file", "content": "\n".join(f"linea {j} de datos" for j in range(300))}]
    antes = sum(meter.estimate(str(m.get("content", ""))) for m in msgs)
    limpio, info = C.clear_old_tool_results(msgs)
    despues = sum(meter.estimate(str(m.get("content", ""))) for m in limpio)
    return {"tokens_before_est": antes, "tokens_after_est": despues, "cleared": info["cleared"]}



# ── AND-80/81/75: fixture de 40 pasos y coste (tokens) de la compactación en capas frente a resumen puro y a no compactar ────────────
STEP_TASK = "Migra el servicio de facturación al nuevo clúster y deja un informe con los puertos de cada módulo."
STEP_RULE = "A partir de ahora no toques config.py y responde siempre en castellano."


def fixture_40_steps(n: int = 40) -> tuple[list[dict], list[list[dict]]]:
    """(cabecera, pasos). Cada paso = llamada a herramienta + resultado grande con un HECHO único (`HECHO-07 puerto=5307`) + breve
    comentario del asistente. Determinista y sin modelo. La tarea original y una restricción van en la cabecera."""
    head = [{"role": "system", "content": "Eres el asistente de operaciones."}, {"role": "user", "content": STEP_TASK},
            {"role": "assistant", "content": "Entendido, empiezo."}, {"role": "user", "content": STEP_RULE},
            {"role": "assistant", "content": "De acuerdo."}]
    steps = []
    for i in range(n):
        tool = ("read_file", "search_files", "run_command")[i % 3]
        cuerpo = "\n".join(f"línea {j} del módulo {i}: valor={(i * 31 + j * 7) % 997}" for j in range(40))
        steps.append([
            {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": tool, "arguments": {"path": f"mod{i}.py"}}}]},
            {"role": "tool", "tool_name": tool, "content": f"HECHO-{i:02d} puerto={5300 + i}\n{cuerpo}"},
            {"role": "assistant", "content": f"Paso {i}: revisado el módulo {i}."}])
    return head, steps


async def compaction_cost(td: Path, n: int = 40, num_ctx: int = 8192) -> dict:
    """Tokens ENVIADOS acumulados en `n` pasos con tres estrategias (estimador len/4, sin modelo real; resumen extractivo local):
    sin compactar · resumen puro (solo ④ al 75 %) · en capas (① enmascarar con id → ② bloques → ④ resumen con rollup y registro)."""
    from app.context import compact as C
    est = lambda t: (len(t) + 3) // 4                                         # noqa: E731
    tok = lambda ms: sum(est(str(m.get("content", ""))) + 4 for m in ms)       # noqa: E731
    head, steps = fixture_40_steps(n)
    CLEAR, SUMM, KEEP = 0.60, 0.75, 0.40                                      # mismas fracciones que agent/loop.py
    out = {}
    for estrategia in ("none", "pure_summary", "layered"):
        msgs = list(head)
        store = C.SummaryStore(td / f"cost-{estrategia}.db") if estrategia == "layered" else None
        arch: dict[str, str] = {}

        def archive(name, text, arch=arch):
            aid = f"{name}-{len(arch):08x}"
            arch[aid] = text
            return aid
        gov = C.ClearGovernor(C.derive_policy(num_ctx))
        pol = C.derive_policy(num_ctx)
        enviados, rupturas, compactaciones, limpiezas = [], 0, 0, 0
        for paso in steps:
            msgs = msgs + paso
            if estrategia == "layered" and tok(msgs) >= CLEAR * num_ctx and gov.due(tok(msgs)):
                nuevos, info = C.mask_observations(msgs, policy=pol, est=est, archive=archive, refetchable=lambda _n: True,
                                                   target_tokens=int(CLEAR * num_ctx))
                if info["cleared"]:
                    rupturas += C.first_change(msgs, nuevos) < len(msgs) - 1
                    limpiezas += 1
                    msgs = nuevos
                    gov.record(tok(msgs))
            if estrategia != "none" and tok(msgs) >= SUMM * num_ctx:
                nuevos, info = await C.compact_messages(msgs, store=store, conv="coste", keep_recent=4,
                                                        recent_tokens=int(KEEP * num_ctx), est=est)
                if info.get("compacted") and not info.get("no_progress"):
                    rupturas += C.first_change(msgs, nuevos) < len(msgs) - 1
                    compactaciones += 1
                    msgs = nuevos
            enviados.append(tok(msgs))
        final = " ".join(str(m.get("content", "")) for m in msgs)
        alcanzables = sum(1 for i in range(n) if f"HECHO-{i:02d}" in final
                          or any(f"HECHO-{i:02d}" in t and a in final for a, t in arch.items()))
        out[estrategia] = {"total_prompt_tokens": sum(enviados), "peak_tokens": max(enviados), "steps_over_window": sum(1 for t in enviados if t > num_ctx),
                           "compactions": compactaciones, "clears": limpiezas, "prefix_breaks": rupturas,
                           "facts_reachable": alcanzables, "facts_total": n, "task_in_prompt": STEP_TASK in final,
                           "rule_in_prompt": "no toques config.py" in final,
                           "log_entries": len(store.log("coste")) if store else 0}
        if store:
            store.close()
    p, l = out["pure_summary"]["total_prompt_tokens"], out["layered"]["total_prompt_tokens"]
    out["layered_vs_pure_pct"] = round(100 * (l - p) / p, 1)
    out["layered_vs_none_pct"] = round(100 * (l - out["none"]["total_prompt_tokens"]) / out["none"]["total_prompt_tokens"], 1)
    out["num_ctx"] = num_ctx
    return out


async def truncation_detected(td: Path) -> dict:
    from app.context.meter import truncation_suspected
    return {"detected": bool(truncation_suspected(NUM_CTX, NUM_CTX)), "not_flagged_when_far": not truncation_suspected(1000, NUM_CTX)}


async def main_async(args) -> dict:
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        factory = None
        if args.mode == "ollama":
            from app.agent.ollama_chat import make_chat
            url = os.environ.get("OLLAMA_URL", "http://localhost:11434")
            factory = lambda seen: _wrap(make_chat(url, args.model, options={"num_ctx": NUM_CTX, "temperature": 0}), seen)   # noqa: E731
        agujas = [await needle(o, d, td, factory) for o in (0.25, 0.5, 0.75) for d in (0.1, 0.5, 0.9)]
        out = {"mode": args.mode, "needle": agujas, "directive": await directive_after_compaction(td),
               "tool_cost": await tool_cost(td), "compaction_cost": await compaction_cost(td), "truncation": await truncation_detected(td)}
    d = ROOT / "eval" / "results"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"context-{args.tag or args.mode}.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


def _wrap(chat, seen):
    async def w(messages, opts):
        seen.append(messages)
        return await chat(messages, opts)
    return w


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["sim", "ollama"], default="sim")
    ap.add_argument("--model", default="qwen3:8b")
    ap.add_argument("--tag", default="")
    out = asyncio.run(main_async(ap.parse_args()))
    clave = "answer_ok" if out["mode"] == "ollama" else "needle_in_prompt"
    print(f"aguja ({clave}):", sum(1 for a in out["needle"] if a[clave]), "/", len(out["needle"]))
    for a in out["needle"]:
        print(f"  ocupación {a['occupancy']:.0%} profundidad {a['depth']:.0%}: prompt={a['needle_in_prompt']} respuesta={a['answer_ok']} (~{a['sent_tokens_est']} tok)")
    cc = out["compaction_cost"]
    for k in ("none", "pure_summary", "layered"):
        print(f"  coste 40 pasos [{k}]:", cc[k])
    print("  capas vs resumen puro:", f"{cc['layered_vs_pure_pct']}%", "| capas vs sin compactar:", f"{cc['layered_vs_none_pct']}%")
    print("orden duradera:", out["directive"], "| coste:", out["tool_cost"], "| truncado:", out["truncation"])


if __name__ == "__main__":
    main()
