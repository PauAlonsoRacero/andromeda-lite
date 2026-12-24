"""Simula la orquestación por fases con los modelos instalados en ESTE equipo y los perfiles medidos (sin inferencia).

Uso (desde la raíz, con el backend en PYTHONPATH):
    python scripts/bench_fases_17dic.py                  # lee los modelos de Ollama local (127.0.0.1:11434/api/tags)
    python scripts/bench_fases_17dic.py gemma4:12b gemma3:27b phi3.5:3.8b --start gemma4:12b

Muestra los niveles (grande/mediano/pequeño), el modelo que tocaría en cada fase y la estimación de coste/ahorro de cada cambio
con sus fuentes («medido» o «estimado»). No carga modelos ni mide tiempos reales: para eso hace falta una tarea completa en el Mac.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))


def _ollama_models(base: str) -> list[str]:
    import urllib.request
    with urllib.request.urlopen(base.rstrip("/") + "/api/tags", timeout=3) as r:     # noqa: S310 — solo 127.0.0.1
        return [m["name"] for m in json.loads(r.read().decode()).get("models", [])]


def main() -> int:
    from app.agent import model_handoff as mh
    from app.agent import phase_router as pr
    ap = argparse.ArgumentParser()
    ap.add_argument("models", nargs="*")
    ap.add_argument("--start", default="")
    ap.add_argument("--tool-mode", default="native")
    ap.add_argument("--base", default="http://127.0.0.1:11434")
    ap.add_argument("--ctx-tokens", type=int, default=6000)
    a = ap.parse_args()
    models = a.models or _ollama_models(a.base)
    profiles = mh.load_profiles()
    start = a.start or (models[0] if models else "")
    t = pr.tiers(start, start, models, profiles, a.tool_mode)
    print(json.dumps({"instalados": models, "inicio": start, "niveles": t}, ensure_ascii=False, indent=1))
    current = start
    for phase in ("compleja", "verificar", "compleja", "salida"):
        target = pr.target_for(phase, t, current)
        if not target or mh._same(target, current):
            print(f"{phase:10} → se queda en {current}")
            continue
        up = pr._size(target) > pr._size(current)
        if up:
            carga, fuente = mh.load_seconds(profiles, target)
            print(f"{phase:10} → sube a {target} (calidad); recarga {carga} s · {fuente}")
        elif phase == "salida":
            e = pr.estimate_output(current, target, tokens=mh.DEFAULT_TOKENS_PER_ROUND, context_tokens=a.ctx_tokens, profiles=profiles)
            print(f"{phase:10} → {target}: {e['motivo']} · {e['explicacion']} · {e['fuentes']}")
            if not e["compensa"]:
                continue
        else:
            e = mh.estimate(capaz=current, eficiente=target, remaining_rounds=8, pending_steps=2,
                            tokens_per_round=mh.DEFAULT_TOKENS_PER_ROUND, context_tokens=a.ctx_tokens, tool_mode=a.tool_mode,
                            profiles=profiles)
            print(f"{phase:10} → {target}: {e['motivo']} · {e['explicacion']}")
            if not e["compensa"]:
                continue
        current = target
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
