"""Servidor HTTP falso (loopback, puerto efímero) que imita a Ollama nativo o a un servidor compatible con OpenAI.
Solo para pruebas AD4: sin red real, sin Ollama, sin modelo."""
from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Fake:
    def __init__(self, mode="ollama", *, version="0.13.0", logprobs="ok", tools=True, structured=True, think=True, cache=True, ctx_ok=True,
                 stream=True, declare=("tools", "thinking"), chat_status=0, show_ctx=8192):
        self.mode, self.version, self.logprobs, self.tools, self.structured = mode, version, logprobs, tools, structured
        self.think, self.cache, self.ctx_ok, self.stream, self.declare = think, cache, ctx_ok, stream, set(declare)
        self.chat_status, self.show_ctx = chat_status, show_ctx
        self.requests: list[tuple[str, dict]] = []
        self._seen: set[str] = set()
        self.httpd = None

    def start(self):
        fake = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a): ...

            def _send(self, code, obj):
                b = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)

            def do_GET(self):
                fake.requests.append(("GET " + self.path, {}))
                if fake.mode == "ollama":
                    if self.path == "/api/version":
                        return self._send(200, {"version": fake.version})
                    if self.path == "/api/tags":
                        return self._send(200, {"models": [{"name": "m1"}]})
                else:
                    if self.path == "/version":
                        return self._send(200, {"version": fake.version})
                    if self.path == "/v1/models":
                        return self._send(200, {"data": [{"id": "m1", "meta": {"n_ctx_train": fake.show_ctx}}]})
                self._send(404, {"error": "no"})

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n) or b"{}")
                fake.requests.append(("POST " + self.path, body))
                if self.path == "/api/show":
                    return self._send(200, {"capabilities": ["completion", *fake.declare], "model_info": {"x.context_length": fake.show_ctx}})
                if self.path in ("/api/chat", "/v1/chat/completions"):
                    if fake.chat_status:
                        return self._send(fake.chat_status, {"error": "boom"})
                    return fake.chat(self, body)
                self._send(404, {"error": "no"})
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        return self

    @property
    def url(self):
        return f"http://127.0.0.1:{self.httpd.server_address[1]}"

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()

    # ── lógica común del «modelo» ──
    def chat(self, h, body):
        msgs = body.get("messages") or []
        text = " ".join(str(m.get("content")) for m in msgs)
        words = len(text.split())
        key = hashlib.sha1(text[:300].encode()).hexdigest()
        cached = 0
        if self.cache and key in self._seen:
            cached = max(0, words - 6)
        self._seen.add(key)
        content, thinking, calls, lps = "OK", "", [], None
        o = self.mode == "ollama"
        tools, fmt = body.get("tools"), (body.get("format") if o else body.get("response_format"))
        think = body.get("think") if o else (body.get("chat_template_kwargs") or {}).get("enable_thinking")
        if tools and self.tools:
            calls = [{"name": "registrar_valor", "arguments": {"valor": 42}}]
            content = ""
        elif fmt and self.structured:
            content = '{"respuesta":"si","n":1}'
        elif m := re.search(r"ZX-[0-9A-F]{6}", text):
            content = m.group(0) if self.ctx_ok else "no lo sé"
        elif body.get("logprobs"):
            content = "A"
            if self.logprobs == "ok":
                lps = [{"token": "A", "logprob": -0.1, "top_logprobs": [{"token": "A", "logprob": -0.1}, {"token": "B", "logprob": -2.4}]}]
            elif self.logprobs == "nolabels":
                lps = [{"token": "Sí", "logprob": -0.1, "top_logprobs": [{"token": "Sí", "logprob": -0.1}]}]
        elif "Cuenta" in text or "números del 1 al 400" in text:
            content = ",".join(str(i) for i in range(1, 400 if "400" in text else 21))
        if think is not None and self.think and think:
            thinking = "17*23=391"
        if body.get("stream"):
            return self._stream(h, body, content, thinking, calls, lps, words, cached)
        if o:
            msg = {"role": "assistant", "content": content, **({"thinking": thinking} if thinking else {}),
                   **({"tool_calls": [{"function": c} for c in calls]} if calls else {})}
            d = {"message": msg, "done": True, "prompt_eval_count": words - cached, "eval_count": 3}
            if lps is not None:
                d["logprobs"] = lps
            return h._send(200, d)
        msg = {"role": "assistant", "content": content, **({"reasoning_content": thinking} if thinking else {}),
               **({"tool_calls": [{"id": "c1", "type": "function", "function": {"name": c["name"], "arguments": json.dumps(c["arguments"])}}
                                  for c in calls]} if calls else {})}
        ch = {"message": msg, "index": 0}
        if lps is not None:
            ch["logprobs"] = {"content": lps}
        return h._send(200, {"choices": [ch], "usage": {"prompt_tokens": words, "completion_tokens": 3,
                                                        "prompt_tokens_details": {"cached_tokens": cached}}})

    def _stream(self, h, body, content, thinking, calls, lps, words, cached):
        o = self.mode == "ollama"
        h.send_response(200)
        h.send_header("Content-Type", "application/x-ndjson" if o else "text/event-stream")
        h.end_headers()
        pieces = content.split(",") if "," in content else [content[:len(content) // 2], content[len(content) // 2:]] if len(content) > 1 else [content]
        try:
            for i, p in enumerate(pieces if self.stream else [content]):
                p = p + ("," if "," in content and i < len(pieces) - 1 else "")
                if o:
                    line = {"message": {"role": "assistant", "content": p}, "done": False}
                else:
                    line = {"choices": [{"delta": {"content": p}}]}
                self._w(h, line, o)
                time.sleep(0.01)
            if o:
                self._w(h, {"message": {"content": "", **({"thinking": thinking} if thinking else {}),
                                        **({"tool_calls": [{"function": c} for c in calls]} if calls else {})},
                            "done": True, "prompt_eval_count": words - cached, "eval_count": 3, **({"logprobs": lps} if lps else {})}, o)
            else:
                if thinking:
                    self._w(h, {"choices": [{"delta": {"reasoning_content": thinking}}]}, o)
                self._w(h, {"choices": [], "usage": {"prompt_tokens": words, "completion_tokens": 3,
                                                     "prompt_tokens_details": {"cached_tokens": cached}}}, o)
                h.wfile.write(b"data: [DONE]\n\n")
        except (BrokenPipeError, ConnectionResetError):
            pass

    @staticmethod
    def _w(h, obj, ndjson):
        h.wfile.write((json.dumps(obj) + "\n" if ndjson else "data: " + json.dumps(obj) + "\n\n").encode())
        h.wfile.flush()
