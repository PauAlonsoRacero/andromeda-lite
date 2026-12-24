"""Prueba de integración de perfiles integrados de lectura con Ollama local."""

import asyncio
import json
import os
from pathlib import Path
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))


async def run(root):
    from app.agent.loop import AgentLoop
    from app.agent.registry import build_registry
    from app.agent.subagents import load
    from app.agent.tools import ToolContext
    from app.core.workspace import Workspace
    from app.inference.backend import OllamaBackend

    profiles = {n: p for n, p in load().items() if n in {"explorador", "verificador"}}
    reg = build_registry(subagents=profiles)
    backend = OllamaBackend(
        "http://127.0.0.1:11434",
        "gemma4:12b",
        options=dict(num_ctx=16384, num_predict=256, temperature=0, seed=19),
        think_level="low",
    )
    passed = 0
    for name in ["explorador", "verificador"] * 2:
        for ticket in ("74391", "16280"):
            (root / "nota.txt").write_text("Referencia del informe: " + ticket, encoding="utf-8")
            stats = []

            async def chat(messages, opts):
                r = await backend.chat(messages, opts)
                stats.append(
                    dict(
                        input=r.usage.get("prompt_eval_count"),
                        output=r.usage.get("eval_count"),
                        tools=[c["name"] for c in r.tool_calls],
                    )
                )
                return r

            ctx = ToolContext(Workspace(root), extra={"subagent_profiles": profiles})
            loop = AgentLoop(reg, chat, ctx, only_tools={"read_file", "subagent_run"}, max_seconds=60)
            start = time.monotonic()
            try:
                out = await loop._subagent_tool(
                    dict(
                        name=name,
                        task="Lee nota.txt con read_file y devuelve el número de referencia exacto en summary y la ruta en citations.",
                    )
                )
            except Exception as exc:
                print(
                    json.dumps(
                        dict(
                            profile=name,
                            ok=False,
                            error=type(exc).__name__,
                            seconds=round(time.monotonic() - start, 3),
                            calls=stats,
                        )
                    ),
                    flush=True,
                )
                continue
            ok = ticket in out and "nota.txt" in out and any("read_file" in r["tools"] for r in stats)
            passed += int(ok)
            print(
                json.dumps(
                    dict(
                        profile=name,
                        ok=ok,
                        seconds=round(time.monotonic() - start, 3),
                        calls=stats,
                        stop=next((e.get("stop") for e in loop.events if e["type"] == "subagent_done"), None),
                    )
                ),
                flush=True,
            )
    return int(passed != 8)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        os.environ.update(
            HOME=tmp, ANDROMEDA_ENVIRONMENT="test", ANDROMEDA_DATA_DIR=tmp + "/data", ANDROMEDA_SECRETS_BACKEND="file"
        )
        root = Path(tmp).resolve() / "ws"
        root.mkdir()
        raise SystemExit(asyncio.run(run(root)))
