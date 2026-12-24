"""gen_limits.py — límite de generación por llamada al modelo (lote HARNESS-RONDA2, decisión 1 delegada por Pau).

Evidencia (banco del 24-nov, Mac M4 Max): una sola llamada de mimo-v2.6:9b generó 262 580 tokens en 2 h 15 min. El bucle solo miraba
su tope de tiempo ENTRE rondas: en producción habría congelado el agente horas.

  · `num_predict` por respuesta: por defecto, lo que cabe en la ventana de ese modelo (`num_ctx` − tokens estimados del prompt). No hay
    un número igual para todos: un bucle lo corta `guarded_stream` en el chat y `max_call_seconds` en el agente.
  · `max_call_seconds` por llamada: 600 (10 min) por defecto; el stream se corta limpio y la respuesta vuelve marcada como truncada.
  · Orden: perfil del modelo (`model_profiles.json` → `<modelo>.gen_limits` o el ajuste `num_predict` que escribe el banco) →
    Ajustes (`ANDROMEDA_NUM_PREDICT` / `ANDROMEDA_MAX_CALL_SECONDS`, que guarda la ruta de Ajustes) → valores por defecto.
  · 0 = sin tope propio: `num_predict` llega hasta donde acaba la ventana; `max_call_seconds`, sin límite de tiempo.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

DEFAULT_NUM_PREDICT = 0
DEFAULT_MAX_CALL_SECONDS = 600
MIN_NUM_PREDICT = 256
MAX_NUM_PREDICT = 262144
MAX_CALL_SECONDS = 24 * 3600
CHARS_PER_TOKEN = 3.5            # estimación prudente (sobrestima el prompt → num_predict algo menor, nunca desborda)


def _num(v, tipo=float):
    try:
        x = tipo(v)
    except (TypeError, ValueError):
        return None
    return x if x >= 0 else None


def _perfil(model: str, path: Path | None) -> dict:
    try:
        if path is None:
            from app.platform_support import paths
            path = paths.data_dir() / "model_profiles.json"
        d = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    p = d.get(model) if isinstance(d, dict) else None
    if not isinstance(p, dict):
        return {}
    out = dict(p.get("gen_limits") or {}) if isinstance(p.get("gen_limits"), dict) else {}
    aj = ((p.get("harness") or {}).get("ajustes") or {}).get("num_predict") if isinstance(p.get("harness"), dict) else None
    if "num_predict" not in out and isinstance(aj, dict) and isinstance(aj.get("valor"), (int, float)):
        out["num_predict"] = aj["valor"]                       # propuesta del banco aplicada (solo con evidencia)
    return out


def settings_values() -> dict:
    """Lo configurado en Ajustes (o el valor por defecto)."""
    n = _num(os.environ.get("ANDROMEDA_NUM_PREDICT"), int)
    s = _num(os.environ.get("ANDROMEDA_MAX_CALL_SECONDS"))
    return {"num_predict": DEFAULT_NUM_PREDICT if n is None else n,
            "max_call_seconds": DEFAULT_MAX_CALL_SECONDS if s is None else (int(s) if float(s).is_integer() else s),
            "configured": n is not None or s is not None}


def resolve(model: str | None, *, path: Path | None = None) -> dict:
    """{num_predict, max_call_seconds, source}: source = model | settings | default."""
    base = settings_values()
    out = {"num_predict": base["num_predict"], "max_call_seconds": base["max_call_seconds"],
           "source": "settings" if base["configured"] else "default"}
    if model:
        p = _perfil(model, path)
        n, s = _num(p.get("num_predict"), int), _num(p.get("max_call_seconds"))
        if n is not None:
            out["num_predict"], out["source"] = min(n, MAX_NUM_PREDICT), "model"
        if s is not None:
            out["max_call_seconds"], out["source"] = (int(s) if float(s).is_integer() else s), "model"
    return out


def estimate_prompt_tokens(messages: list[dict], tools=None) -> int:
    chars = sum(len(str(m.get("content") or "")) for m in messages or [])
    if tools:
        chars += len(json.dumps(tools, ensure_ascii=False))
    return int(chars / CHARS_PER_TOKEN)


def fit_num_predict(n: int | None, *, num_ctx: int | None, prompt_tokens: int) -> int | None:
    """num_predict que cabe en el contexto. None = no mandar (sin límite)."""
    if not n:
        return None
    if not num_ctx:
        return int(n)
    hueco = int(num_ctx) - int(prompt_tokens)
    return int(max(1, min(n, hueco)))


def for_window(preferred: int | None, *, num_ctx: int | None, messages: list[dict], tools=None) -> int | None:
    """num_predict de una petición: `preferred` si hay un tope pedido y, si no, todo lo que queda de ventana. Se manda siempre que
    se conoce la ventana: sin él, Ollama desplaza el contexto y puede generar sin fin."""
    wanted = preferred if preferred and preferred > 0 else num_ctx
    return fit_num_predict(wanted, num_ctx=num_ctx, prompt_tokens=estimate_prompt_tokens(messages, tools))


def validate(num_predict=None, max_call_seconds=None) -> bool:
    """Para la ruta de Ajustes: enteros/números ≥ 0 y dentro de los topes."""
    if num_predict is not None:
        n = _num(num_predict, int)
        if n is None or isinstance(num_predict, bool) or n > MAX_NUM_PREDICT or (0 < n < MIN_NUM_PREDICT):
            return False
    if max_call_seconds is not None:
        s = _num(max_call_seconds)
        if s is None or isinstance(max_call_seconds, bool) or s > MAX_CALL_SECONDS or (0 < s < 10):
            return False
    return True


TRUNC_NOTICE = {"length": "límite de generación ({n} tokens)", "time": "límite de generación (tiempo por llamada: {s} s)"}
