"""health.py — panel de salud de inferencia con `/api/ps` (maestro 1.2 §9.8.4).

Convierte lo que Ollama dice que tiene cargado en avisos concretos y accionables:
  · `partial_gpu`   el modelo no está al 100 % en GPU (parte en CPU/RAM: va bastante más lento).
  · `cpu_only`      nada en GPU. Es normal en un equipo sin GPU: el aviso es informativo si `expect_gpu` es falso.
  · `ctx_near`      el último prompt usó ≥ 85 % de `num_ctx` (siguiente paso: compactar o subir contexto).
  · `ctx_full`      ≥ 100 %: el prompt no cabe (con `truncate:false` Ollama devuelve 400).
  · `ctx_mismatch`  el contexto con que está cargado ≠ el del perfil fijo → la próxima petición recargará el modelo.
Los códigos son claves estables para la interfaz (se traducen allí). Las cifras de Ollama (`size`, `size_vram`,
`context_length`) se toman tal cual vienen; `context_length` solo existe en versiones recientes: sin él no se avisa de `ctx_mismatch`.
NO VERIFICADO contra un Ollama real: los nombres de campo salen del código que ya leía `/api/ps` en este repo.
"""
from __future__ import annotations

GPU_FULL = 99.5          # % mínimo en GPU para considerarlo «todo en GPU»
CTX_NEAR = 0.85


def _w(code: str, severity: str, **params) -> dict:
    return {"code": code, "severity": severity, "params": params}


def assess_model(m: dict, *, usage: dict | None = None, profile_num_ctx: int | None = None, expect_gpu: bool = True) -> dict:
    size, vram = int(m.get("size") or 0), int(m.get("size_vram") or 0)
    gpu_pct = round(100.0 * vram / size, 1) if size > 0 else None
    warns: list[dict] = []
    if gpu_pct is not None:
        if vram == 0:
            warns.append(_w("cpu_only", "warn" if expect_gpu else "info"))
        elif gpu_pct < GPU_FULL:
            warns.append(_w("partial_gpu", "warn", gpu_pct=gpu_pct))
    loaded_ctx = m.get("context_length")
    if usage and usage.get("num_ctx") and usage.get("prompt_eval_count"):
        ratio = usage["prompt_eval_count"] / usage["num_ctx"]
        if ratio >= 1.0:
            warns.append(_w("ctx_full", "error", used=usage["prompt_eval_count"], num_ctx=usage["num_ctx"]))
        elif ratio >= CTX_NEAR:
            warns.append(_w("ctx_near", "warn", used=usage["prompt_eval_count"], num_ctx=usage["num_ctx"]))
    if isinstance(loaded_ctx, int) and profile_num_ctx and loaded_ctx != profile_num_ctx:
        warns.append(_w("ctx_mismatch", "info", loaded=loaded_ctx, profile=profile_num_ctx))
    status = "error" if any(w["severity"] == "error" for w in warns) else "warn" if any(w["severity"] == "warn" for w in warns) else "ok"
    return {"model": m.get("name") or m.get("model"), "size_gb": round(size / 1e9, 2), "vram_gb": round(vram / 1e9, 2),
            "gpu_pct": gpu_pct, "context_length": loaded_ctx, "expires_at": m.get("expires_at"), "status": status, "warnings": warns}


def assess_ps(ps: dict | None, *, recent_usage=None, profiles=None, expect_gpu: bool = True) -> dict:
    """`ps` = JSON de /api/ps (o None si no respondió). `recent_usage(model)` → última fila de uso; `profiles` = PROFILES."""
    if ps is None:
        return {"reachable": False, "models": [], "status": "unknown"}
    out = []
    for m in ps.get("models") or []:
        name = m.get("name") or m.get("model") or ""
        usage = recent_usage(name) if recent_usage else None
        prof = profiles.get(name) if profiles is not None else None
        out.append(assess_model(m, usage=usage, profile_num_ctx=prof.num_ctx if prof else None, expect_gpu=expect_gpu))
    worst = "error" if any(x["status"] == "error" for x in out) else "warn" if any(x["status"] == "warn" for x in out) else "ok"
    return {"reachable": True, "models": out, "status": worst if out else "idle"}
