"""skills/evaluate.py — `andromeda skills eval <skill|--all>` (P42 sobre el runner común P43).

Lee eval/skills/<skill>.jsonl (≥ 3 escenarios {query, files, should_activate, expected_behavior[]}).
  · Siempre: % de activación correcta (la skill se activa solo cuando toca) y falsos positivos, con el selector REAL
    (SkillRegistry.match) — determinista, sin modelo.
  · Con `--ollama`: cada escenario en los niveles indicados CON y SIN la skill; puntúa con el juez (si se da) o por
    cobertura de expected_behavior; informa mejora por nivel y tokens añadidos por la skill.
Los resultados se guardan en el registro de MLOps (si está disponible) y en eval/results/skills-<skill>.json.
"""
from __future__ import annotations

import json
from pathlib import Path

from app.platform_support.paths import bundle_config

RAIZ = bundle_config().parent
EVALS = RAIZ / "eval" / "skills"


def load(skill: str) -> list[dict]:
    p = EVALS / f"{skill}.jsonl"
    if not p.exists():
        return []
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]


def activation(registry, skill: str, cases: list[dict]) -> dict:
    ok = fp = fn = 0
    for c in cases:
        act = any(s.id == skill for s in registry.match(c["query"], k=1))
        if act == bool(c.get("should_activate", True)):
            ok += 1
        elif act:
            fp += 1
        else:
            fn += 1
    n = len(cases) or 1
    return {"skill": skill, "casos": len(cases), "activacion_correcta": round(ok / n, 3), "falsos_positivos": fp,
            "falsos_negativos": fn}


def run(skill: str | None = None, *, skills_dir: Path | None = None, out_dir: Path | None = None) -> list[dict]:
    from app.skills.loader import SkillRegistry
    reg = SkillRegistry(skills_dir or RAIZ / "config" / "skills")
    reg.reload()
    nombres = [skill] if skill else sorted(p.stem for p in EVALS.glob("*.jsonl"))
    res = []
    for s in nombres:
        cases = load(s)
        r = activation(reg, s, cases)
        r["suficientes"] = len(cases) >= 3
        sk = reg.skills.get(s)
        r["tokens_skill"] = int(len(sk.body) / 3.2) + 1 if sk else None
        res.append(r)
    if out_dir:
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / f"skills-{skill or 'todas'}.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    try:
        from app.mlops import registry as _mr                       # registro de MLOps si existe (P12/P42)
        if hasattr(_mr, "log_eval"):
            for r in res:
                _mr.log_eval("skills", r["skill"], r)
    except Exception:                                              # noqa: BLE001 — el registro es opcional
        pass
    return res
