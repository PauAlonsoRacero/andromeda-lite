"""core/cache_penalty.py — CC-24: penalización de caché al cambiar de modelo a mitad de tarea (estimarla ANTES, medirla DESPUÉS).

Ollama guarda la caché KV por modelo/ejecutor: al cambiar de modelo el prompt entero (sistema + herramientas + historial) se vuelve a
evaluar desde cero y, si el destino no está cargado, además hay una carga de pesos. Aquí NO se inventan velocidades: el tiempo se estima
con lo que `ContextMeter` ya midió del modelo DESTINO (tokens/s de evaluación del prompt y `load_ms` de cargas en frío). Sin muestras
suficientes se devuelven solo los tokens a reprocesar y `seconds=None` (basis «unmeasured»), nunca una cifra de relleno.

Medida: tras el primer turno con el modelo nuevo, `measure()` calcula la penalización real (tiempo de evaluación del prompt + carga) y
`compare()` la contrasta con el aviso; `within` indica si el aviso acertó dentro de la tolerancia (TOLERANCE).

Límites sin verificar en un Ollama real: `prompt_eval_count` puede incluir tokens reutilizados de la caché (Ollama no lo distingue en todas
las versiones); por eso la medida usa DURACIONES (prompt_eval_ms + load_ms), no recuentos.
"""
from __future__ import annotations

import json
import os
import statistics
import time
from pathlib import Path

MIN_SAMPLE_TOKENS = 200            # por debajo, prompt_eval_ms es ruido de plantilla
MIN_SAMPLES = 3                    # muestras mínimas del modelo destino para dar segundos
COLD_LOAD_MS = 1000                # load_ms por encima de esto = carga en frío (igual que meter.Usage.reloaded)
TOLERANCE = 0.35                   # el aviso «coincide» si dista ≤ 35 % de lo medido (umbral propuesto, calibrar con modelos reales)
MIN_NOTIFY_SECONDS = 1.0           # por debajo no se molesta a la persona
MAX_LOG = 200


def _speeds(samples: list[dict]) -> tuple[float | None, float | None, int]:
    """(tokens/s de evaluación del prompt, load_ms típico de cargas en frío, nº de muestras válidas) del modelo destino."""
    tps = [s["prompt_eval_count"] / (s["prompt_eval_ms"] / 1000.0) for s in samples
           if (s.get("prompt_eval_count") or 0) >= MIN_SAMPLE_TOKENS and (s.get("prompt_eval_ms") or 0) > 0 and not s.get("truncated")]
    cold = [s["load_ms"] for s in samples if (s.get("load_ms") or 0) >= COLD_LOAD_MS]
    return (statistics.median(tps) if len(tps) >= MIN_SAMPLES else None,
            statistics.median(cold) if cold else None, len(tps))


def estimate_switch(prompt_tokens: int, *, from_model: str, to_model: str, target_samples: list[dict] | None = None,
                    target_loaded: bool | None = None) -> dict:
    """Aviso previo al cambio. `target_loaded`: ¿el destino ya está en memoria (/api/ps)? None = se desconoce."""
    pt = max(0, int(prompt_tokens or 0))
    if not to_model or from_model == to_model or pt == 0:
        return {"applies": False, "reprocess_tokens": 0, "seconds": None, "load_seconds": None, "basis": "none", "samples": 0}
    tps, cold_ms, n = _speeds(target_samples or [])
    prefill_s = (pt / tps) if tps else None
    load_s = None
    if target_loaded is False:
        load_s = (cold_ms / 1000.0) if cold_ms is not None else None
    secs = None if prefill_s is None else round(prefill_s + (load_s or 0.0), 1)
    return {"applies": True, "from": from_model, "to": to_model, "reprocess_tokens": pt, "prefill_tps": round(tps, 1) if tps else None,
            "prefill_seconds": None if prefill_s is None else round(prefill_s, 1), "load_seconds": None if load_s is None else round(load_s, 1),
            "load_unknown": target_loaded is None or (target_loaded is False and load_s is None),
            "seconds": secs, "basis": "measured" if tps else "unmeasured", "samples": n,
            "notify": bool(secs is None or secs >= MIN_NOTIFY_SECONDS)}


def measure(first_turn: dict) -> dict:
    """Penalización REAL a partir del primer turno tras el cambio (uso del meter: prompt_eval_ms, load_ms, prompt_eval_count)."""
    pe = float(first_turn.get("prompt_eval_ms") or 0) / 1000.0
    ld = float(first_turn.get("load_ms") or 0) / 1000.0
    return {"seconds": round(pe + ld, 1), "prefill_seconds": round(pe, 1), "load_seconds": round(ld, 1),
            "reprocess_tokens": int(first_turn.get("prompt_eval_count") or 0)}


def compare(estimate: dict, measured: dict, tolerance: float = TOLERANCE) -> dict:
    """¿Coincide el aviso con lo medido? Sin segundos estimados no hay comparación (within=None), no un «sí» por defecto."""
    est, real = estimate.get("seconds"), measured.get("seconds")
    if est is None or not real:
        return {"within": None, "error": None, "estimated": est, "measured": real}
    err = abs(est - real) / real
    return {"within": err <= tolerance, "error": round(err, 3), "estimated": est, "measured": real}


# ── registro local (solo cifras; sin contenido) ─────────────────────────────
def _log_path(data_dir: Path) -> Path:
    return Path(data_dir) / "cache_penalty.jsonl"


def record(data_dir: Path, estimate: dict, measured: dict) -> dict:
    row = {"ts": round(time.time()), "from": estimate.get("from"), "to": estimate.get("to"), "estimate": estimate, "measured": measured,
           "compare": compare(estimate, measured)}
    p = _log_path(data_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    lines = []
    try:
        lines = p.read_text(encoding="utf-8").splitlines()[-(MAX_LOG - 1):]
    except OSError:
        pass
    lines.append(json.dumps(row, ensure_ascii=False))
    tmp = p.with_suffix(".tmp")
    tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.replace(tmp, p)
    return row


def history(data_dir: Path, limit: int = 20) -> list[dict]:
    try:
        rows = [json.loads(ln) for ln in _log_path(data_dir).read_text(encoding="utf-8").splitlines() if ln.strip()]
    except (OSError, ValueError):
        return []
    return rows[-limit:]
