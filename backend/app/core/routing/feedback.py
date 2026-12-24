"""feedback.py — aprender de overrides e intención explícita (P35). Nunca se guarda el prompt: solo features y un hash.
En incógnito no se guarda nada. `tune()` propone umbrales nuevos en config/routing.generated.yaml; nunca se aplican solos."""
from __future__ import annotations

from app.platform_support import paths as _paths
import hashlib
import json
import os
import time
from pathlib import Path

LEVELS = ["low", "mid", "high", "ultra"]
MIN_EVENTS = 200


def _path() -> Path:
    return _paths.data_dir() / "router_feedback.jsonl"


def record(*, request_id: str, prompt: str, level: str, score: float, features: dict, override: str | None = None,
           thumbs: int | None = None, retry: bool = False, escalated: bool = False, tool_error: bool = False,
           incognito: bool = False) -> dict | None:
    if incognito:
        return None
    ev = {"ts": round(time.time(), 1), "request_id": request_id, "prompt_sha": hashlib.sha256((prompt or "").encode()).hexdigest()[:16],
          "level": level, "score": round(float(score), 3), "features": {k: v for k, v in (features or {}).items()
                                                                          if isinstance(v, (int, float, bool, str)) and k != "prompt"},
          "override": override, "thumbs": thumbs, "retry": bool(retry), "escalated": bool(escalated), "tool_error": bool(tool_error)}
    p = _path()
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as f:
        f.write(json.dumps(ev, ensure_ascii=False) + "\n")
    return ev


def events() -> list[dict]:
    try:
        return [json.loads(x) for x in _path().read_text(encoding="utf-8").splitlines() if x.strip()]
    except (OSError, ValueError):
        return []


def clear() -> int:
    n = len(events())
    try:
        _path().unlink()
    except FileNotFoundError:
        pass
    return n


def _ideal(ev: dict) -> str:
    """Nivel que el usuario dio por bueno: su override, o el elegido si no se quejó."""
    if ev.get("override") in LEVELS:
        return ev["override"]
    if ev.get("thumbs") == -1 or ev.get("retry"):
        i = LEVELS.index(ev["level"])
        return LEVELS[min(i + 1, 3)]
    return ev["level"]


def _acierto(evs: list[dict], th: dict) -> float:
    from .policy import level_for
    return sum(level_for(e["score"], {"thresholds": th}) == _ideal(e) for e in evs) / len(evs)


def tune(current: dict, out: Path | None = None, evs: list[dict] | None = None) -> dict:
    evs = evs if evs is not None else events()
    if len(evs) < MIN_EVENTS:
        return {"ok": False, "motivo": f"hacen falta al menos {MIN_EVENTS} eventos (hay {len(evs)})"}
    antes = _acierto(evs, current)
    mejor, mejor_th = antes, dict(current)
    rejilla = [x / 100 for x in range(10, 90, 2)]
    for a in rejilla:
        for b in (x for x in rejilla if x > a):
            for c in (x for x in rejilla if x > b):
                th = {"mid": a, "high": b, "ultra": c}
                v = _acierto(evs, th)
                if v > mejor + 1e-9:
                    mejor, mejor_th = v, th
    res = {"ok": True, "fecha": time.strftime("%Y-%m-%d %H:%M"), "eventos": len(evs), "acierto_antes": round(antes, 3),
           "acierto_despues": round(mejor, 3), "thresholds": mejor_th, "aplicado": False}
    if out is not None:
        import yaml
        out.write_text("# Propuesta de `andromeda router tune`. NO se aplica sola: cópiala a routing.yaml si la aceptas.\n"
                       + yaml.safe_dump(res, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return res
