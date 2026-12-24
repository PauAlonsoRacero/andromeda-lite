"""scripts/real/rt.py — runtime común del kit de pruebas reales (solo stdlib).

Contrato: Run (resultados .jsonl/.summary.json/.md), add_common_args, Ollama (cliente HTTP con tiempos), start_fake (servidor falso del
repo), estadística (wilson, bootstrap_ci, pctl, summ). Un módulo = scripts/real/<nombre>.py con MODULE y main(argv)->int.
"""
from __future__ import annotations

import json
import math
import os
import platform
import random
import statistics
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for _p in (str(ROOT), str(ROOT / "backend")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

DEFAULT_BASE = "http://127.0.0.1:11434"
MIN_OLLAMA_LOGPROBS = (0, 12, 11)


# ── estadística (stdlib) ────────────────────────────────────────────────────────────────────────────────────────────────────
def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """Intervalo de Wilson para una proporción k/n. (0,0) si n=0."""
    if n <= 0:
        return (0.0, 0.0)
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (max(0.0, c - h), min(1.0, c + h))


def mean(xs) -> float:
    xs = list(xs)
    return sum(xs) / len(xs) if xs else float("nan")


def bootstrap_ci(xs, stat=mean, iters: int = 2000, seed: int = 0, alpha: float = 0.05) -> tuple[float, float]:
    """IC percentil por bootstrap (determinista por semilla). (nan,nan) si no hay datos; (x,x) si hay un solo dato."""
    xs = [float(x) for x in xs]
    if not xs:
        return (float("nan"), float("nan"))
    if len(xs) == 1:
        return (xs[0], xs[0])
    rng = random.Random(seed)
    n = len(xs)
    vals = sorted(stat([xs[rng.randrange(n)] for _ in range(n)]) for _ in range(iters))
    lo = vals[int((alpha / 2) * (iters - 1))]
    hi = vals[int((1 - alpha / 2) * (iters - 1))]
    return (lo, hi)


def pctl(xs, p: float) -> float:
    """Percentil p (0-100) con interpolación lineal."""
    s = sorted(float(x) for x in xs)
    if not s:
        return float("nan")
    k = (len(s) - 1) * p / 100.0
    f, c = math.floor(k), math.ceil(k)
    return s[int(k)] if f == c else s[f] + (s[c] - s[f]) * (k - f)


def summ(xs, seed: int = 0) -> dict:
    xs = [float(x) for x in xs if x is not None and not (isinstance(x, float) and math.isnan(x))]
    if not xs:
        return {"n": 0, "media": None, "sd": None, "min": None, "p50": None, "p90": None, "p95": None, "max": None, "ic95": None}
    lo, hi = bootstrap_ci(xs, seed=seed)
    return {"n": len(xs), "media": mean(xs), "sd": statistics.stdev(xs) if len(xs) > 1 else 0.0, "min": min(xs), "p50": pctl(xs, 50),
            "p90": pctl(xs, 90), "p95": pctl(xs, 95), "max": max(xs), "ic95": [lo, hi]}


def _f(v, nd=2):
    if v is None:
        return "—"
    if isinstance(v, float):
        return "—" if math.isnan(v) else (f"{v:.{nd}f}" if abs(v) < 1000 else f"{v:.0f}")
    return str(v)


# ── entorno ─────────────────────────────────────────────────────────────────────────────────────────────────────────────────
def _sh(cmd: list[str], timeout: float = 5.0) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False).stdout.strip()
    except Exception:                                    # noqa: BLE001
        return ""


def ram_gb() -> float | None:
    try:
        if sys.platform == "darwin":
            return round(int(_sh(["sysctl", "-n", "hw.memsize"])) / 2**30, 1)
        with open("/proc/meminfo") as f:
            for ln in f:
                if ln.startswith("MemTotal"):
                    return round(int(ln.split()[1]) / 2**20, 1)
    except Exception:                                    # noqa: BLE001
        pass
    return None


def cpu_name() -> str:
    if sys.platform == "darwin":
        return _sh(["sysctl", "-n", "machdep.cpu.brand_string"]) or platform.processor()
    try:
        with open("/proc/cpuinfo") as f:
            for ln in f:
                if ln.startswith("model name"):
                    return ln.split(":", 1)[1].strip()
    except Exception:                                    # noqa: BLE001
        pass
    return platform.processor() or platform.machine()


def git_sha() -> str:
    return _sh(["git", "-C", str(ROOT), "rev-parse", "--short", "HEAD"]) or "desconocido"


def parse_version(v: str) -> tuple[int, int, int]:
    import re
    m = re.match(r"v?(\d+)\.(\d+)\.(\d+)", str(v or ""))
    return tuple(int(x) for x in m.groups()) if m else (0, 0, 0)     # type: ignore[return-value]


# ── cliente Ollama ──────────────────────────────────────────────────────────────────────────────────────────────────────────
class OllamaError(Exception):
    def __init__(self, msg: str, status: int | None = None):
        super().__init__(msg)
        self.status = status


class Ollama:
    """Cliente mínimo (urllib). `chat()` no lanza: devuelve {'error': ...} para que un fallo sea un caso, no una caída."""

    def __init__(self, base: str = DEFAULT_BASE, timeout: float = 300.0):
        self.base, self.timeout = base.rstrip("/"), float(timeout)
        # Modelos con `thinking` (gemma4, qwen3, ...) gastan num_predict en pensar y devuelven content="" o JSON cortado: eso era un falso rojo del kit
        # (visión, format, structured_out, tool_calling). Por defecto se envía think=false si el modelo lo declara y el módulo no fija `think`.
        self.auto_think = True

    def _req(self, method: str, path: str, body: dict | None = None, timeout: float | None = None):
        data = json.dumps(body).encode() if body is not None else None
        rq = urllib.request.Request(self.base + path, data=data, method=method, headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(rq, timeout=timeout or self.timeout) as r:
                return json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            raise OllamaError(f"HTTP {e.code}: {e.read()[:300].decode('utf-8', 'replace')}", e.code) from None
        except (urllib.error.URLError, OSError, TimeoutError, ValueError) as e:
            raise OllamaError(f"{type(e).__name__}: {e}") from None

    def version(self) -> str:
        return str(self._req("GET", "/api/version", timeout=5).get("version") or "")

    def tags(self) -> list[dict]:
        return list(self._req("GET", "/api/tags", timeout=10).get("models") or [])

    def show(self, model: str) -> dict:
        return self._req("POST", "/api/show", {"model": model}, timeout=30)

    def ps(self) -> list[dict]:
        try:
            return list(self._req("GET", "/api/ps", timeout=5).get("models") or [])
        except OllamaError:
            return []

    def embed(self, model: str, texts: list[str]) -> list[list[float]]:
        return self._req("POST", "/api/embed", {"model": model, "input": texts}).get("embeddings") or []

    def unload(self, model: str) -> bool:
        try:
            self._req("POST", "/api/generate", {"model": model, "keep_alive": 0}, timeout=30)
            return True
        except OllamaError:
            return False

    def chat(self, model, messages, tools=None, format=None, options=None, stream=False, think=None, logprobs=None,
             top_logprobs=None, keep_alive=None, timeout: float | None = None) -> dict:
        body: dict = {"model": model, "messages": messages, "stream": bool(stream)}
        if tools:
            body["tools"] = tools
        if format is not None:
            body["format"] = format
        if options:
            body["options"] = options
        if think is None and self.auto_think and "thinking" in (model_caps(self, model) or ()):
            think = False
        if think is not None:
            body["think"] = think
        if logprobs:
            body["logprobs"] = True
            if top_logprobs:
                body["top_logprobs"] = int(top_logprobs)
        if keep_alive is not None:
            body["keep_alive"] = keep_alive
        out: dict = {"model": model, "content": "", "thinking": "", "tool_calls": [], "logprobs": None, "error": None, "wall_ms": None,
                     "ttft_ms": None, "load_ms": None, "prompt_eval_count": None, "eval_count": None, "prompt_tps": None,
                     "gen_tps": None, "chunks": 0, "final": {}}
        t0 = time.perf_counter()
        rq = urllib.request.Request(self.base + "/api/chat", data=json.dumps(body).encode(), method="POST",
                                    headers={"Content-Type": "application/json"})
        lps: list = []
        try:
            with urllib.request.urlopen(rq, timeout=timeout or self.timeout) as r:
                if not stream:
                    self._fold(json.loads(r.read() or b"{}"), out, lps)
                else:
                    for line in r:
                        if not line.strip():
                            continue
                        d = json.loads(line)
                        if d.get("error"):
                            out["error"] = str(d["error"])[:300]
                            break
                        if self._fold(d, out, lps) and out["ttft_ms"] is None:
                            out["ttft_ms"] = (time.perf_counter() - t0) * 1000
        except urllib.error.HTTPError as e:
            out["error"] = f"HTTP {e.code}: {e.read()[:300].decode('utf-8', 'replace')}"
        except (urllib.error.URLError, OSError, TimeoutError, ValueError) as e:
            out["error"] = f"{type(e).__name__}: {e}"
        out["wall_ms"] = (time.perf_counter() - t0) * 1000
        out["logprobs"] = lps or None
        f = out["final"]
        if f.get("load_duration") is not None:
            out["load_ms"] = f["load_duration"] / 1e6
        pec, pd = f.get("prompt_eval_count"), f.get("prompt_eval_duration")
        out["prompt_eval_count"], out["eval_count"] = pec, f.get("eval_count")
        if pec and pd:
            out["prompt_tps"] = pec / (pd / 1e9)
        ec, ed = f.get("eval_count"), f.get("eval_duration")
        if ec and ed:
            out["gen_tps"] = ec / (ed / 1e9)
        return out

    @staticmethod
    def _fold(d: dict, out: dict, lps: list) -> bool:
        m = d.get("message") if isinstance(d.get("message"), dict) else {}
        got = False
        if m.get("content"):
            out["content"] += str(m["content"])
            got = True
        if m.get("thinking"):
            out["thinking"] += str(m["thinking"])
            got = True
        for tc in m.get("tool_calls") or []:
            fn = (tc or {}).get("function") or {}
            a = fn.get("arguments")
            if isinstance(a, str):
                try:
                    a = json.loads(a)
                except ValueError:
                    pass
            out["tool_calls"].append({"name": fn.get("name"), "arguments": a if a is not None else {}})
            got = True
        for src in (d.get("logprobs"), m.get("logprobs")):
            if isinstance(src, list):
                lps.extend(src)
        out["chunks"] += 1
        if d.get("done"):
            out["final"] = {k: v for k, v in d.items() if k not in ("message", "logprobs", "context")}
        return got


# ── servidor falso ──────────────────────────────────────────────────────────────────────────────────────────────────────────
def start_fake(**kw):
    """(base_url, stop). Servidor falso del repo (tests/ad4_fake_backend.Fake) con un modelo algo más listo (scripts/real/rt_fake.py)."""
    from scripts.real.rt_fake import SmartFake
    f = SmartFake(**kw).start()
    return f.url, f.stop


# ── argumentos comunes ──────────────────────────────────────────────────────────────────────────────────────────────────────
def add_common_args(p) -> None:
    p.add_argument("--out", default=None, help="carpeta de resultados (def.: test-results/real/<fecha>)")
    p.add_argument("--models", default=None, help="modelos separados por comas (def.: los instalados)")
    p.add_argument("--fake", action="store_true", help="usa el servidor falso del repo (sin Ollama)")
    p.add_argument("--n", type=int, default=None, help="repeticiones por caso (def. según perfil)")
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--base-url", default=DEFAULT_BASE)
    p.add_argument("--timeout", type=float, default=300.0, help="segundos por petición")
    p.add_argument("--profile", choices=["quick", "full"], default="quick")


class Omitido(Exception):
    """El módulo no puede medir nada con lo que hay (p. ej. <2 modelos): se registra como OMITIDO, no como fallo ni excepción."""


_NO_TOOLS = ("does not support tools", "no soporta herramientas", "does not support function")
_CAPS: dict = {}
_TOOLS: dict = {}


def no_tools_error(msg) -> bool:
    """True si el error de Ollama dice que el modelo no admite herramientas (HTTP 400 `... does not support tools`)."""
    m = str(msg or "").lower()
    return any(k in m for k in _NO_TOOLS)


def model_caps(client: Ollama, model: str) -> set | None:
    """capabilities de /api/show (None si Ollama no las informa)."""
    key = (client.base, model)
    if key not in _CAPS:
        try:
            c = client.show(model).get("capabilities")
            _CAPS[key] = set(c) if isinstance(c, list) else None
        except OllamaError:
            _CAPS[key] = None
    return _CAPS[key]


def is_embedding(client: Ollama, model: str) -> bool:
    caps = model_caps(client, model)
    if caps is not None:
        return "embedding" in caps and "completion" not in caps
    return any(k in model.lower() for k in ("embed", "bge-", "bge:", "nomic", "minilm"))


def supports_tools(client: Ollama, model: str) -> tuple[bool, str]:
    """(admite, motivo). Primero `capabilities`; si dicen que sí (o no hay), SONDEA con una petición mínima con una herramienta de relleno,
    porque lo declarado puede mentir y un 400 `does not support tools` en mitad de un módulo se leía como fallo del producto."""
    key = (client.base, model)
    if key in _TOOLS:
        return _TOOLS[key]
    caps = model_caps(client, model)
    if caps is not None and "tools" not in caps:
        res = (False, "capabilities no incluye `tools`")
    else:
        dummy = [{"type": "function", "function": {"name": "sondeo", "description": "sondeo", "parameters": {"type": "object", "properties": {}}}}]
        r = client.chat(model, [{"role": "user", "content": "hola"}], tools=dummy, options={"num_predict": 1, "temperature": 0}, timeout=180)
        res = (False, "Ollama responde `does not support tools`") if no_tools_error(r.get("error")) else (True, "")
    _TOOLS[key] = res
    return res


def split_tools(client: Ollama, models: list[str]) -> tuple[list[str], dict[str, str]]:
    con, sin = [], {}
    for m in models:
        ok, why = supports_tools(client, m)
        (con.append(m) if ok else sin.__setitem__(m, why))
    return con, sin


def resolve_models(args, client: Ollama, *, skip_embed: bool = True) -> list[str]:
    """Modelos a probar. Excluye SIEMPRE los de embeddings (también si van en --models: no sirven para chat) y avisa."""
    names = ([m.strip() for m in args.models.split(",") if m.strip()] if args.models
             else [m.get("name") for m in client.tags() if m.get("name")])
    if skip_embed:
        emb = [n for n in names if is_embedding(client, n)]
        if emb and args.models:
            print(f"[aviso] se ignoran modelos de embeddings en --models: {', '.join(emb)}", file=sys.stderr)
        names = [n for n in names if n not in emb]
    return names


class Env:
    """Entorno resuelto de un módulo: cliente, URL, parada del falso."""

    def __init__(self, args):
        self.args, self.stop = args, (lambda: None)
        if args.fake:
            self.base, self.stop = start_fake()
        else:
            self.base = args.base_url
        self.client = Ollama(self.base, args.timeout)

    def models(self) -> list[str]:
        if self.args.fake and not self.args.models:
            return ["m1"]
        return resolve_models(self.args, self.client)

    def close(self):
        self.stop()


# ── ejecución y resultados ──────────────────────────────────────────────────────────────────────────────────────────────────
def default_out() -> Path:
    return ROOT / "test-results" / "real" / datetime.now().strftime("%Y%m%d-%H%M%S")


class Run:
    """Context manager de un módulo. Escribe <out>/<name>.jsonl (1 línea por caso, con el texto crudo), <name>.summary.json y <name>.md."""

    def __init__(self, name: str, out_dir=None, fake: bool = False, seed: int = 0):
        self.name, self.fake, self.seed = name, fake, seed
        self.out = Path(out_dir) if out_dir else default_out()
        self.out.mkdir(parents=True, exist_ok=True)
        self.cases: list[dict] = []
        self.findings: list[tuple[str, str]] = []
        self.summary_data: dict = {}
        self.meta_data: dict = {}
        self.sections: list[tuple[str, str]] = []           # (título, markdown) extra para el .md
        self._lock = threading.Lock()
        self._t0 = time.time()
        self.rng = random.Random(seed)
        self._fh = None

    @property
    def jsonl_path(self) -> Path:
        return self.out / f"{self.name}.jsonl"

    def __enter__(self):
        self._fh = open(self.jsonl_path, "w", encoding="utf-8")
        return self

    def meta(self, client: Ollama | None = None, **extra) -> dict:
        m = {"fecha": datetime.now().isoformat(timespec="seconds"), "so": f"{platform.system()} {platform.release()} {platform.machine()}",
             "cpu": cpu_name(), "ram_gb": ram_gb(), "python": platform.python_version(), "git_sha": git_sha(), "semilla": self.seed,
             "fake": self.fake, "ollama_version": None, "modelos": []}
        if client is not None:
            try:
                m["ollama_version"] = client.version()
                m["modelos"] = [{"name": t.get("name"), "digest": (t.get("digest") or "")[:12], "size_gb": round((t.get("size") or 0) / 2**30, 2),
                                 "quant": (t.get("details") or {}).get("quantization_level"), "family": (t.get("details") or {}).get("family"),
                                 "params": (t.get("details") or {}).get("parameter_size")} for t in client.tags()]
            except OllamaError as e:
                m["ollama_error"] = str(e)[:200]
        m.update(extra)
        self.meta_data = m
        return m

    def case(self, case_id, *, ok=None, metrics=None, detail=None, raw=None, tags=None) -> dict:
        rec = {"case_id": str(case_id), "ok": ok, "metrics": metrics or {}, "detail": detail, "raw": raw, "tags": tags or {},
               "t": round(time.time() - self._t0, 3)}
        with self._lock:
            self.cases.append(rec)
            if self._fh:
                self._fh.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
                self._fh.flush()
        return rec

    def summary(self, d: dict) -> None:
        self.summary_data.update(d)

    def finding(self, severity: str, text: str) -> None:
        """severity: 'alarma' | 'aviso' | 'info'."""
        self.findings.append((severity, text))

    def section(self, title: str, md: str) -> None:
        self.sections.append((title, md))

    # agregación
    def _groups(self) -> dict[str, list[dict]]:
        g: dict[str, list[dict]] = {}
        for c in self.cases:
            t = c["tags"]
            key = t.get("group") if isinstance(t, dict) else (t[0] if t else None)
            g.setdefault(str(key or "todos"), []).append(c)
        return g

    def aggregate(self) -> dict:
        out = {}
        for gname, cs in self._groups().items():
            oks = [c["ok"] for c in cs if c["ok"] is not None]
            k = sum(1 for o in oks if o)
            metrics: dict[str, list[float]] = {}
            for c in cs:
                for mk, mv in c["metrics"].items():
                    if isinstance(mv, (int, float)) and not isinstance(mv, bool):
                        metrics.setdefault(mk, []).append(float(mv))
            out[gname] = {"casos": len(cs), "ok": k, "evaluados": len(oks), "tasa_ok": (k / len(oks)) if oks else None,
                          "wilson95": list(wilson(k, len(oks))) if oks else None,
                          "metricas": {mk: summ(v, self.seed) for mk, v in metrics.items()}}
        return out

    def __exit__(self, et, ev, tb):
        if et is not None:
            self.finding("alarma", f"el módulo terminó con excepción: {et.__name__}: {str(ev)[:200]}")
        if self._fh:
            self._fh.close()
        agg = self.aggregate()
        fails = [c for c in self.cases if c["ok"] is False]
        data = {"module": self.name, "meta": self.meta_data, "duracion_s": round(time.time() - self._t0, 1), "casos": len(self.cases),
                "fallos": len(fails), "agregado": agg, "hallazgos": [{"nivel": s, "texto": t} for s, t in self.findings], **self.summary_data}
        (self.out / f"{self.name}.summary.json").write_text(json.dumps(data, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        (self.out / f"{self.name}.md").write_text(self._md(agg, fails, data), encoding="utf-8")
        return False

    def _md(self, agg: dict, fails: list[dict], data: dict) -> str:
        m = self.meta_data
        L = [f"# {self.name}", "",
             f"- Fecha: {m.get('fecha', '—')} · Duración: {data['duracion_s']} s · Casos: {len(self.cases)} · Fallos: {len(fails)}"
             + (" · **MODO FAKE (no son datos reales)**" if self.fake else ""),
             f"- Equipo: {m.get('so', '—')} · {m.get('cpu', '—')} · RAM {m.get('ram_gb', '—')} GB · Ollama {m.get('ollama_version') or '—'} · git {m.get('git_sha', '—')} · semilla {m.get('semilla')}"]
        if m.get("modelos"):
            L.append("- Modelos: " + ", ".join(f"{x['name']} ({x.get('quant') or '?'}, {x.get('size_gb')} GB, {x.get('digest')})" for x in m["modelos"]))
        L += ["", "## Resultados", ""]
        for gname, a in agg.items():
            L.append(f"### {gname}")
            if a["tasa_ok"] is not None:
                lo, hi = a["wilson95"]
                L.append(f"Éxito: **{a['ok']}/{a['evaluados']}** = {a['tasa_ok']*100:.1f} % (IC95 Wilson {lo*100:.1f}–{hi*100:.1f} %) · casos {a['casos']}")
            else:
                L.append(f"Casos: {a['casos']}")
            if a["metricas"]:
                L += ["", "| métrica | n | media | sd | p50 | p90 | p95 | min | max | IC95 media |", "|---|---|---|---|---|---|---|---|---|---|"]
                for mk, s in sorted(a["metricas"].items()):
                    ic = f"{_f(s['ic95'][0])}–{_f(s['ic95'][1])}" if s["ic95"] else "—"
                    L.append(f"| {mk} | {s['n']} | {_f(s['media'])} | {_f(s['sd'])} | {_f(s['p50'])} | {_f(s['p90'])} | {_f(s['p95'])} | {_f(s['min'])} | {_f(s['max'])} | {ic} |")
            L.append("")
        for title, md in self.sections:
            L += [f"## {title}", "", md, ""]
        L += ["## Fallos", ""]
        if fails:
            L += ["| caso | detalle |", "|---|---|"]
            for c in fails[:40]:
                L.append(f"| {c['case_id']} | {str(c['detail'] or '')[:160].replace('|', '/').replace(chr(10), ' ')} |")
            if len(fails) > 40:
                L.append(f"\n… y {len(fails) - 40} más (ver `{self.name}.jsonl`).")
        else:
            L.append("Sin fallos de caso.")
        L += ["", "## Hallazgos y qué mejorar", ""]
        if self.findings:
            icon = {"alarma": "ALARMA", "aviso": "AVISO", "info": "INFO"}
            L += [f"- **{icon.get(s, s)}** — {t}" for s, t in self.findings]
        else:
            L.append("- Sin alarmas con las reglas actuales.")
        L += ["", f"Texto crudo completo de cada caso en `{self.name}.jsonl` (campo `raw`) para reanalizar sin volver a ejecutar.", ""]
        return "\n".join(L)


def module_main(mod: dict, run_fn, argv=None, extra_args=None) -> int:
    """Plantilla de main(): parsea, crea Env y Run, llama run_fn(run, env, args, models) y devuelve 0/1/2."""
    import argparse
    p = argparse.ArgumentParser(prog=f"python -m scripts.real.{mod['name']}", description=mod.get("help"))
    add_common_args(p)
    if extra_args:
        extra_args(p)
    args = p.parse_args(argv)
    env = Env(args)
    try:
        try:
            ver = env.client.version()
        except OllamaError as e:
            print(f"[{mod['name']}] ERROR de entorno: no hay Ollama en {env.base} ({e}). Arráncalo (`ollama serve`) o usa --fake.", file=sys.stderr)
            return 2
        if not args.fake and parse_version(ver) < (0, 1, 0):
            print(f"[{mod['name']}] versión de Ollama ilegible: {ver!r}", file=sys.stderr)
            return 2
        try:
            models = env.models()
        except OllamaError as e:
            print(f"[{mod['name']}] ERROR de entorno: {e}", file=sys.stderr)
            return 2
        if not models:
            print(f"[{mod['name']}] ERROR de entorno: no hay modelos instalados (ollama pull ...). Ejecuta env_check.", file=sys.stderr)
            return 2
        with Run(mod["name"], args.out, fake=args.fake, seed=args.seed) as run:
            sin_tools: dict[str, str] = {}
            if mod.get("needs_tools"):
                models, sin_tools = split_tools(env.client, models)
            run.meta(env.client, perfil=args.profile, modelos_probados=models, modelos_sin_tools=sorted(sin_tools))
            for m_, why in sin_tools.items():
                run.case(f"{m_}.omitido_sin_tools", ok=None, detail=f"OMITIDO: modelo sin tools ({why}); no cuenta como fallo", tags={"group": "omitidos", "model": m_})
                print(f"[{mod['name']}] aviso: {m_} no admite herramientas → omitido", file=sys.stderr)
            if models:
                try:
                    run_fn(run, env, args, models)
                except Omitido as e:
                    run.case(f"{mod['name']}.omitido", ok=None, detail=f"OMITIDO: {e}", tags={"group": "omitidos"})
                    run.finding("aviso", f"módulo omitido: {e}")
            else:
                run.finding("aviso", "módulo omitido: ningún modelo admite herramientas" if sin_tools else "módulo omitido: sin modelos")
        n_fail = sum(1 for c in run.cases if c["ok"] is False)
        print(f"[{mod['name']}] {len(run.cases)} casos, {n_fail} fallos → {run.out / (mod['name'] + '.md')}")
        return 1 if n_fail else 0
    finally:
        env.close()
