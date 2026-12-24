"""Servidor MCP falso por stdio para los tests de contrato (F49). Uso: fake_mcp_server.py <modo>
modos: legacy (2024-11-05, sin discover), v2025 (2025-11-25), stateless (2026-07-28, con discover y resultType),
       futuro (responde una versión que no existe), input (stateless; la herramienta pide input_required)."""
import json
import sys

modo = sys.argv[1]
version = {"legacy": "2024-11-05", "v2025": "2025-11-25", "stateless": "2026-07-28", "input": "2026-07-28",
           "futuro": "2099-01-01", "shuffle": "2026-07-28", "moderno_viejo": "2026-07-28", "lento": "2026-07-28"}[modo]
discover_n = 0
TOOLS = [{"name": "zeta", "description": "z", "inputSchema": {"type": "object"}},
         {"name": "alfa", "description": "a", "inputSchema": {"type": "object"}}]
vistos = []


def send(i, result=None, error=None):
    m = {"jsonrpc": "2.0", "id": i}
    m.update({"error": error} if error else {"result": result})
    print(json.dumps(m), flush=True)


for line in sys.stdin:
    try:
        msg = json.loads(line)
    except ValueError:
        continue
    met, i, par = msg.get("method"), msg.get("id"), msg.get("params") or {}
    if i is None:
        continue
    vistos.append({"m": met, "meta": par.get("_meta")})
    if met == "server/discover" and modo == "lento":
        discover_n += 1
        if discover_n == 1:
            continue                    # 13-dic: arranque lento (como pandoc vía uvx): el primer discover no llega a tiempo
        send(i, {"supportedVersions": ["2026-07-28"], "_meta": {"io.modelcontextprotocol/serverInfo": {"name": "lento"}}})
    elif met == "initialize" and modo == "lento":
        send(i, error={"code": -32022, "message": "connection is serving the 2026-07-28 protocol; the initialize method was removed"})
    elif met == "server/discover" and modo == "moderno_viejo":
        send(i, error={"code": -32022, "message": "Unsupported protocol version", "data": {"supported": ["2099-01-01"]}})
    elif met == "server/discover":
        if modo in ("stateless", "input", "shuffle"):
            send(i, {"supportedVersions": ["2026-07-28", "2025-11-25"],
                     "_meta": {"io.modelcontextprotocol/serverInfo": {"name": "fake"}}, "seen_meta": par.get("_meta")})
        else:
            send(i, error={"code": -32601, "message": "Method not found"})
    elif met == "initialize" and modo in ("stateless", "input", "shuffle"):
        send(i, error={"code": -32601, "message": "Method not found (initialize eliminado en 2026-07-28)"})
    elif met == "initialize":
        send(i, {"protocolVersion": version, "capabilities": {"tools": {}}, "serverInfo": {"name": "fake", "version": "0"}})
    elif met == "tools/list":
        if par.get("cursor") == "p2":
            send(i, {"tools": [{"name": "beta", "inputSchema": {}}]})
        else:
            r = {"tools": list(reversed(TOOLS)) if modo == "shuffle" else TOOLS, "nextCursor": "p2"}
            if modo == "stateless":
                r["ttlMs"] = 50
            send(i, r)
    elif met == "tools/call":
        if modo == "input":
            send(i, {"resultType": "input_required", "inputRequests": {}})
        elif par.get("name") == "meta":
            send(i, {"content": [{"type": "text", "text": json.dumps(vistos[-1]["meta"])}]})
        else:
            r = {"content": [{"type": "text", "text": "ok"}]}
            if modo in ("stateless", "shuffle"):
                r["resultType"] = "complete"
            send(i, r)
    else:
        send(i, error={"code": -32601, "message": "Method not found"})
