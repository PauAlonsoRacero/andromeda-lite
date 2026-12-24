"""MOD-03 · banco reproducible de rendimiento de inferencia con Ollama.

Mide, por modelo × contexto × longitud de prompt (y la configuración del SERVIDOR declarada: caché KV, Flash Attention): tiempo al primer
token, tokens/s de generación y de lectura del prompt, tiempo de carga y memoria (VRAM que reporta Ollama). Temperatura 0 y semilla fija; cada
punto se repite y se guarda la mediana junto con los ensayos, la fecha y el hardware. Un resultado vale SOLO para ese modelo y ese equipo.

Las variables del servidor (OLLAMA_FLASH_ATTENTION, OLLAMA_KV_CACHE_TYPE) no se pueden cambiar en un Ollama que ya corre: el banco mide el que
haya y toma la configuración que le DECLARAS (`--server-config`), o lanza su propio `ollama serve` en otro puerto con `--spawn --consent-spawn`.
Nunca toca el Ollama de la persona.

    python -m eval.inference_bench --model qwen3:8b --ctx 4096,8192 --reps 3 --server-config flash_attention=1,kv_cache_type=f16
    (el modo simulado de las pruebas usa un servidor falso y se guarda como inference-sim-*: NO es una medición)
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
import time
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ / "backend"))
RESULTS = RAIZ / "eval" / "results"
SEED = 42
PROMPTS = {"short": "Responde en una frase: ¿qué es una caché KV?",
           "long": "Resume el siguiente texto en tres frases. " + ("La caché de atención guarda claves y valores de los tokens ya procesados para no recalcularlos. " * 60)}
NOTE_SIM = "Servidor simulado: prueba el banco, NO es una medición de ningún modelo."
NOTE_REAL = "Medición real: vale solo para este modelo, esta configuración de servidor y este equipo; no se generaliza."


def build_matrix(models, ctxs, prompts=("short", "long")) -> list[dict]:
    return [{"model": m, "num_ctx": int(c), "prompt": p} for m in models for c in ctxs for p in prompts]


def hardware() -> dict:
    """Datos del equipo (sin nombres de usuario ni rutas). `hw_id` identifica el equipo para no comparar equipos distintos."""
    info = {"os": platform.system(), "machine": platform.machine(), "cpu_count": os.cpu_count()}
    try:
        import psutil
        info["ram_gb"] = round(psutil.virtual_memory().total / 2**30, 1)
    except Exception:                                   # noqa: BLE001
        info["ram_gb"] = None
    try:
        from app.hardware.detector import HardwareDetector
        h = HardwareDetector().detect()
        info["acceleration"] = getattr(h, "acceleration", None)
        info["vram_gb"] = getattr(h, "vram_gb", None)
        info["gpu"] = getattr(h, "gpu_name", None) or getattr(h, "gpu", None)
        info["cpu"] = getattr(h, "cpu_model", None)            # MOD-03: para casar la medición con el equipo (models.calibration.hw_key); no entra en hw_id
    except Exception:                                   # noqa: BLE001 — sin detector el banco sigue
        pass
    clave = json.dumps({k: info.get(k) for k in ("os", "machine", "cpu_count", "ram_gb", "acceleration", "vram_gb", "gpu")}, sort_keys=True, default=str)
    info["hw_id"] = hashlib.sha256(clave.encode()).hexdigest()[:12]
    return info


def _ps(base: str, model: str) -> dict:
    import httpx
    try:
        for m in httpx.get(f"{base}/api/ps", timeout=10).json().get("models", []):
            if m.get("name") == model or m.get("model") == model:
                return m
    except Exception:                                   # noqa: BLE001
        pass
    return {}


def run_trial(base: str, cfg: dict, keep_alive: str = "5m", num_predict: int = 64) -> dict:
    import httpx
    body = {"model": cfg["model"], "prompt": PROMPTS.get(cfg["prompt"], cfg["prompt"]), "stream": True, "keep_alive": keep_alive,
            "options": {"num_ctx": cfg["num_ctx"], "temperature": 0, "seed": SEED, "num_predict": num_predict}}
    t0, first, final = time.perf_counter(), None, {}
    with httpx.stream("POST", f"{base}/api/generate", json=body, timeout=600) as r:
        r.raise_for_status()
        for line in r.iter_lines():
            if not line.strip():
                continue
            d = json.loads(line)
            if first is None and d.get("response"):
                first = time.perf_counter()
            if d.get("done"):
                final = d
    rate = lambda n, ns: round(n / (ns / 1e9), 3) if n and ns else None   # noqa: E731
    ps = _ps(base, cfg["model"])
    return {"ttft_ms": round(((first or time.perf_counter()) - t0) * 1000, 2), "tokens_per_s": rate(final.get("eval_count"), final.get("eval_duration")),
            "prompt_tokens_per_s": rate(final.get("prompt_eval_count"), final.get("prompt_eval_duration")),
            "load_ms": round(final.get("load_duration", 0) / 1e6, 2), "total_ms": round((time.perf_counter() - t0) * 1000, 2),
            "vram_bytes": ps.get("size_vram"), "size_bytes": ps.get("size")}


def _median(trials: list[dict]) -> dict:
    out = {}
    for k in ("ttft_ms", "tokens_per_s", "prompt_tokens_per_s", "load_ms", "total_ms", "vram_bytes"):
        vs = [t[k] for t in trials if t.get(k) is not None]
        out[k] = round(statistics.median(vs), 3) if vs else None
    return out


def run_bench(base: str, matrix: list[dict], reps: int = 3, server_config: dict | None = None, source: str = "real", keep_alive: str = "5m") -> dict:
    res = []
    for cfg in matrix:
        trials = [run_trial(base, cfg, keep_alive) for _ in range(max(1, reps))]
        res.append({**cfg, "trials": trials, "median": _median(trials)})
    return {"source": source, "date": time.strftime("%Y-%m-%d %H:%M"), "hardware": hardware(), "server_config": server_config or {},
            "keep_alive": keep_alive, "reps": reps, "seed": SEED, "note": NOTE_SIM if source == "simulated" else NOTE_REAL, "results": res}


def save(rep: dict, outdir: Path = RESULTS) -> Path:
    if rep["source"] not in ("simulated", "real"):
        raise ValueError("source debe ser simulated o real")
    outdir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    modelos = sorted({r["model"] for r in rep["results"]})
    nombre = f"inference-sim-{stamp}.json" if rep["source"] == "simulated" else f"inference-live-{re.sub(r'[^A-Za-z0-9.-]', '_', modelos[0] if modelos else 'modelo')}-{stamp}.json"
    p = outdir / nombre
    p.write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    return p


def spawn_env(server_config: dict) -> dict[str, str]:
    """Variables de entorno de un Ollama PROPIO del banco a partir de la configuración declarada."""
    m = {"flash_attention": "OLLAMA_FLASH_ATTENTION", "kv_cache_type": "OLLAMA_KV_CACHE_TYPE"}
    return {m[k]: str(v) for k, v in server_config.items() if k in m}


def spawn_ollama(env: dict[str, str], port: int, consent: bool = False) -> subprocess.Popen:
    """Lanza un `ollama serve` aparte (otro puerto, mismo directorio de modelos). Exige consentimiento explícito."""
    if not consent:
        raise PermissionError("lanzar un Ollama propio del banco requiere --consent-spawn; el Ollama de la persona no se toca")
    e = {**os.environ, **env, "OLLAMA_HOST": f"127.0.0.1:{port}"}
    return subprocess.Popen(["ollama", "serve"], env=e, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)   # noqa: S603,S607


def _kv(s: str) -> dict:
    return dict(p.split("=", 1) for p in s.split(",") if "=" in p)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--model", required=True, action="append")
    ap.add_argument("--ctx", default="4096")
    ap.add_argument("--reps", type=int, default=3)
    ap.add_argument("--ollama", default="http://127.0.0.1:11434")
    ap.add_argument("--server-config", default="", help="lo que SABES del servidor: flash_attention=1,kv_cache_type=f16")
    ap.add_argument("--spawn", action="store_true")
    ap.add_argument("--consent-spawn", action="store_true")
    a = ap.parse_args(argv)
    cfg = _kv(a.server_config)
    proc, base = None, a.ollama
    try:
        if a.spawn:
            proc = spawn_ollama(spawn_env(cfg), 11999, consent=a.consent_spawn)
            base = "http://127.0.0.1:11999"
            time.sleep(3)
        rep = run_bench(base, build_matrix(a.model, [int(x) for x in a.ctx.split(",")]), reps=a.reps, server_config=cfg)
    finally:
        if proc:
            proc.terminate()
    print(save(rep))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
