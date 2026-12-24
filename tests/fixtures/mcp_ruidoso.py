"""Servidor MCP falso para S29: inunda stderr, lanza un hijo y hace una petición al cliente antes de responder."""
import json
import subprocess
import sys

hijo = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])  # noqa: S603
open(sys.argv[1], "w", encoding="utf-8").write(str(hijo.pid))
sys.stderr.write("ruido " * 40000)                 # ~240 KB: sin drenaje, el pipe se llena y el servidor se bloquea
sys.stderr.flush()
for linea in sys.stdin:
    m = json.loads(linea)
    if m.get("method") == "server/discover":
        print(json.dumps({"jsonrpc": "2.0", "id": m["id"], "error": {"code": -32601, "message": "no"}}), flush=True)
    elif m.get("method") == "initialize":
        print(json.dumps({"jsonrpc": "2.0", "id": 999, "method": "sampling/createMessage", "params": {}}), flush=True)
        respuesta = json.loads(sys.stdin.readline())
        assert respuesta["error"]["code"] == -32601
        print(json.dumps({"jsonrpc": "2.0", "id": m["id"], "result": {"protocolVersion": "2025-11-25",
                          "serverInfo": {"name": "ruidoso"}, "capabilities": {"tools": {}}}}), flush=True)
    elif m.get("method") == "tools/list":
        print(json.dumps({"jsonrpc": "2.0", "id": m["id"], "result": {"tools": []}}), flush=True)
