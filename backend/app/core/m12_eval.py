"""core/m12_eval.py — Maestro 12, evaluación y reproducibilidad (AND-241, 231, 230, 233, 207, 257, 258, 251, 213). Solo stdlib."""
from __future__ import annotations

import hashlib
import json
import math
import time
from dataclasses import dataclass, field


# ── AND-241: admisión con límite de confianza ───────────────────────────────────────────────────────
def required_margin(k_t: int, delta: float, m: int) -> float:
    return math.sqrt(2 * math.log(k_t / delta) / m)


def admit(diff_estimates: list[float], *, k_t: int, delta: float = 0.05, min_tasks: int = 100) -> dict:
    """diff_estimates: diferencia (candidato − vigente) por tarea nueva e independiente; negativo = mejor en pérdida."""
    m = len(diff_estimates)
    if m < min_tasks:
        return {"decision": "revision_humana", "reason": f"solo {m} tareas (<{min_tasks})", "margin": required_margin(k_t, delta, max(m, 1))}
    mean = sum(diff_estimates) / m
    marg = required_margin(k_t, delta, m)
    return {"decision": "aceptar" if mean + marg < 0 else "rechazar", "mean": mean, "margin": marg, "tasks": m}


# ── AND-231: «ninguna de estas» y umbral por cobertura/error ─────────────────────────────────────────
NONE_OPTION = "ninguna_de_estas"


def with_none(options: list[str]) -> list[str]:
    return list(options) + ([] if NONE_OPTION in options else [NONE_OPTION])


def pick_threshold(val: list[tuple[float, bool]], max_error: float) -> dict:
    """val: (confianza, acierto). Menor umbral con error ≤ max_error entre lo aceptado; devuelve cobertura y regla versionada."""
    best = None
    for th in sorted({c for c, _ in val}):
        acc = [ok for c, ok in val if c >= th]
        if not acc:
            continue
        err, cov = 1 - sum(acc) / len(acc), len(acc) / len(val)
        if err <= max_error:
            best = {"threshold": th, "error": err, "coverage": cov}
            break
    return best or {"threshold": None, "error": None, "coverage": 0.0}


class VersionedRule:
    def __init__(self):
        self.history = []

    def set(self, qtype: str, threshold: float) -> int:
        self.history.append({"v": len(self.history) + 1, "type": qtype, "threshold": threshold})
        return len(self.history)

    def current(self, qtype: str):
        return next((h["threshold"] for h in reversed(self.history) if h["type"] == qtype), None)

    def rollback(self) -> None:
        if self.history:
            self.history.pop()


def route(conf: float, choice: str, threshold: float | None) -> str:
    if choice == NONE_OPTION or threshold is None or conf < threshold:
        return "revision"
    return "aceptar"


# ── AND-230: comparar tres opciones con las MISMAS decisiones ─────────────────────────────────────
def compare_deciders(decisions: list[dict], deciders: dict) -> dict:
    """decisions: {'input','label'}; deciders: nombre → fn(input)->(label, conf, latency_ms opcional). Exactitud y calibración (Brier)."""
    out = {}
    for name, fn in deciders.items():
        ok, brier, lat = 0, 0.0, 0.0
        for d in decisions:
            t0 = time.perf_counter()
            lab, conf = fn(d["input"])[:2]
            lat += (time.perf_counter() - t0) * 1000
            hit = lab == d["label"]
            ok += hit
            brier += (conf - hit) ** 2
        n = max(1, len(decisions))
        out[name] = {"accuracy": ok / n, "brier": brier / n, "latency_ms": lat / n}
    return out


# ── AND-233: frente de Pareto ─────────────────────────────────────────────────────────────────────
def pareto_front(cands: dict[str, list[float]]) -> list[str]:
    def dom(a, b):
        return all(x >= y for x, y in zip(a, b, strict=False)) and any(x > y for x, y in zip(a, b, strict=False))
    return sorted(n for n, s in cands.items() if not any(dom(o, s) for m, o in cands.items() if m != n))


# ── AND-207: pruebas de estado final con controles de no-operación ───────────────────────────────
def check_task(world_before: dict, run, done_check, no_damage_check) -> dict:
    """run(world)->None muta una copia. Controles: no hacer nada debe FALLAR done_check; no cambiar nada debe PASAR no_damage_check."""
    import copy
    idle = copy.deepcopy(world_before)
    control_idle_fails = not done_check(idle)
    control_nochange_ok = bool(no_damage_check(world_before, copy.deepcopy(world_before)))
    w = copy.deepcopy(world_before)
    run(w)
    return {"controls_valid": control_idle_fails and control_nochange_ok, "done": bool(done_check(w)), "no_damage": bool(no_damage_check(world_before, w))}


# ── AND-257/258: frontera única de efectos, registro y reproducción ──────────────────────────────
class EffectBoundary:
    def __init__(self, log: list | None = None, *, strict_sink=None, replay: bool = False, until: int | None = None, clock=time.time):
        self.log, self.sink, self.replay, self.until, self.clock, self._i = log if log is not None else [], strict_sink, replay, until, clock, 0

    def call(self, kind: str, name: str, args: dict, fn):
        key = {"kind": kind, "name": name, "args": args}
        if self._i < len(self.log):                                       # reproducir o reanudar: lo ya registrado no se vuelve a ejecutar
            rec = self.log[self._i]
            if rec["key"] != key:
                raise RuntimeError(f"divergencia en la secuencia {self._i}: {rec['key']} ≠ {key}")
            self._i += 1
            return rec["result"]
        if self.replay or (self.until is not None and self._i >= self.until):
            raise RuntimeError("fin de lo registrado")
        rec = {"seq": self._i, "key": key, "result": None, "t": self.clock(), "status": "started"}
        if self.sink:
            self.sink(dict(rec))                                           # estricto: duradero ANTES de ejecutar
        rec["result"], rec["status"] = fn(), "done"
        self.log.append(rec)
        self._i += 1
        if self.sink:
            self.sink(dict(rec))
        return rec["result"]


def case_digest(log: list) -> str:
    return hashlib.sha256(json.dumps([r["key"] for r in log], sort_keys=True, default=str).encode()).hexdigest()


def regression_check(case_log: list, rerun) -> dict:
    """Reproduce el caso contra el agente actual SIN modelo; rompe si la secuencia de efectos cambia."""
    b = EffectBoundary(list(case_log), replay=True)
    try:
        rerun(b)
        return {"ok": True}
    except RuntimeError as e:
        return {"ok": False, "why": str(e)}


# ── AND-251: detección en dos niveles ─────────────────────────────────────────────────────────────
def two_level(items: list[dict], level1, level2, budget: int) -> dict:
    flagged = [i for i in items if level1(i)]
    confirmed, used = [], 0
    for i in flagged:
        if used >= budget:
            confirmed.append({**i, "level2": "sin_presupuesto"})
            continue
        used += 1
        if level2(i):
            confirmed.append(i)
    return {"flagged": len(flagged), "confirmed": len(confirmed), "level2_calls": used}


# ── AND-213: puerta de fidelidad ────────────────────────────────────────────────────────────────────
import re as _re
_NUM = _re.compile(r"\b\d+(?:[.,]\d+)?\b")
_ID = _re.compile(r"\b[A-Z][A-Z0-9_-]{2,}\b|\b[a-zA-Z_]+\(\)")


def fidelity(derived: str, source: str) -> dict:
    missing = [x for x in _NUM.findall(derived) + _ID.findall(derived) if x not in source]
    counts = []
    for m in _re.finditer(r"\b(\d+)\s+(patrones|elementos|pasos|reglas|puntos|items)\b", derived, _re.I):
        n = int(m.group(1))
        listed = len(_re.findall(r"^\s*(?:[-*]|\d+\.)\s+", derived, _re.M))
        if listed != n:
            counts.append(f"anuncia {n} {m.group(2)} y lista {listed}")
    return {"publish": not missing and not counts, "missing": missing, "count_mismatch": counts}
