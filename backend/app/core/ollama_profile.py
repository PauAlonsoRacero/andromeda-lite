"""NEW-120 — perfil de Ollama para agentes: qué contexto, caché KV y keep-alive tiene DE VERDAD el modelo cargado, y avisos.

Solo lectura y propuesta: nunca cambia la configuración del servidor (puede ser una instancia compartida del usuario). Lee lo que
devuelve /api/ps (context_length y expires_at del runner, size_vram) y lo compara con lo que Andromeda pide.

Hechos de la documentación de Ollama (docs.ollama.com/context-length y FAQ, consultadas 29-11-2026):
- contexto por defecto según VRAM: 4k con < 24 GiB, 32k con 24–48 GiB, 256k con ≥ 48 GiB; para agentes y herramientas se
  recomienda ≥ 64000 tokens (OLLAMA_CONTEXT_LENGTH o num_ctx por petición);
- OLLAMA_KV_CACHE_TYPE=q8_0 usa ~½ de la memoria de f16 y q4_0 ~¼ (con posible pérdida en contexto largo); requiere flash attention;
- OLLAMA_KEEP_ALIVE por defecto 5 min; cambiar opciones de carga obliga a descargar y recargar el modelo.
Andromeda no impone 64k: el contexto que pide sale de la memoria medida (context/numctx.py). Aquí solo se AVISA si el efectivo
es menor que lo pedido (la configuración no llega al runner) o menor que 64k en tareas de agente.
"""
from __future__ import annotations

import time
from datetime import datetime

AGENT_MIN_CTX = 64000          # recomendación de la documentación de Ollama para agentes/herramientas
APP_KEEP_ALIVE_S = 30 * 60     # lo que pide Andromeda en cada llamada (keep_alive «30m»)


def _secs_left(expires_at: str | None, now: float | None = None) -> float | None:
    if not expires_at:
        return None
    try:
        t = datetime.fromisoformat(str(expires_at).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None
    return t - (time.time() if now is None else now)


def assess(loaded: list[dict], *, model: str | None, requested_ctx: int | None, mode: str = "agent",
           kv_cache_type: str | None = None, flash_attention: str | None = None, now: float | None = None) -> dict:
    """Devuelve {model, effective_ctx, requested_ctx, reaches_runner, keep_alive_left_s, warnings[], proposal{}}.

    `loaded`: modelos de /api/ps (name, context_length, size, size_vram, expires_at). `warnings`: lista de {code, text}.
    Sin modelo cargado no se inventa nada: effective_ctx None y el aviso «no_loaded»."""
    out: dict = {"model": model, "effective_ctx": None, "requested_ctx": requested_ctx, "reaches_runner": None,
                 "keep_alive_left_s": None, "warnings": [], "proposal": {}}
    entry = next((m for m in loaded or [] if model and (m.get("name") == model or m.get("model") == model)), None)
    if entry is None and len(loaded or []) == 1 and not model:
        entry = loaded[0]
    w = out["warnings"]
    if entry is None:
        w.append({"code": "no_loaded", "text": "El modelo no está cargado: no se puede leer su contexto real hasta la primera petición."})
        return out
    out["model"] = entry.get("name") or entry.get("model")
    eff = entry.get("context_length")
    eff = int(eff) if isinstance(eff, (int, float)) and eff > 0 else None
    out["effective_ctx"] = eff
    if eff is None:
        w.append({"code": "ctx_unknown", "text": "Esta versión de Ollama no informa del contexto del runner (/api/ps sin context_length)."})
    elif requested_ctx:
        out["reaches_runner"] = eff >= int(requested_ctx)
        if eff < int(requested_ctx):
            w.append({"code": "ctx_not_applied",
                      "text": f"Andromeda pide {int(requested_ctx)} tokens de contexto pero el modelo cargado tiene {eff}: la configuración no "
                              "llega al runner (otra app lo cargó antes o el servidor lo limita). Se aplica al recargar el modelo."})
    if eff is not None and mode == "agent" and eff < AGENT_MIN_CTX:
        w.append({"code": "agent_ctx_small",
                  "text": f"Contexto efectivo {eff} tokens: para tareas de agente con herramientas Ollama recomienda ≥ {AGENT_MIN_CTX}. "
                          "Con menos, el historial y los resultados se recortan antes."})
    left = _secs_left(entry.get("expires_at"), now)
    if left is not None:
        out["keep_alive_left_s"] = round(left)
        if left < 0 or left > 10 * 365 * 86400:
            pass                                          # «nunca caduca» (keep_alive -1) o fecha antigua: no se avisa
        elif left < 6 * 60 and left < APP_KEEP_ALIVE_S / 2:
            w.append({"code": "keep_alive_short",
                      "text": "El modelo caduca en menos de 6 minutos: otra app lo pidió con el keep_alive por defecto (5 min). Tras "
                              "una pausa se recargará y la primera respuesta tardará más."})
    kv = (kv_cache_type or "").strip().lower() or "f16"
    fa = str(flash_attention or "").strip().lower() in ("1", "true")
    prop = out["proposal"]
    prop["num_ctx"] = {"value": requested_ctx, "source": "memoria medida (context/numctx.py)"} if requested_ctx else None
    if kv == "f16":
        prop["kv_cache_type"] = {"value": "q8_0", "source": "documentación de Ollama: ~½ de memoria; sin medir en este equipo",
                                 "requires": "OLLAMA_FLASH_ATTENTION=1" if not fa else None, "apply": "manual (no se toca el servidor)"}
    if kv in ("q4_0",):
        w.append({"code": "kv_q4", "text": "Caché KV q4_0: ahorra memoria pero puede perder calidad en contexto largo."})
    if kv in ("q8_0", "q4_0") and not fa:
        w.append({"code": "kv_without_fa", "text": f"OLLAMA_KV_CACHE_TYPE={kv} sin flash attention: Ollama lo ignora y usa f16."})
    return out
