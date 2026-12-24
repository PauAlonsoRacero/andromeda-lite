"""inference_evidence.py — MOD-03: cada valor por defecto de la inferencia declara su evidencia (medición real o «hipótesis»).

`config/inference_measured.json` lista cada valor por defecto de `inference_tuning`/`load_profile` con su estado:
  measured    → apunta a un resultado REAL de `eval/inference_bench` (mismo modelo y mismo equipo; una simulación no vale)
  hypothesis  → todavía sin medir; hay un techo (`max_hypotheses`) que solo puede bajar
`safe_configs` solo contiene configuraciones medidas para un modelo y un equipo concretos: nada se generaliza a otros.
Las variables del servidor de Ollama se aplican solo si la app lanza Ollama o con consentimiento (`server_env_to_apply`).
"""
from __future__ import annotations

import json
from pathlib import Path

from app.platform_support.paths import bundle_config

RAIZ = bundle_config().parent
TABLE = RAIZ / "config" / "inference_measured.json"
RESULTS = RAIZ / "eval" / "results"


def load(path: Path = TABLE) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"defaults": [], "safe_configs": [], "max_hypotheses": 0}


def default_keys() -> list[str]:
    """Claves de TODOS los valores por defecto vigentes (salen de las constantes reales: añadir uno sin declararlo rompe el test)."""
    from app.providers import inference_tuning as it
    claves = [f"ctx>={m}GB" for m, _ in it._CTX_POR_MEMORIA]
    claves += [f"batch>={m}GB" for m, _ in it._BATCH_POR_VRAM]
    claves += ["keep_alive", "num_thread_margin", "flash_attention_gpu", "kv_cache_f16"]
    return claves


def check_entry(e: dict, results_dir: Path = RESULTS) -> list[str]:
    if e.get("status") == "hypothesis":
        return []
    if e.get("status") != "measured":
        return [f"{e.get('key')}: estado desconocido {e.get('status')!r}"]
    f = results_dir / str(e.get("result_file", ""))
    if not f.is_file():
        return [f"{e['key']}: el resultado {e.get('result_file')} no existe"]
    try:
        d = json.loads(f.read_text(encoding="utf-8"))
    except ValueError:
        return [f"{e['key']}: resultado ilegible"]
    out = []
    if d.get("source") != "real":
        out.append(f"{e['key']}: una simulación no es evidencia")
    if (d.get("hardware") or {}).get("hw_id") != e.get("hw_id"):
        out.append(f"{e['key']}: medido en otro equipo")
    if not any(r.get("model") == e.get("model") and (e.get("num_ctx") is None or r.get("num_ctx") == e.get("num_ctx")) for r in d.get("results", [])):
        out.append(f"{e['key']}: el resultado no incluye ese modelo/contexto")
    return out


def problems(table: dict | None = None, results_dir: Path = RESULTS) -> list[str]:
    t = table or load()
    out = [f"valor por defecto sin declarar: {k}" for k in sorted(set(default_keys()) - {e["key"] for e in t.get("defaults", [])})]
    for e in t.get("defaults", []):
        out += check_entry(e, results_dir)
    for s in t.get("safe_configs", []):
        out += check_entry({"key": f"safe:{s.get('model')}", "status": "measured", "result_file": s.get("result_file"), "model": s.get("model"),
                            "hw_id": s.get("hw_id"), "num_ctx": s.get("num_ctx")}, results_dir)
    return out


def safe_config(model: str, hw_id: str, table: dict | None = None) -> dict | None:
    """Configuración medida para ESTE modelo en ESTE equipo; si no hay, None (se usan los valores por defecto sin generalizar)."""
    for s in (table or load()).get("safe_configs", []):
        if s.get("model") == model and s.get("hw_id") == hw_id:
            return s
    return None


def server_env_to_apply(env: dict[str, str], *, launched_by_app: bool, consent: bool) -> dict[str, str]:
    """Las variables del servidor solo se aplican si la app lanza Ollama o la persona lo consiente; si no, solo se le explican."""
    return dict(env) if (launched_by_app or consent) else {}
