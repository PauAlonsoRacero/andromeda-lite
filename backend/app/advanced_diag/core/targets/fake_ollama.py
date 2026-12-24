"""targets/fake_ollama.py — Ollama SINTÉTICO para pruebas y demostración. NO es Ollama: responde con respuestas deterministas y tiempos simulados.

Sirve para ejercitar el asistente de campañas sin GPU. Todo lo medido contra él se etiqueta origen «simulated»; nunca se mezcla con datos reales.
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .. import cases

MODELS = [  # (nombre, parámetros, tok/s simulados, probabilidad de acierto, es_embedding, dims)
    ("llama3.2:3b", "3.2B", 90, 0.78, False, 0), ("qwen2.5-coder:7b", "7.6B", 48, 0.9, False, 0), ("mistral:7b", "7.2B", 42, 0.85, False, 0),
    ("gemma2:27b", "27B", 14, 0.97, False, 0), ("nomic-embed-text", "137M", 0, 0, True, 768), ("bge-m3", "567M", 0, 0, True, 1024),
]
GOOD = {"chat-math": "51", "chat-capital": "París", "chat-lang": "Un ordinador és una màquina que processa dades.", "chat-list": "lunes, martes, miércoles, jueves, viernes, sábado, domingo",
        "code-sum": "def suma(a, b):\n    return a + b", "code-fact": "def factorial(n):\n    r = 1\n    for i in range(2, n + 1):\n        r *= i\n    return r",
        "code-pal": "def es_palindromo(s):\n    s = s.lower()\n    return s == s[::-1]", "rag-port": "8431", "rag-day": "domingo", "rag-none": "NO_SE",
        "agent-search": '{"tool":"search","args":{"q":"tiempo Badalona"}}', "agent-file": '{"tool":"read_file","args":{"path":"notas.txt"}}', "agent-calc": '{"tool":"calc","args":{"expr":"12*(3+4)"}}'}
BAD = "No estoy seguro, pero creo que depende del contexto."


def _h(s: str) -> float:
    return int(hashlib.sha256(s.encode()).hexdigest()[:8], 16) / 0xFFFFFFFF


def _vec(text: str, dims: int) -> list[float]:
    v = [0.0] * dims
    for w in re.findall(r"\w+", text.lower()):
        if len(w) < 3:
            continue
        for k in range(3):
            v[int(hashlib.md5(f"{w[:5]}{k}".encode(), usedforsecurity=False).hexdigest()[:6], 16) % dims] += 1.0 / (k + 1)
    return v


class FakeOllama:
    def __init__(self, ps_down: bool = False):
        self.loaded: dict[str, float] = {}
        self.ps_down = ps_down
        self.srv: ThreadingHTTPServer | None = None
        self.requests: list[str] = []

    def start(self) -> int:
        me = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def _out(self, obj, code=200):
                b = json.dumps(obj).encode()
                self.send_response(code); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)

            def do_GET(self):
                me.requests.append("GET " + self.path)
                if self.path == "/api/version":
                    return self._out({"version": "0.0.0-fake"})
                if self.path == "/api/tags":
                    return self._out({"models": [{"name": n, "size": 1, "details": {"parameter_size": p, "family": "bert" if e else "llama", "quantization_level": "Q4_K_M"}} for n, p, _s, _q, e, _d in MODELS]})
                if self.path == "/api/ps":
                    if me.ps_down:
                        return self._out({"error": "down"}, 500)
                    return self._out({"models": [{"name": n, "size_vram": 1} for n in me.loaded]})
                self._out({"error": "nf"}, 404)

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n) or b"{}")
                me.requests.append("POST " + self.path)
                spec = next((m for m in MODELS if m[0] == body.get("model")), None)
                if spec is None:
                    return self._out({"error": f"model '{body.get('model')}' not found"}, 404)
                if self.path == "/api/embed":
                    cold = spec[0] not in me.loaded
                    me.loaded[spec[0]] = time.time()
                    time.sleep(0.25 if cold else 0.01)
                    inp = body["input"] if isinstance(body["input"], list) else [body["input"]]
                    return self._out({"embeddings": [_vec(t, spec[5] or 64) for t in inp], "load_duration": 250_000_000 if cold else 0})
                if self.path == "/api/generate":
                    if body.get("keep_alive") == 0:
                        me.loaded.pop(spec[0], None)
                        return self._out({"done": True})
                    cold = spec[0] not in me.loaded
                    me.loaded[spec[0]] = time.time()
                    case = next((c for c in cases.CASES + cases.ROBUST if c["prompt"] == body.get("prompt")), None)
                    cid = case["id"] if case else "x"
                    ok = _h(spec[0] + cid + str(body.get("options", {}).get("seed"))) < spec[3]
                    text = GOOD.get(cid, "Respuesta de prueba.") if ok else BAD
                    toks = text.split(" ")
                    time.sleep(0.3 if cold else 0.0)
                    self.send_response(200); self.send_header("Content-Type", "application/x-ndjson"); self.send_header("Transfer-Encoding", "chunked"); self.end_headers()
                    tps = spec[2]
                    time.sleep(0.02 + 12 / (tps * 100))
                    for i, t in enumerate(toks):
                        chunk = json.dumps({"response": t + (" " if i < len(toks) - 1 else ""), "done": False}).encode() + b"\n"
                        self.wfile.write(f"{len(chunk):x}\r\n".encode() + chunk + b"\r\n"); self.wfile.flush()
                        time.sleep(1 / (tps * 4))
                    fin = json.dumps({"response": "", "done": True, "done_reason": "stop", "eval_count": len(toks), "eval_duration": int(len(toks) / (tps * 4) * 1e9 * 4),
                                      "prompt_eval_count": len(body.get("prompt", "")) // 4, "load_duration": 300_000_000 if cold else 0}).encode() + b"\n"
                    self.wfile.write(f"{len(fin):x}\r\n".encode() + fin + b"\r\n0\r\n\r\n"); self.wfile.flush()
                    return
                self._out({"error": "nf"}, 404)

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.srv.daemon_threads = True
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        return self.srv.server_address[1]

    def stop(self):
        if self.srv:
            self.srv.shutdown(); self.srv.server_close()
