"""Verifica el transporte registrado mediante el cliente MCP de Codex en un perfil temporal."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading

name = "andromeda-studio"
cfg = json.loads(subprocess.check_output(["codex","mcp","get",name,"--json"]))
transport = cfg["transport"]
assert cfg["enabled"] and transport["type"]=="stdio"
assert transport["args"] == [str(Path(__file__).resolve().parents[1]/"cli/andromeda_cli.py"),"studio","mcp"]
with tempfile.TemporaryDirectory() as tmp:
    env = dict(PATH=os.environ["PATH"], HOME=tmp, CODEX_HOME=tmp, CODEX_DISABLE_UPDATE_CHECK="1")
    subprocess.run(["codex","mcp","add",name,"--",transport["command"],*transport["args"]],
                   cwd=tmp, env=env, stdout=subprocess.DEVNULL, check=True)
    proc = subprocess.Popen(["codex","app-server"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            text=True, env=env, cwd=tmp, stderr=subprocess.DEVNULL)
    timer = threading.Timer(35,proc.kill)
    timer.start()
    def send(method, params, n=None):
        msg = dict(jsonrpc="2.0",method=method,params=params)
        if n is not None:
            msg["id"]=n
        proc.stdin.write(json.dumps(msg)+"\n")
        proc.stdin.flush()
        if n is not None:
            for line in proc.stdout:
                r=json.loads(line)
                if r.get("id")==n:
                    if "error" in r:
                        raise ValueError(r["error"])
                    return r["result"]
            raise TimeoutError(method)
    try:
        send("initialize", {"clientInfo":{"name":"andromeda_local","version":"1.0"}},1)
        send("initialized",{})
        result=send("mcpServerStatus/list",{},2)
        server=next(row for row in result["data"] if row["name"]==name)
        tools=sorted(server["tools"])
        print(json.dumps({"client":"codex","server":name,"tools":tools}))
        assert "andromeda_tools" in tools
    finally:
        timer.cancel()
        proc.stdin.close()
        proc.terminate()
        proc.wait(timeout=10)
