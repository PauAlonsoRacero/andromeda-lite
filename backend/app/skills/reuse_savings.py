"""skills/reuse_savings.py — NEW-28: medir el ahorro REAL de la reutilización (skills y workflows).

Aprender no es gratis: proponer, validar (evaluar) y reflexionar también consumen. Este libro de cuentas registra, por TAREA, el coste
de cada fase y lo compara con las ejecuciones sin aprendizaje (las planificaciones completas que salen de las trazas).

`<datos>/reuse_ledger.jsonl`, una línea por (sujeto, tarea, modo, fase):
  subject   "workflow:<id>" | "skill:<id>"
  mode      baseline (sin aprendizaje) | reuse (con el workflow/skill)
  phase     execute | reflect | evaluate | learn
  tokens, ms, energy_wh  → número o null, cada uno con su etiqueta: measured | estimated | unknown
Solo se apuntan cifras medidas en ESTE equipo (origin = local); no hay forma de importar cifras de terceros. La energía queda
«unknown» mientras no haya un medidor real: no se deduce de los vatios nominales.

Informe (reproducible: mismo libro → mismo informe, con la huella del libro): coste medio por tarea con y sin aprendizaje, ahorro por
uso, coste de aprender, ahorro neto con los usos reales y usos necesarios para amortizar. Ahorro por uso ≤ 0 → «no promover».
"""
from __future__ import annotations

import hashlib
import json
import math
import time
from pathlib import Path

from app.platform_support import fsutil

MODES = ("baseline", "reuse")
PHASES = ("execute", "reflect", "evaluate", "learn")
QUALITIES = ("measured", "estimated", "unknown")
METRICS = ("tokens", "ms", "energy_wh")
CHARS_PER_TOKEN = 3.2                      # mismo punto de partida que core/budget (prosa): solo para ESTIMAR, y se etiqueta así
LEDGER = "reuse_ledger.jsonl"
MAX_LINES = 20000


class LedgerError(ValueError):
    pass


def _path(data_dir: Path | str) -> Path:
    return Path(data_dir) / LEDGER


def estimate_tokens(chars: int) -> int:
    return int(math.ceil(max(0, int(chars)) / CHARS_PER_TOKEN))


def _key(e: dict) -> tuple:
    return (e["subject"], e["task_id"], e["mode"], e["phase"])


def entries(data_dir: Path | str, subject: str | None = None) -> list[dict]:
    p = _path(data_dir)
    if not p.exists():
        return []
    out = []
    for ln in p.read_text(encoding="utf-8").splitlines():
        try:
            e = json.loads(ln)
        except ValueError:
            continue
        if isinstance(e, dict) and (subject is None or e.get("subject") == subject):
            out.append(e)
    return out


def record(data_dir: Path | str, *, subject: str, task_id: str, mode: str, phase: str, tokens: int | None = None,
           ms: float | None = None, energy_wh: float | None = None, quality: dict | None = None) -> dict | None:
    """Apunta el coste de UNA fase de UNA tarea. Idempotente: la misma (sujeto, tarea, modo, fase) no se cuenta dos veces."""
    if not (isinstance(subject, str) and subject.split(":", 1)[0] in ("workflow", "skill") and ":" in subject):
        raise LedgerError("subject")
    if mode not in MODES or phase not in PHASES:
        raise LedgerError("mode/phase")
    vals = {"tokens": tokens, "ms": ms, "energy_wh": energy_wh}
    q = dict(quality or {})
    for k, v in vals.items():
        if v is not None and (not isinstance(v, (int, float)) or isinstance(v, bool) or v < 0):
            raise LedgerError(k)
        q[k] = q.get(k) if q.get(k) in QUALITIES else ("measured" if v is not None else "unknown")
        if v is None:
            q[k] = "unknown"                                   # sin cifra no hay etiqueta posible salvo «desconocido»
    e = {"subject": subject, "task_id": str(task_id)[:120], "mode": mode, "phase": phase, **vals, "quality": q, "origin": "local",
         "ts": time.time()}
    p = _path(data_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    with fsutil.locked(p):
        actuales = entries(data_dir)
        if any(_key(x) == _key(e) for x in actuales if all(k in x for k in ("subject", "task_id", "mode", "phase"))):
            return None
        lineas = [json.dumps(x, ensure_ascii=False, sort_keys=True) for x in actuales] + [json.dumps(e, ensure_ascii=False, sort_keys=True)]
        fsutil.atomic_write_text(p, "\n".join(lineas[-MAX_LINES:]) + "\n")
    return e


def _combine(qs: list[str]) -> str:
    if not qs or "unknown" in qs:
        return "unknown"
    return "estimated" if "estimated" in qs else "measured"


def _per_task(es: list[dict], metric: str) -> tuple[list[float], list[str]]:
    """Coste por tarea (suma de sus fases) y la calidad combinada de cada tarea."""
    tareas: dict[str, list[dict]] = {}
    for e in es:
        tareas.setdefault(e["task_id"], []).append(e)
    vals, qs = [], []
    for tid in sorted(tareas):
        fs = tareas[tid]
        q = _combine([(f.get("quality") or {}).get(metric, "unknown") for f in fs])
        qs.append(q)
        if q != "unknown":
            vals.append(float(sum(f[metric] for f in fs)))
    return vals, qs


def _metric_report(base: list[dict], reuse: list[dict], learn: list[dict], metric: str) -> dict:
    bv, bq = _per_task(base, metric)
    rv, rq = _per_task(reuse, metric)
    lq = _combine([(e.get("quality") or {}).get(metric, "unknown") for e in learn]) if learn else "measured"
    out = {"baseline_per_task": None, "reuse_per_task": None, "learning_cost": None, "saving_per_use": None, "net_saving": None,
           "breakeven_uses": None, "quality": "unknown"}
    if learn and lq != "unknown":                          # sin registro de lo que costó aprender, el coste es DESCONOCIDO (no 0)
        out["learning_cost"] = round(sum(float(e[metric]) for e in learn), 3)
    if bv and len(bv) == len(bq) and "unknown" not in bq:
        out["baseline_per_task"] = round(sum(bv) / len(bv), 3)
    if rv and len(rv) == len(rq) and "unknown" not in rq:
        out["reuse_per_task"] = round(sum(rv) / len(rv), 3)
    if None in (out["baseline_per_task"], out["reuse_per_task"]):
        return out
    s = round(out["baseline_per_task"] - out["reuse_per_task"], 3)
    out["saving_per_use"] = s
    out["quality"] = _combine(bq + rq + [lq if learn else "unknown"])
    if out["learning_cost"] is not None:
        out["net_saving"] = round(s * len(rv) - out["learning_cost"], 3)
        out["breakeven_uses"] = int(math.ceil(out["learning_cost"] / s)) if s > 0 else None
    return out


def report(data_dir: Path | str, subject: str | None = None) -> dict:
    """Informe por sujeto. Determinista: no incluye la hora de generación, sí la huella del libro usado."""
    es = [e for e in entries(data_dir, subject) if e.get("origin") == "local" and e.get("mode") in MODES and e.get("phase") in PHASES]
    es.sort(key=lambda e: (e["subject"], e["task_id"], e["mode"], e["phase"]))
    huella = hashlib.sha256("\n".join(json.dumps({k: v for k, v in e.items() if k != "ts"}, sort_keys=True) for e in es).encode()).hexdigest()[:16]
    sujetos = sorted({e["subject"] for e in es})
    out = []
    for s in sujetos:
        mine = [e for e in es if e["subject"] == s]
        base = [e for e in mine if e["mode"] == "baseline" and e["phase"] == "execute"]
        reuse = [e for e in mine if e["mode"] == "reuse" and e["phase"] == "execute"]
        learn = [e for e in mine if e["phase"] in ("learn", "reflect", "evaluate")]
        metrics = {m: _metric_report(base, reuse, learn, m) for m in METRICS}
        n_base, n_reuse = len({e["task_id"] for e in base}), len({e["task_id"] for e in reuse})
        principal = next((m for m in ("tokens", "ms") if metrics[m]["saving_per_use"] is not None), None)
        if principal is None:
            rec = "insufficient_data"
        elif metrics[principal]["saving_per_use"] <= 0:
            rec = "do_not_promote"
        elif metrics[principal]["net_saving"] is None:
            rec = "insufficient_data"                          # ahorra por uso, pero no consta cuánto costó aprenderlo
        elif metrics[principal]["net_saving"] > 0:
            rec = "promote"
        else:
            rec = "not_amortized_yet"
        out.append({"subject": s, "baseline_tasks": n_base, "reuse_tasks": n_reuse, "metrics": metrics, "decided_by": principal,
                    "recommendation": rec})
    return {"subjects": out, "ledger_digest": huella, "entries": len(es), "origin": "local"}


def subject_report(data_dir: Path | str, subject: str) -> dict | None:
    r = report(data_dir, subject)
    return r["subjects"][0] if r["subjects"] else None
