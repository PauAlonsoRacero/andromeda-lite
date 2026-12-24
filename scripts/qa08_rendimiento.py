#!/usr/bin/env python3
"""qa08_rendimiento.py — QA-08: línea base y presupuestos de rendimiento MEDIDOS, con ratchet de tamaños.

  scripts/qa08_rendimiento.py medir  [--repeticiones 3] [--json ruta]   mide y muestra (no escribe presupuestos)
  scripts/qa08_rendimiento.py check  [--json ruta]                      mide y compara con config/perf_budgets.json (código 1 si se pasa)
  scripts/qa08_rendimiento.py check-tamanos                             solo tamaños (bundle y archivos): no arranca nada, es lo que va en CI
  scripts/qa08_rendimiento.py update [--permitir-subida "motivo"]       fija presupuestos = medición × margen (explícito)

Qué mide (y registra con el hardware de la máquina que midió):
  · arranque: del lanzamiento del proceso a que /api/health responda;
  · reposo: memoria (RSS del proceso y sus hijos) y CPU tras el arranque, sin peticiones;
  · bundle: bytes de frontend/dist (total JS, total CSS, entrada y trozo mayor);
  · latencia de rutas: p50/p95 de varias rutas locales (sin Ollama real);
  · tiempo al primer token: POST /api/chat contra un Ollama falso que emite un token cada 20 ms.
Reglas (Plan v10 QA-08):
  · NO se comparan equipos distintos: los presupuestos de tiempo/memoria/CPU solo se aplican si la huella de hardware del
    presupuesto coincide con la de esta máquina; si no, se OMITEN y se dice. Los tamaños (bundle, archivos) no dependen del
    equipo y se aplican siempre.
  · Los presupuestos se fijan DESPUÉS de medir, con margen (MARGEN). `update` no sube un presupuesto de tamaño sin
    --permitir-subida «motivo» (ratchet: solo baja o se queda).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BUDGETS = ROOT / "config/perf_budgets.json"
DIST = ROOT / "frontend/dist"
VERSION = 1
# Margen sobre lo medido: tiempo/CPU más holgado (el ruido de una máquina compartida es grande), memoria y tamaños más justos.
MARGEN = {"arranque_ms": 2.0, "reposo_mem_mb": 1.5, "reposo_cpu_pct": 3.0, "ruta_p95_ms": 3.0, "ttft_p95_ms": 3.0,
          "bundle_bytes": 1.05, "archivo_lineas": 1.05}
RUTAS = ["/api/health", "/api/chats", "/api/models", "/api/uistate", "/api/inference/health", "/api/projects"]
PERIODO_TOKEN = 0.02
LIMITE_LINEAS = 800                    # solo se vigilan los archivos de código más grandes que esto
CODIGO = (".py", ".js", ".jsx", ".mjs", ".css")
IGNORAR = {"node_modules", "dist", "__pycache__", ".venv", ".pytest_cache", ".ruff_cache", "tests", "data", "eval", "test", "public", "i18n"}


# ── hardware ─────────────────────────────────────────────────────────────────────────────────────────────────────────
def _cpu_modelo() -> str:
    try:
        if sys.platform == "darwin":
            return subprocess.run(["sysctl", "-n", "machdep.cpu.brand_string"], capture_output=True, text=True, timeout=5).stdout.strip()
        if sys.platform.startswith("linux"):
            for ln in Path("/proc/cpuinfo").read_text(errors="ignore").splitlines():
                if ln.lower().startswith("model name"):
                    return ln.split(":", 1)[1].strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return platform.processor() or platform.machine()


def hardware() -> dict:
    import psutil
    h = {"sistema": platform.system(), "arquitectura": platform.machine(), "cpu": _cpu_modelo(), "nucleos_logicos": os.cpu_count() or 0,
         "ram_gb": round(psutil.virtual_memory().total / 2**30), "python": platform.python_version()}
    h["huella"] = huella(h)
    return h


def huella(h: dict) -> str:
    """Identifica la clase de equipo (no la versión de Python ni la carga): sistema, arquitectura, CPU, núcleos y RAM."""
    base = "|".join(str(h.get(k, "")) for k in ("sistema", "arquitectura", "cpu", "nucleos_logicos", "ram_gb"))
    return hashlib.sha256(base.encode()).hexdigest()[:16]


# ── tamaños (no dependen del equipo) ─────────────────────────────────────────────────────────────────────────────────
def medir_bundle(dist: Path = DIST) -> dict:
    assets = dist / "assets"
    js = {p.name: p.stat().st_size for p in assets.glob("*.js")} if assets.is_dir() else {}
    css = {p.name: p.stat().st_size for p in assets.glob("*.css")} if assets.is_dir() else {}
    entrada = 0
    idx = dist / "index.html"
    if idx.is_file():
        m = re.search(r'src="/?assets/(index-[^"]+\.js)"', idx.read_text(encoding="utf-8", errors="ignore")) or \
            re.search(r'src="[^"]*assets/([^"/]+\.js)"', idx.read_text(encoding="utf-8", errors="ignore"))
        entrada = js.get(m.group(1), 0) if m else 0
    return {"js_total": sum(js.values()), "css_total": sum(css.values()), "js_entrada": entrada, "js_mayor": max(js.values(), default=0),
            "n_js": len(js)}


def medir_archivos(root: Path = ROOT) -> dict:
    """Líneas de los archivos de código fuente por encima de LIMITE_LINEAS (ruta relativa → líneas)."""
    out = {}
    for base in ("backend", "frontend/src", "scripts", "desktop.py"):
        p = root / base
        for f in ([p] if p.is_file() else sorted(p.rglob("*")) if p.is_dir() else []):
            if f.suffix not in CODIGO or any(part in IGNORAR for part in f.relative_to(root).parts[:-1]):
                continue
            try:
                n = sum(1 for _ in f.open("rb"))
            except OSError:
                continue
            if n > LIMITE_LINEAS:
                out[f.relative_to(root).as_posix()] = n
    return out


# ── tiempo y recursos (dependen del equipo) ──────────────────────────────────────────────────────────────────────────
class _Falso(BaseHTTPRequestHandler):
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
            return self._json({"models": [{"name": "falso:1b", "model": "falso:1b", "size": 1_000_000_000, "details": {}}]})
        if self.path.startswith("/api/version"):
            return self._json({"version": "0.30.10"})
        return self._json({"models": []} if self.path.startswith("/api/ps") else {})

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(n)
        if not self.path.startswith("/api/chat"):
            return self._json({})
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson")
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        try:
            for i in range(8):
                ln = json.dumps({"model": "falso:1b", "message": {"role": "assistant", "content": f"t{i} "}, "done": False}).encode() + b"\n"
                self.wfile.write(f"{len(ln):x}\r\n".encode() + ln + b"\r\n")
                self.wfile.flush()
                time.sleep(PERIODO_TOKEN)
            fin = json.dumps({"model": "falso:1b", "message": {"role": "assistant", "content": ""}, "done": True, "eval_count": 8}).encode() + b"\n"
            self.wfile.write(f"{len(fin):x}\r\n".encode() + fin + b"\r\n0\r\n\r\n")
        except (BrokenPipeError, ConnectionResetError):
            pass


def _puerto() -> int:
    import socket
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def primer_token(linea: str) -> bool:
    """¿Esta línea SSE trae texto del modelo? (el primer evento del chat es un fragmento vacío de arranque)."""
    if not linea.startswith("data:"):
        return False
    try:
        return bool(json.loads(linea[5:].strip()).get("content"))
    except (ValueError, AttributeError):
        return False


def _pct(v: list[float], q: float) -> float:
    v = sorted(v)
    return v[min(len(v) - 1, int(round(q * (len(v) - 1))))]


def medir_una(n_rutas: int = 20, reposo_s: float = 3.0, n_ttft: int = 5) -> dict:
    """Una pasada completa en una carpeta temporal (no toca datos reales). Mide con el servidor real (uvicorn) y un Ollama falso."""
    import httpx
    import psutil
    pf = _puerto()
    srv = ThreadingHTTPServer(("127.0.0.1", pf), _Falso)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    tmp = Path(tempfile.mkdtemp(prefix="andromeda-qa08-"))
    (tmp / "ws").mkdir()
    (tmp / "data").mkdir()
    pa = _puerto()
    tok = "qa08-medicion"
    env = {**os.environ, "ANDROMEDA_ENVIRONMENT": "test", "ANDROMEDA_RATE_LIMIT": "0", "ANDROMEDA_DATA_DIR": str(tmp / "data"),
           "ANDROMEDA_WORKSPACE": str(tmp / "ws"), "ANDROMEDA_SECRETS_BACKEND": "file", "ANDROMEDA_PORT": str(pa), "HOME": str(tmp),
           "ANDROMEDA_OLLAMA_BASE_URL": f"http://127.0.0.1:{pf}", "ANDROMEDA_SESSION_TOKEN": tok, "NO_PROXY": "127.0.0.1,localhost",
           "no_proxy": "127.0.0.1,localhost"}
    base, hd = f"http://127.0.0.1:{pa}", {"X-Andromeda-Token": tok}
    t0 = time.monotonic()
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "main:app", "--port", str(pa)], cwd=ROOT / "backend", env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        arranque = None
        while time.monotonic() - t0 < 90:
            try:
                httpx.get(f"{base}/api/health", timeout=2, trust_env=False)
                arranque = (time.monotonic() - t0) * 1000
                break
            except Exception:  # noqa: BLE001
                time.sleep(0.05)
        if arranque is None:
            raise RuntimeError("el backend no arrancó en 90 s")
        ps = psutil.Process(proc.pid)
        time.sleep(1.0)                                              # asienta el arranque antes de medir el reposo
        cpu0, w0 = sum(ps.cpu_times()[:2]), time.monotonic()
        time.sleep(reposo_s)
        cpu_pct = (sum(ps.cpu_times()[:2]) - cpu0) / (time.monotonic() - w0) * 100
        procs = [ps, *ps.children(recursive=True)]
        mem = sum(p.memory_info().rss for p in procs if p.is_running()) / 2**20
        rutas = {}
        with httpx.Client(base_url=base, headers=hd, timeout=30, trust_env=False) as c:
            for ruta in RUTAS:
                c.get(ruta)                                           # calentamiento
                v = []
                for _ in range(n_rutas):
                    a = time.perf_counter()
                    c.get(ruta)
                    v.append((time.perf_counter() - a) * 1000)
                rutas[ruta] = {"p50_ms": round(statistics.median(v), 2), "p95_ms": round(_pct(v, 0.95), 2)}
            ttft = []
            for _ in range(n_ttft):
                a = time.perf_counter()
                with c.stream("POST", "/api/chat", json={"prompt": "hola", "stream": True, "model": "falso:1b", "incognito": True}) as r:
                    for ln in r.iter_lines():
                        if primer_token(ln):
                            ttft.append((time.perf_counter() - a) * 1000)
                            break
        return {"arranque_ms": round(arranque, 1), "reposo_mem_mb": round(mem, 1), "reposo_cpu_pct": round(cpu_pct, 2), "rutas": rutas,
                "ttft_ms": {"p50": round(statistics.median(ttft), 1) if ttft else None, "p95": round(_pct(ttft, 0.95), 1) if ttft else None,
                            "n": len(ttft)}}
    finally:
        proc.terminate()
        try:
            proc.wait(10)
        except subprocess.TimeoutExpired:
            proc.kill()
        srv.shutdown()


def agregar(pasadas: list[dict]) -> dict:
    """Mediana de las repeticiones + dispersión (coeficiente de variación del arranque y de la memoria) para juzgar la reproducibilidad."""
    def med(f):
        return round(statistics.median(f(p) for p in pasadas), 2)

    def cv(f):
        v = [f(p) for p in pasadas]
        return round(statistics.pstdev(v) / statistics.mean(v), 3) if len(v) > 1 and statistics.mean(v) else 0.0
    rutas = {r: {"p50_ms": med(lambda p, r=r: p["rutas"][r]["p50_ms"]), "p95_ms": med(lambda p, r=r: p["rutas"][r]["p95_ms"])} for r in pasadas[0]["rutas"]}
    return {"repeticiones": len(pasadas), "arranque_ms": med(lambda p: p["arranque_ms"]), "reposo_mem_mb": med(lambda p: p["reposo_mem_mb"]),
            "reposo_cpu_pct": med(lambda p: p["reposo_cpu_pct"]), "rutas": rutas,
            "ttft_ms": {"p50": med(lambda p: p["ttft_ms"]["p50"]), "p95": med(lambda p: p["ttft_ms"]["p95"])},
            "dispersion_cv": {"arranque": cv(lambda p: p["arranque_ms"]), "memoria": cv(lambda p: p["reposo_mem_mb"])}}


def medir(repeticiones: int = 3, **kw) -> dict:
    return {"hardware": hardware(), "tiempos": agregar([medir_una(**kw) for _ in range(max(1, repeticiones))]),
            "bundle": medir_bundle(), "archivos": medir_archivos()}


# ── presupuestos ─────────────────────────────────────────────────────────────────────────────────────────────────────
def presupuestos_desde(m: dict) -> dict:
    t = m["tiempos"]
    return {"version": VERSION, "hardware": m["hardware"], "margen": MARGEN,
            "tiempos": {"arranque_ms": round(t["arranque_ms"] * MARGEN["arranque_ms"]), "reposo_mem_mb": round(t["reposo_mem_mb"] * MARGEN["reposo_mem_mb"]),
                        "reposo_cpu_pct": round(max(t["reposo_cpu_pct"], 0.5) * MARGEN["reposo_cpu_pct"], 1),
                        "ruta_p95_ms": {r: round(max(v["p95_ms"], 5.0) * MARGEN["ruta_p95_ms"]) for r, v in t["rutas"].items()},
                        "ttft_p95_ms": round(max(t["ttft_ms"]["p95"], 20.0) * MARGEN["ttft_p95_ms"])},
            "medicion_de_partida": {"arranque_ms": t["arranque_ms"], "reposo_mem_mb": t["reposo_mem_mb"], "reposo_cpu_pct": t["reposo_cpu_pct"],
                                    "ttft_p95_ms": t["ttft_ms"]["p95"], "repeticiones": t["repeticiones"], "dispersion_cv": t["dispersion_cv"]},
            "bundle_bytes": {k: round(v * MARGEN["bundle_bytes"]) for k, v in m["bundle"].items() if k != "n_js"},
            "archivo_lineas": {k: round(v * MARGEN["archivo_lineas"]) for k, v in m["archivos"].items()}}


def comparar_tamanos(pres: dict, bundle: dict, archivos: dict) -> list[str]:
    """Ratchet de tamaños: solo falla si algo CRECE por encima de su presupuesto; un archivo grande nuevo también."""
    fallos = []
    for k, tope in pres.get("bundle_bytes", {}).items():
        if bundle.get(k, 0) > tope:
            fallos.append(f"bundle {k}: {bundle[k]} B > presupuesto {tope} B")
    topes = pres.get("archivo_lineas", {})
    for f, n in archivos.items():
        if f not in topes:
            fallos.append(f"archivo nuevo por encima de {LIMITE_LINEAS} líneas: {f} ({n}); divídelo o acuérdalo con --permitir-subida")
        elif n > topes[f]:
            fallos.append(f"{f}: {n} líneas > presupuesto {topes[f]}")
    return fallos


def comparar_tiempos(pres: dict, hw: dict, tiempos: dict) -> tuple[list[str], str | None]:
    """([fallos], motivo_de_omision). Solo se comparan tiempos entre equipos de la MISMA huella de hardware."""
    if pres.get("hardware", {}).get("huella") != hw.get("huella"):
        return [], (f"hardware distinto (presupuesto {pres.get('hardware', {}).get('cpu')!r} · {pres.get('hardware', {}).get('nucleos_logicos')} núcleos; "
                    f"esta máquina {hw.get('cpu')!r} · {hw.get('nucleos_logicos')}): los tiempos no se comparan")
    p = pres["tiempos"]
    fallos = []
    for k, v in (("arranque_ms", tiempos["arranque_ms"]), ("reposo_mem_mb", tiempos["reposo_mem_mb"]), ("reposo_cpu_pct", tiempos["reposo_cpu_pct"]),
                 ("ttft_p95_ms", tiempos["ttft_ms"]["p95"])):
        if v > p[k]:
            fallos.append(f"{k}: {v} > presupuesto {p[k]}")
    for r, tope in p["ruta_p95_ms"].items():
        v = tiempos["rutas"].get(r, {}).get("p95_ms")
        if v is not None and v > tope:
            fallos.append(f"ruta {r} p95: {v} ms > presupuesto {tope} ms")
    return fallos, None


def aplicar_ratchet(nuevo: dict, previo: dict | None, permitir: str | None) -> list[str]:
    """Si ya hay presupuestos de tamaño, `update` no puede SUBIRLOS sin motivo explícito. Devuelve los aumentos rechazados."""
    if not previo or permitir:
        return []
    subidas = []
    for sec in ("bundle_bytes", "archivo_lineas"):
        for k, v in nuevo.get(sec, {}).items():
            if k in previo.get(sec, {}) and v > previo[sec][k]:
                subidas.append(f"{sec}.{k}: {previo[sec][k]} → {v}")
    return subidas


def _carga() -> dict | None:
    return json.loads(BUDGETS.read_text(encoding="utf-8")) if BUDGETS.is_file() else None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("modo", choices=["medir", "check", "check-tamanos", "update"])
    ap.add_argument("--repeticiones", type=int, default=3)
    ap.add_argument("--json")
    ap.add_argument("--permitir-subida", metavar="MOTIVO")
    a = ap.parse_args(argv)
    pres = _carga()
    if a.modo == "check-tamanos":
        if not pres:
            print("FALLA no hay config/perf_budgets.json: ejecuta «update» tras medir")
            return 1
        f = comparar_tamanos(pres, medir_bundle(), medir_archivos())
        print("\n".join("FALLA " + x for x in f) or "tamaños dentro de presupuesto")
        return 1 if f else 0
    m = medir(a.repeticiones)
    if a.json:
        Path(a.json).write_text(json.dumps(m, indent=1, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({"hardware": m["hardware"], "tiempos": m["tiempos"], "bundle": m["bundle"]}, indent=1, ensure_ascii=False))
    if a.modo == "update":
        nuevo = presupuestos_desde(m)
        subidas = aplicar_ratchet(nuevo, pres, a.permitir_subida)
        if subidas:
            print("RECHAZADO: update subiría presupuestos de tamaño (ratchet). Usa --permitir-subida «motivo» si es deliberado:\n  " + "\n  ".join(subidas))
            return 1
        if pres and a.permitir_subida:
            nuevo["subidas_permitidas"] = [*pres.get("subidas_permitidas", []), a.permitir_subida]
        BUDGETS.write_text(json.dumps(nuevo, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"presupuestos escritos en {BUDGETS.relative_to(ROOT)}")
        return 0
    if a.modo == "check":
        if not pres:
            print("FALLA no hay presupuestos")
            return 1
        ft, omit = comparar_tiempos(pres, m["hardware"], m["tiempos"])
        fs = comparar_tamanos(pres, m["bundle"], m["archivos"])
        if omit:
            print("OMITIDO", omit)
        print("\n".join("FALLA " + x for x in ft + fs) or "dentro de presupuesto")
        return 1 if ft + fs else 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
