"""Contexto por nivel, con límite real del modelo y de la caché KV."""

from __future__ import annotations

from app.platform_support.paths import bundle_config
import os
from pathlib import Path

from app.providers.inference_tuning import context_window

LEVELS = ("low", "mid", "high", "ultra")
# Valores de partida si falta la sección en config/context.yaml. HIPÓTESIS (no medidas): calibrar con eval.inference_bench.
DEFAULT_POR_POTENCIA = {"low": 8192, "mid": 32768, "high": 65536, "ultra": 131072}
TECHO_ABSOLUTO = 262144          # nunca más que esto por petición aunque el modelo declare 1M (memoria de compactación y latencia)
PASO = 1024
FRACCION = dict(zip(LEVELS, (0.20, 0.45, 0.75, 1.0), strict=True))
_CFG = bundle_config() / "context.yaml"
_cache: dict = {}


def activo() -> bool:
    return os.environ.get("ANDROMEDA_CTX_POR_POTENCIA", "").strip().lower() not in ("0", "false", "no", "off")


def por_potencia(path: Path | None = None) -> dict[str, int]:
    """Tabla nivel → contexto objetivo (config/context.yaml `por_potencia`), con los valores de partida si falta o es inválida."""
    p = path or _CFG
    try:
        mt = p.stat().st_mtime_ns
    except OSError:
        return dict(DEFAULT_POR_POTENCIA)
    if _cache.get("k") != (str(p), mt):
        tabla = dict(DEFAULT_POR_POTENCIA)
        try:
            import yaml
            d = (yaml.safe_load(p.read_text(encoding="utf-8")) or {}).get("por_potencia") or {}
            for k in LEVELS:
                v = d.get(k)
                if isinstance(v, int) and 2048 <= v <= TECHO_ABSOLUTO:
                    tabla[k] = v
        except Exception:                                     # noqa: BLE001 — archivo roto: valores de partida
            pass
        _cache.update(k=(str(p), mt), tabla=tabla)
    return dict(_cache["tabla"])


def _thinking_min(model: str) -> int:
    try:
        from app.models.defaults import load_table
        name = (model or "").lower()
        return max([int(v) for fam, v in (load_table().get("thinking_min_ctx") or {}).items() if fam in name] or [0])
    except Exception:                                         # noqa: BLE001
        return 0


def _forzado() -> int | None:
    v = os.environ.get("ANDROMEDA_NUM_CTX")
    try:
        return max(512, min(int(v), 131072)) if v else None
    except ValueError:
        return None


def choose(model: str, level: str | None, memory_gb: float, *, model_max_ctx: int | None = None, fit_ctx: int | None = None,
           thinking: bool = False) -> dict:
    """→ {num_ctx, base, objetivo, techo, limite, motivo}. `base` = lo de siempre (por memoria); `limite` = hasta dónde puede
    crecer la ventana si un mensaje no cabe. Sin efectos secundarios."""
    forzado = _forzado()
    base = context_window(memory_gb)
    techos = [x for x in (model_max_ctx, fit_ctx) if isinstance(x, int) and not isinstance(x, bool) and x > 0]
    techo = min(techos) if techos else None
    if forzado:
        ctx = min([forzado, *techos])
        return {"num_ctx": ctx, "base": base, "objetivo": forzado, "techo": techo, "limite": ctx, "motivo": "ANDROMEDA_NUM_CTX"}
    if not activo() or level not in LEVELS:
        ctx = min([base, *techos])
        return {"num_ctx": ctx, "base": base, "objetivo": base, "techo": techo,
                "limite": max(ctx, min([TECHO_ABSOLUTO, *techos])) if fit_ctx and fit_ctx > 0 else ctx,
                "motivo": "por memoria" if level in LEVELS else "sin nivel de potencia: por memoria"}
    if fit_ctx and fit_ctx > 0:
        limite = min([TECHO_ABSOLUTO, *techos])
        objetivo = max(2048, int(limite * FRACCION[level]))
        motivo = f"potencia {level}; techo de {limite} tokens"
    else:
        limite = min([base, *techos])
        objetivo = por_potencia()[level]
        motivo = f"potencia {level}; sin medida KV, no se sube por encima de {base}"
    if thinking:
        objetivo = max(objetivo, _thinking_min(model))
    ctx = min(limite, objetivo)
    if ctx >= PASO:
        ctx = (ctx // PASO) * PASO
    return {"num_ctx": ctx, "base": base, "objetivo": objetivo, "techo": techo, "limite": limite, "motivo": motivo}
