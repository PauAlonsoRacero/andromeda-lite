"""ORQ C1 (17-dic) · replay de las decisiones del orquestador por fases a partir de sus snapshots (`state_change` con
`state == "phase_decision"`). Puro: sin modelos, sin red, sin leer contenido de chats.

- `replay(snapshot)` vuelve a calcular la decisión con `phase_router.decide_features` usando SOLO lo registrado.
  · OK: coincide · MISMATCH: no coincide · INSUFFICIENT_TRACE: faltan features (trazas antiguas o incompletas). Nunca se inventa
    lo que falta ni se reconstruye un plan a partir de una huella.
  · `version_match` dice si el clasificador y el router del snapshot son los del código actual (si no, el replay usa el actual y
    el resultado solo es orientativo).
- `check_sequence(snapshots)` detecta duplicados, desorden y huecos por el contador `n` de la tarea.
Esto es replay EXACTO de la política; no estima la calidad ni el ahorro de una ruta que no se ejecutó.
"""
from __future__ import annotations

from typing import Any

from app.agent import phase_router as pr

REQUIRED_FEATURES = ("rnd", "forced", "prompt_complex", "plan_len", "all_done", "step_index", "step_kind", "pending_after",
                     "blocked_same_step", "step_mixed", "tools_failed", "current", "switches", "max_switches", "last_switch_rnd", "min_gap",
                     "mode", "base_local", "images", "tiers", "sizes", "allow_down")
DECISION_KEYS = ("action", "phase", "reason", "target", "kind", "why")


def missing_fields(snap: dict) -> list[str]:
    if not isinstance(snap, dict):
        return ["snapshot"]
    out = [k for k in ("v", "decision", "features") if k not in snap]
    f = snap.get("features")
    if isinstance(f, dict):
        out += [f"features.{k}" for k in REQUIRED_FEATURES if k not in f]
    if snap.get("v") not in (None, pr.SNAPSHOT_VERSION):
        out.append("v")
    return out


def replay(snap: dict) -> dict[str, Any]:
    miss = missing_fields(snap)
    if miss:
        return {"status": "INSUFFICIENT_TRACE", "missing": miss}
    d = pr.decide_features(snap["features"])
    got = {"action": d.action, "phase": d.phase, "reason": d.reason, "target": d.target, "kind": d.kind, "why": d.why}
    rec = {k: (snap["decision"] or {}).get(k) for k in DECISION_KEYS}
    return {"status": "OK" if got == rec else "MISMATCH", "decision": got, "recorded": rec,
            "version_match": snap.get("classifier") == pr.classifier_version() and snap.get("router") == pr.ROUTER_VERSION}


def check_sequence(snaps: list[dict]) -> dict[str, Any]:
    ns = [s.get("n") for s in snaps if isinstance(s, dict) and isinstance(s.get("n"), int)]
    seen: set[int] = set()
    dups: list[int] = []
    for n in ns:
        if n in seen and n not in dups:
            dups.append(n)
        seen.add(n)
    out_of_order = any(b < a for a, b in zip(ns, ns[1:], strict=False))
    gaps = sorted(set(range(min(ns), max(ns) + 1)) - seen) if ns else []
    return {"ok": not dups and not out_of_order and not gaps, "duplicates": dups, "out_of_order": out_of_order, "gaps": gaps}
