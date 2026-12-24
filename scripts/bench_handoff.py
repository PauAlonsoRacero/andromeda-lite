"""Verifica lecturas reales de propuestas de la etapa anterior en un árbol sintético grande."""
import asyncio
import json
import os
from pathlib import Path
import sys
import tempfile
import time

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"backend"))


async def run(root):
    from app.agent.loop import AgentLoop
    from app.agent.registry import build_registry
    from app.agent.subagents import load
    from app.agent.tools import ToolContext
    from app.core.workspace import Workspace
    from app.inference.backend import OllamaBackend
    from app.agent.permissions import PermissionEngine
    from bench_large import snapshot
    for i in range(4796):
        path=root/"lib"/str(i//100)/f"item{i}.py"
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_text(f"def item{i}():\n    return {i}\n")
    for path,line in {"base.py":"BASE = 12","extra.py":"EXTRA = 3","total.py":"TOTAL = 0","doble.py":"DOBLE = 0"}.items():
        (root/path).write_text(line+"\n")
    initial=snapshot(root)
    profiles={"editor":load()["editor"]}
    reg=build_registry(subagents=profiles,patch=True,web=False,cli=False,memory=False)
    ctx=ToolContext(Workspace(root),extra={"subagent_profiles":profiles})
    backend=OllamaBackend("http://127.0.0.1:11434","gemma4:12b",options=dict(num_ctx=16384,num_predict=384,temperature=0,seed=19),think_level="low")
    tasks=dict(name="editor",task="Lee base.py y cambia BASE a 37 con edit_file.",
               parallel_task="Lee extra.py y cambia EXTRA a 8 con edit_file.",
               third_task="Lee base.py, extra.py y total.py con read_file. Cambia solo total.py con edit_file. Usa TOTAL = seguido del número entero calculado sumando BASE y EXTRA.",
               fourth_task="Lee base.py y doble.py con read_file. Cambia solo doble.py con edit_file. Usa DOBLE = seguido del número entero calculado multiplicando BASE por dos.")
    seen=set()
    metrics=dict(calls=0,input=0,output=0)
    async def chat(messages,opts):
        task=messages[1]["content"].split("\n")[0]
        for msg in messages:
            if msg["role"]=="tool":
                if "total.py" in task and "BASE = 37" in msg["content"]:
                    seen.add("total/base")
                if "total.py" in task and "EXTRA = 8" in msg["content"]:
                    seen.add("total/extra")
                if "doble.py" in task and "BASE = 37" in msg["content"]:
                    seen.add("doble/base")
        r=await backend.chat(messages,opts)
        metrics["calls"]+=1
        metrics["input"]+=r.usage.get("prompt_eval_count",0)
        metrics["output"]+=r.usage.get("eval_count",0)
        return r
    async def approve(req):
        return req.tool=="subagent_run" and req.args==tasks
    agent=AgentLoop(reg,chat,ctx,only_tools={"read_file","edit_file","apply_patch","subagent_run"},
                    engine=PermissionEngine(reg,ctx.workspace,mode="ask"),approver=approve,max_seconds=180)
    agent._t0=start=time.monotonic()
    text=await agent._run_call(dict(name="subagent_run",arguments=dict(tasks)))
    done=[e for e in agent.events if e["type"]=="subagent_done"]
    lines=[line[1:].strip() for line in text.splitlines() if line.startswith("+") and not line.startswith("+++")]
    intact=snapshot(root)==initial
    ok=(len(seen)==3 and len(done)==4 and intact and all(e["ok"] and e["changes"]==1 for e in done)
        and sorted(lines)==sorted(["BASE = 37","EXTRA = 8","TOTAL = 45","DOBLE = 74"]))
    print(json.dumps(dict(ok=ok,files=len(initial),reads=sorted(seen),lines=lines,editors=len(done),intact=intact,
                          seconds=round(time.monotonic()-start,3),error=text[:150] if text.startswith("Error") else "",**metrics)))
    return int(not ok)


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as tmp:
        os.environ.update(HOME=tmp,ANDROMEDA_ENVIRONMENT="test",ANDROMEDA_DATA_DIR=tmp+"/data",ANDROMEDA_SECRETS_BACKEND="file")
        root=Path(tmp).resolve()/"ws"
        root.mkdir()
        sys.exit(asyncio.run(run(root)))
