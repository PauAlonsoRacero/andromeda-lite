"""Prueba de edición en copias con Ollama local. Nunca ejecuta el código generado."""

import argparse
import asyncio
import json
import os
from pathlib import Path
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
FILES = {
    "prices.py": "def total(net, tax):\n    return net - tax\n",
    "stock.py": "def available(stock, reserved):\n    return stock + reserved\n",
    "test_prices.py": "from prices import total\n\ndef test_total():\n    assert total(10, 2) == 8\n",
    "test_stock.py": "from stock import available\n\ndef test_available():\n    assert available(10, 2) == 12\n",
}
TASKS = [
    "Lee prices.py y test_prices.py con read_file. Usa edit_file para que total sume el impuesto al neto y corrige el resultado esperado del test. Conserva los nombres. No ejecutes comandos.",
    "Lee stock.py y test_stock.py con read_file. Usa edit_file para que available reste las reservas al stock y corrige el resultado esperado del test. Conserva los nombres. No ejecutes comandos.",
]
EXPECTED = ["return net + tax", "assert total(10, 2) == 12", "return stock - reserved", "assert available(10, 2) == 8"]


async def bench(root, args):
    from app.agent.loop import AgentLoop
    from app.agent.registry import build_registry
    from app.agent.subagents import load
    from app.agent.tools import ToolContext
    from app.core.workspace import Workspace
    from app.inference.backend import OllamaBackend
    from app.agent.permissions import PermissionEngine

    profiles = {"editor": load()["editor"]}
    reg = build_registry(subagents=profiles, patch=True, web=False, cli=False, memory=False)
    backend = OllamaBackend(
        "http://127.0.0.1:11434",
        "gemma4:12b",
        options=dict(num_ctx=16384, num_predict=384, temperature=0, seed=19),
        think_level="low",
    )
    for path, text in FILES.items():
        (root / path).write_text(text, encoding="utf-8")
    for i in range(args.files):
        (root / f"fixture{i}.txt").write_text("ejemplo de inventario\n" * 80, encoding="utf-8")
    failures = 0
    for mode in args.modes:
        ctx = ToolContext(Workspace(root), extra={"subagent_profiles": profiles})
        calls = []
        approvals = []

        async def chat(messages, opts):
            r = await backend.chat(messages, opts)
            calls.append(
                dict(
                    input=r.usage.get("prompt_eval_count"),
                    output=r.usage.get("eval_count"),
                    tools=[c["name"] for c in r.tool_calls],
                )
            )
            return r

        jobs = (
            [dict(name="editor", task=t) for t in TASKS]
            if mode == "serial"
            else [dict(name="editor", task=TASKS[0], parallel_task=TASKS[1])]
        )

        async def approve(req):
            approvals.append(req.tool)
            return req.tool == "subagent_run" and req.args in jobs

        agent = AgentLoop(
            reg,
            chat,
            ctx,
            only_tools={"read_file", "edit_file", "apply_patch", "subagent_run"},
            engine=PermissionEngine(reg, ctx.workspace, mode="ask"),
            approver=approve,
            max_seconds=100,
        )
        t = time.monotonic()
        agent._t0 = t
        results = []
        for job in jobs:
            results.append(await agent._run_call(dict(name="subagent_run", arguments=dict(job))))
        diff = "\n".join(results)
        added = [line[1:].strip() for line in diff.splitlines() if line.startswith("+") and not line.startswith("+++")]
        checks = [line in added for line in EXPECTED]
        intact = (
            all((root / path).read_text(encoding="utf-8") == text for path, text in FILES.items())
            and len(list(root.iterdir())) == args.files + 4
        )
        events = [e for e in agent.events if e["type"] in ("subagent_start", "subagent_done")]
        done = [e for e in events if e["type"] == "subagent_done"]
        passed = (
            all(checks)
            and intact
            and len(done) == 2
            and all(e["ok"] for e in done)
            and approvals == ["subagent_run"] * len(jobs)
        )
        failures += int(not passed)
        print(
            json.dumps(
                dict(
                    mode=mode,
                    ok=passed,
                    seconds=round(time.monotonic() - t, 3),
                    files=args.files + 4,
                    checks=checks,
                    intact=intact,
                    approvals=approvals,
                    events=[e["type"] for e in events],
                    stops=[e.get("stop") for e in done],
                    changes=[e.get("changes") for e in done],
                    calls=calls,
                    errors=[r[:150] for r in results if r.startswith("Error")],
                )
            ),
            flush=True,
        )
    return int(bool(failures))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--modes", nargs="+", choices=["serial", "parallel"], default=["serial", "parallel"])
    parser.add_argument("--files", type=int, choices=range(0, 4997), metavar="0..4996", default=250)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        os.environ.update(
            HOME=tmp, ANDROMEDA_ENVIRONMENT="test", ANDROMEDA_DATA_DIR=tmp + "/data", ANDROMEDA_SECRETS_BACKEND="file"
        )
        root = Path(tmp).resolve() / "ws"
        root.mkdir()
        raise SystemExit(asyncio.run(bench(root, args)))
