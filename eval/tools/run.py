"""Evaluación de herramientas y flujos (§4.18-6, F58).

    python eval/tools/run.py --mode sim                    # plomería: un «agente perfecto» guionizado (CI)
    python eval/tools/run.py --mode ollama --model qwen3:8b [--val-only] [--tag nombre]   # modelo REAL (en local)

IMPORTANTE (honestidad): en modo `sim` NO se mide ningún modelo; se comprueba que las herramientas, los permisos, la coerción
y los verificadores funcionan y que cada verificador falla sin hacer nada. La calidad de un modelo sólo la mide `--mode ollama`
(necesita Ollama y el modelo), con métricas: acierto, llamadas, tokens, errores de herramienta, segundos. Resultados en
eval/results/ (no versionado). Leer las transcripciones de los fallos para mejorar descripciones y mensajes de error; el
subconjunto `val` NO se usa para afinar.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, os.environ.get("ANDROMEDA_EVAL_BACKEND") or str(ROOT / "backend"))
sys.path.insert(0, str(Path(__file__).parent))

from app.agent.loop import AgentLoop, ModelReply  # noqa: E402
from app.agent.permissions import PermissionEngine  # noqa: E402
from app.agent.registry import build_registry  # noqa: E402
from app.agent.tools import ToolContext  # noqa: E402
from app.core.workspace import Workspace  # noqa: E402
from tasks import TASKS, Task  # noqa: E402


def prepare(task: Task, base: Path) -> tuple[Path, Workspace]:
    root = base / task.id / "ws"
    root.mkdir(parents=True)
    for rel, txt in task.files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(txt, encoding="utf-8")
    return root, Workspace(root=root)


def scripted_chat(task: Task):
    it = iter(task.script)
    done = {"n": 0}

    async def chat(messages, opts):
        try:
            name, args = next(it)
        except StopIteration:
            return ModelReply("hecho")
        done["n"] += 1
        return ModelReply("", [{"name": name, "arguments": args}])
    return chat


async def always_allow(_req):
    return True


async def run_task(task: Task, base: Path, chat_factory) -> dict:
    root, ws = prepare(task, base)
    reg = build_registry(memory=False)
    engine = PermissionEngine(reg, ws, mode="accept_edits")
    from app.agent.plan import PlanStore
    ctx = ToolContext(ws, extra={"conv_id": task.id, "plan_store": PlanStore(None)})
    loop = AgentLoop(reg, chat_factory(task), ctx, engine=engine, approver=always_allow, max_rounds=12, max_seconds=300,
                     conv_id=task.id, plan_store=ctx.extra["plan_store"])
    t0 = time.monotonic()
    res = await loop.run([{"role": "user", "content": task.prompt}])
    tools = [e for e in res.events if e["type"] == "tool"]
    usage = [e for e in res.events if e["type"] == "usage"]
    return {"id": task.id, "ok": bool(task.verify(root)), "calls": len(tools), "tool_errors": sum(1 for e in tools if not e["ok"]),
            "coerced": sum(1 for e in res.events if e["type"] == "coerced"), "rounds": res.rounds, "stop": res.stop_reason,
            "tokens": sum(u.get("prompt_eval_count", 0) + u.get("eval_count", 0) for u in usage),
            "seconds": round(time.monotonic() - t0, 2), "val": task.val, "tags": task.tags}


def untouched_passes(task: Task, base: Path) -> bool:
    root, _ = prepare(task, base / "vacio")
    return bool(task.verify(root))


def summarize(rows: list[dict]) -> dict:
    n = len(rows) or 1
    return {"tareas": len(rows), "acierto": round(sum(r["ok"] for r in rows) / n, 3),
            "acierto_val": round(sum(r["ok"] for r in rows if r["val"]) / (sum(1 for r in rows if r["val"]) or 1), 3),
            "llamadas_media": round(sum(r["calls"] for r in rows) / n, 2), "errores_herramienta": sum(r["tool_errors"] for r in rows),
            "tokens_total": sum(r["tokens"] for r in rows), "segundos_total": round(sum(r["seconds"] for r in rows), 1)}


async def main_async(args) -> dict:
    tasks = [t for t in TASKS if t.val or not args.val_only]
    with tempfile.TemporaryDirectory() as td:
        base = Path(td)
        if args.mode == "sim":
            factory = scripted_chat
        else:
            from app.agent.ollama_chat import make_chat
            url = os.environ.get("OLLAMA_URL", "http://localhost:11434")
            factory = lambda t: make_chat(url, args.model, options={"num_ctx": args.num_ctx, "temperature": 0})   # noqa: E731
        rows = [await run_task(t, base, factory) for t in tasks]
    out = {"mode": args.mode, "model": args.model if args.mode == "ollama" else None, "summary": summarize(rows), "rows": rows}
    d = ROOT / "eval" / "results"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"tools-{args.tag or args.mode}.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["sim", "ollama"], default="sim")
    ap.add_argument("--model", default="qwen3:8b")
    ap.add_argument("--num-ctx", type=int, default=8192)
    ap.add_argument("--val-only", action="store_true")
    ap.add_argument("--tag", default="")
    out = asyncio.run(main_async(ap.parse_args()))
    print(json.dumps(out["summary"], ensure_ascii=False, indent=1))
    for r in out["rows"]:
        if not r["ok"]:
            print("FALLA", r["id"], r["stop"] or "", f"({r['tool_errors']} errores de herramienta)")


if __name__ == "__main__":
    main()
