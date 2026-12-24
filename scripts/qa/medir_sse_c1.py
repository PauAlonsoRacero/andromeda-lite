"""C1: mide (1) el retardo que añade la app al flujo SSE del chat y (2) cuánto tarda en liberarse Ollama tras «Parar» (cierre del cliente).

Levanta un Ollama falso que emite un token cada 20 ms y anota cuándo el cliente (la app) le cierra la conexión, arranca el backend real
(uvicorn) apuntando a él, y compara el flujo directo con el flujo a través de la app.
Uso: python3 scripts/qa/medir_sse_c1.py [--tokens 300] [--sin-middleware]    Solo lectura: usa una carpeta temporal.
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[2]
PERIODO = 0.02
EVENTOS: dict = {"cierre": None, "inicio": None, "escritos": 0}


class Falso(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _json(self, obj):
        b = json.dumps(obj).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        if self.path.startswith("/api/tags"):
            return self._json({"models": [{"name": "falso:1b", "model": "falso:1b", "size": 1_000_000_000, "digest": "d", "details": {}}]})
        if self.path.startswith("/api/ps"):
            return self._json({"models": []})
        if self.path.startswith("/api/version"):
            return self._json({"version": "0.13.3"})
        return self._json({})

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        cuerpo = json.loads(self.rfile.read(n) or b"{}")
        if not self.path.startswith("/api/chat") or cuerpo.get("stream") is False:
            return self._json({"message": {"role": "assistant", "content": "ok"}, "done": True, "model": "falso:1b"})
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson")
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        EVENTOS["inicio"] = time.monotonic()
        EVENTOS["escritos"] = 0
        try:
            for i in range(int(os.environ.get("FALSO_TOKENS", "300"))):
                linea = json.dumps({"model": "falso:1b", "message": {"role": "assistant", "content": f"t{i} "}, "done": False}).encode() + b"\n"
                self.wfile.write(f"{len(linea):x}\r\n".encode() + linea + b"\r\n")
                self.wfile.flush()
                EVENTOS["escritos"] += 1
                time.sleep(PERIODO)
            fin = json.dumps({"model": "falso:1b", "message": {"role": "assistant", "content": ""}, "done": True, "eval_count": 300}).encode() + b"\n"
            self.wfile.write(f"{len(fin):x}\r\n".encode() + fin + b"\r\n0\r\n\r\n")
        except (BrokenPipeError, ConnectionResetError):
            EVENTOS["cierre"] = time.monotonic()


def puerto():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


TOKEN = {"X-Andromeda-Token": "c1-medicion"}


def intervalos(url, cuerpo, n_max=200, headers=None):
    ts = []
    with httpx.stream("POST", url, json=cuerpo, timeout=60, headers=headers, trust_env=False) as r:
        for linea in r.iter_lines():
            if linea.strip():
                ts.append(time.monotonic())
            if len(ts) >= n_max:
                break
    return [(b - a) * 1000 for a, b in zip(ts, ts[1:], strict=False)]


def resumen(nombre, v):
    v = sorted(v)
    print(f"  {nombre:28s} p50 {statistics.median(v):6.1f} ms · p95 {v[int(len(v) * .95)]:6.1f} ms · p99 {v[int(len(v) * .99)]:6.1f} ms · máx {v[-1]:6.1f} ms (n={len(v)})")
    return statistics.median(v), v[int(len(v) * .95)]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tokens", type=int, default=300)
    a = ap.parse_args()
    os.environ["FALSO_TOKENS"] = str(a.tokens)
    pf = puerto()
    srv = ThreadingHTTPServer(("127.0.0.1", pf), Falso)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    tmp = Path(tempfile.mkdtemp())
    (tmp / "ws").mkdir()
    (tmp / "data").mkdir()
    pa = puerto()
    env = {**os.environ, "ANDROMEDA_ENVIRONMENT": "test", "ANDROMEDA_RATE_LIMIT": "0", "ANDROMEDA_DATA_DIR": str(tmp / "data"),
           "ANDROMEDA_WORKSPACE": str(tmp / "ws"), "ANDROMEDA_SECRETS_BACKEND": "file", "ANDROMEDA_PORT": str(pa), "HOME": str(tmp),
           "ANDROMEDA_OLLAMA_BASE_URL": f"http://127.0.0.1:{pf}", "ANDROMEDA_SESSION_TOKEN": "c1-medicion", "NO_PROXY": "127.0.0.1,localhost", "no_proxy": "127.0.0.1,localhost"}
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "main:app", "--port", str(pa)], cwd=ROOT / "backend", env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(120):
            try:
                httpx.get(f"http://127.0.0.1:{pa}/api/health", timeout=2, trust_env=False)
                break
            except Exception:  # noqa: BLE001
                time.sleep(0.5)
        base = f"http://127.0.0.1:{pa}"
        print("Flujo de tokens (el Ollama falso emite uno cada 20 ms):")
        d = intervalos(f"http://127.0.0.1:{pf}/api/chat", {"model": "falso:1b", "messages": [], "stream": True})
        resumen("directo al Ollama falso", d)
        cuerpo = {"prompt": "cuenta hasta cien", "stream": True, "model": "falso:1b", "incognito": True}
        r = httpx.post(f"{base}/api/chat", json={**cuerpo, "stream": False}, timeout=30, trust_env=False, headers=TOKEN)
        try:
            v = intervalos(f"{base}/api/chat", cuerpo, headers=TOKEN)
            resumen("a través de la app", v)
        except Exception as exc:  # noqa: BLE001
            print("  no se pudo medir a través de la app:", type(exc).__name__, exc, "· respuesta previa:", r.status_code, r.text[:200])
        print("Parar (el cliente cierra a ~1 s):")
        EVENTOS.update(cierre=None)
        t_cierre = None
        with httpx.stream("POST", f"{base}/api/chat", json=cuerpo, timeout=30, headers=TOKEN, trust_env=False) as resp:
            t0 = time.monotonic()
            for linea in resp.iter_lines():
                if time.monotonic() - t0 > 1.0:
                    t_cierre = time.monotonic()
                    break
        time.sleep(4)
        if EVENTOS["cierre"] and t_cierre:
            print(f"  Ollama notó el cierre {1000 * (EVENTOS['cierre'] - t_cierre):.0f} ms después de que el cliente cerrara")
        else:
            print(f"  Ollama NO notó el cierre en 4 s (escritos {EVENTOS['escritos']} de {a.tokens}): la generación continúa tras «Parar»")
    finally:
        proc.terminate()
        srv.shutdown()


if __name__ == "__main__":
    main()
