"""Servidor falso con la API de OpenAI (como llama.cpp o MLX), solo stdlib. `cola` = respuestas en orden; si está vacía, `plan(cuerpo)`."""
from __future__ import annotations

import http.server
import json
import threading
from contextlib import contextmanager
from pathlib import Path


class Motor:
    def __init__(self):
        self.vistos: list[dict] = []
        self.cola: list = []
        self.plan = lambda cuerpo: {"content": "Hecho."}
        self.url = ""

    def config(self, path: Path) -> Path:
        path.write_text(json.dumps({"providers": [
            {"id": "mlx", "type": "openai_compat", "base_url": self.url, "models": ["qwen"]},
            {"id": "nube", "type": "openai_compat", "base_url": "http://10.0.0.9:8000", "models": ["grande"], "confirmed_remote": True}]}), encoding="utf-8")
        return path


def llama(nombre: str, args: dict):
    """Respuesta que usa una herramienta, nativa o en JSON estructurado según lo que pida el agente."""
    def r(cuerpo):
        if cuerpo.get("tools"):
            return {"content": "", "tool_calls": [{"id": "1", "type": "function", "function": {"name": nombre, "arguments": json.dumps(args)}}]}
        return {"content": json.dumps({"tool": nombre, "arguments": args}, ensure_ascii=False)}
    return r


@contextmanager
def motor():
    m = Motor()

    class H(http.server.BaseHTTPRequestHandler):
        def _fuera(self, code, obj):
            b = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def do_GET(self):
            self._fuera(404, {})

        def do_POST(self):
            cuerpo = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
            if self.path != "/v1/chat/completions":
                return self._fuera(404, {})
            m.vistos.append(cuerpo)
            r = m.cola.pop(0) if m.cola else m.plan
            r = r(cuerpo) if callable(r) else {"content": r}
            self._fuera(200, {"choices": [{"message": {"role": "assistant", **r}, "finish_reason": "stop"}], "usage": {"prompt_tokens": 5, "completion_tokens": 3}})

        def log_message(self, *a):
            pass
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    m.url = f"http://127.0.0.1:{srv.server_port}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        yield m
    finally:
        srv.shutdown()
        srv.server_close()
