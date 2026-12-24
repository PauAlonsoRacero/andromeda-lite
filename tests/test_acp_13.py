"""ACP por stdio: protocolo v1, chat y (si el editor lo declara) /read /apply /run, cancelación sin error, stdout limpio."""
import importlib.util
import io
import json
import os
import subprocess
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("andromeda_cli_acp", ROOT / "cli" / "andromeda_cli.py")
cli = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cli)


def agente(stream):
    out = io.StringIO()
    return cli.AcpAgent("http://b", out=out, stream=stream), out


def lineas(out):
    return [json.loads(x) for x in out.getvalue().splitlines()]


def esperar(ag):
    for t in ag.threads:
        t.join(5)


def abrir(ag):
    ag.handle({"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {"protocolVersion": 1}})
    ag.handle({"jsonrpc": "2.0", "id": 1, "method": "session/new", "params": {"cwd": os.path.abspath("/tmp"), "mcpServers": []}})


def test_initialize_sin_capacidades_de_mas():
    ag, out = agente(None)
    ag.handle({"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {"protocolVersion": 7, "clientCapabilities": {"fs": {"readTextFile": True}}}})
    r = lineas(out)[0]["result"]
    assert r["protocolVersion"] == 1 and r["authMethods"] == [] and r["agentInfo"]["name"] == "andromeda"
    c = r["agentCapabilities"]
    assert c["loadSession"] is False and c["promptCapabilities"] == {"image": False, "audio": False, "embeddedContext": True} and not any(c["mcpCapabilities"].values())


def test_session_new_exige_cwd_absoluto():
    ag, out = agente(None)
    ag.handle({"jsonrpc": "2.0", "id": 1, "method": "session/new", "params": {"cwd": "relativo"}})
    assert lineas(out)[0]["error"]["code"] == -32602
    ag.handle({"jsonrpc": "2.0", "id": 2, "method": "session/new", "params": {"cwd": os.path.abspath("/x")}})
    assert lineas(out)[1]["result"]["sessionId"].startswith("sess_")


def test_prompt_streaming_historial_y_formato():
    vistos = []

    def stream(url, payload, on_token, on_complete, on_error):
        vistos.append(payload)
        on_token("ho", None); on_token("la", None); on_complete({})
    ag, out = agente(stream)
    abrir(ag)
    sid = lineas(out)[1]["result"]["sessionId"]
    pr = lambda i, t: ag.handle({"jsonrpc": "2.0", "id": i, "method": "session/prompt", "params": {"sessionId": sid, "prompt": [{"type": "text", "text": t}, {"type": "image", "data": "x"}, {"type": "resource_link", "uri": "file:///a.py", "name": "a.py"}]}})  # noqa: E731
    pr(2, "hola?"); esperar(ag)
    ms = lineas(out)[2:]
    ups = [m for m in ms if m.get("method") == "session/update"]
    assert [u["params"]["update"]["content"]["text"] for u in ups] == ["ho", "la"]
    assert all(u["params"]["update"]["sessionUpdate"] == "agent_message_chunk" and u["params"]["sessionId"] == sid for u in ups)
    assert ms[-1] == {"jsonrpc": "2.0", "id": 2, "result": {"stopReason": "end_turn"}}
    assert "hola?" in vistos[0]["prompt"] and "a.py" in vistos[0]["prompt"] and "image" not in vistos[0]["prompt"]
    pr(3, "otra"); esperar(ag)
    assert vistos[1]["conversation_history"][-1] == {"role": "assistant", "content": "hola"}
    assert all("\n" not in json.dumps(m) for m in ms)                            # un mensaje por línea


def test_cancelacion_responde_cancelled_y_no_error():
    soltar = threading.Event()

    def stream(url, payload, on_token, on_complete, on_error):
        on_token("a", None)
        soltar.wait(5)
        on_token("b", None); on_complete({})
    ag, out = agente(stream)
    abrir(ag)
    sid = lineas(out)[1]["result"]["sessionId"]
    ag.handle({"jsonrpc": "2.0", "id": 2, "method": "session/prompt", "params": {"sessionId": sid, "prompt": [{"type": "text", "text": "x"}]}})
    for _ in range(100):
        if any(m.get("method") == "session/update" for m in lineas(out)):
            break
        threading.Event().wait(0.02)
    ag.handle({"jsonrpc": "2.0", "method": "session/cancel", "params": {"sessionId": sid}})
    soltar.set(); esperar(ag)
    ms = lineas(out)
    assert ms[-1]["result"] == {"stopReason": "cancelled"} and "error" not in ms[-1]
    assert [m["params"]["update"]["content"]["text"] for m in ms if m.get("method") == "session/update"] == ["a"]    # nada tras cancelar


def test_errores_del_backend_y_peticiones_malas():
    ag, out = agente(lambda u, p, t, c, e: e("Connection refused"))
    abrir(ag)
    sid = lineas(out)[1]["result"]["sessionId"]
    ag.handle({"jsonrpc": "2.0", "id": 2, "method": "session/prompt", "params": {"sessionId": sid, "prompt": [{"type": "text", "text": "x"}]}})
    esperar(ag)
    assert lineas(out)[-1]["error"]["code"] == -32603 and "Connection refused" in lineas(out)[-1]["error"]["message"]
    n = len(lineas(out))
    ag.handle({"jsonrpc": "2.0", "id": 3, "method": "session/prompt", "params": {"sessionId": "nope", "prompt": []}})
    ag.handle({"jsonrpc": "2.0", "id": 4, "method": "session/prompt", "params": {"sessionId": sid, "prompt": [{"type": "image"}]}})
    ag.handle({"jsonrpc": "2.0", "id": 5, "method": "fs/read_text_file", "params": {}})
    ag.handle({"jsonrpc": "2.0", "method": "algo/notificacion"})
    ms = lineas(out)[n:]
    assert [m["error"]["code"] for m in ms] == [-32602, -32602, -32601]            # la notificación desconocida no responde


def test_bucle_stdio_json_roto():
    out = io.StringIO()
    entrada = io.StringIO('basura\\n'.replace("\\n", "\n") + '{"jsonrpc":"2.0","id":0,"method":"initialize","params":{"protocolVersion":1}}\n')
    assert cli.cmd_acp([], stdin=entrada, stdout=out) == 0
    ms = lineas(out)
    assert ms[0]["error"]["code"] == -32700 and ms[1]["result"]["protocolVersion"] == 1
