"""
multimodal.py — Análisis de imágenes con modelos vision de Andromeda.

POST /api/vision/analyze   → analizar una imagen con una pregunta
POST /api/vision/describe  → describir una imagen automáticamente
GET  /api/vision/models    → modelos instalados con visión declarada / medida en este equipo (NEW-13)
GET  /api/vision/profile   → mediciones guardadas (modelo, runtime, equipo, formatos, latencia, tokens)
POST /api/vision/measure   → medir de verdad un modelo instalado (DELETE ?model= la cancela)

Sugerencias de catálogo (NO equivalen a «soportado»: eso solo lo dice una medición): CATALOGO-GAMAS-01DIC — se calculan del
catálogo (modelos VIGENTES con visión, hasta dos por gama; core/model_gamas). LLaVA/BakLLaVA quedan como legado: funcionan si
están instalados, pero ya no se sugieren.

Uso desde la UI:
  El usuario arrastra/pega una imagen en el chat
  El frontend la convierte a base64
  Se envía como parte del ChatRequest (campo images=[])
  El backend detecta que hay imágenes y usa un modelo vision
"""

import logging
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
import httpx

logger = logging.getLogger("andromeda.multimodal")
router = APIRouter()

# NEW-13: SUGERENCIAS de catálogo para instalar, no una lista de modelos «soportados». Si un modelo ve imágenes en este equipo
# lo dice la medición (`core/vision_profile`), no su nombre.
def _sugerencias_vision() -> list[str]:
    from app.models import gamas as G
    from app.models.catalog import CATALOG
    out: list[str] = []
    por: dict[str, int] = {}
    vis = [m for m in G.vigentes(CATALOG) if "vision" in (m.get("tags") or []) and m.get("verified", True)]
    for m in sorted(vis, key=lambda m: (G.estado(m["name"]) != "medido", G.memoria_8k(m))):
        g = G.gama_de(m)
        if por.get(g, 0) < 2:
            por[g] = por.get(g, 0) + 1
            out.append(m["name"])
    return out[:6]


VISION_MODELS = _sugerencias_vision()


def _err(status: int, key: str, **extra) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": key.removeprefix("err."), "error_key": key, **extra})


# Puntos de acceso al runtime local configurado (los tests los sustituyen; no hay otro destino ni fallback a otro proveedor).
async def _ollama_get(base: str, path: str, timeout: float = 5.0) -> dict:
    async with httpx.AsyncClient(trust_env=False) as client:
        r = await client.get(f"{base}{path}", timeout=timeout)
        r.raise_for_status()
        return r.json()


async def _ollama_post(base: str, path: str, payload: dict, timeout: float = 60.0) -> dict:
    async with httpx.AsyncClient(trust_env=False) as client:
        r = await client.post(f"{base}{path}", json=payload, timeout=timeout)
        r.raise_for_status()
        return r.json()


async def _installed(base: str) -> set[str] | None:
    try:
        return {m.get("name", "") for m in (await _ollama_get(base, "/api/tags")).get("models", [])}
    except Exception:                                    # noqa: BLE001 — sin runtime: no se sabe qué hay instalado
        return None


async def _declared(base: str, model: str) -> bool | None:
    """Lo que declara el runtime (`/api/show`): True/False si publica capacidades; None si no dice nada o falla."""
    try:
        caps = [str(c).lower() for c in ((await _ollama_post(base, "/api/show", {"model": model}, 15.0)).get("capabilities") or [])]
    except Exception:                                    # noqa: BLE001
        return None
    return ("vision" in caps) if caps else None


async def _runtime(base: str) -> str:
    try:
        return "ollama/" + str((await _ollama_get(base, "/api/version", 3.0)).get("version") or "?")
    except Exception:                                    # noqa: BLE001
        return "ollama/?"


def _hw(request: Request) -> str:
    from app.providers.vision_profile import hw_key
    return hw_key(getattr(request.app.state, "hardware", None))


@router.get("/models")
async def get_vision_models(request: Request) -> JSONResponse:
    """Modelos instalados con su capacidad de visión declarada y medida en este equipo; el catálogo va aparte como sugerencia."""
    from app.providers import vision as _vis
    from app.providers import vision_profile as vp
    base = request.app.state.settings.ollama_base_url
    import asyncio
    installed, runtime = await asyncio.gather(_installed(base), _runtime(base))
    hw = _hw(request)
    medidos = {m.get("model") for m in vp.all_measurements()}
    models = []
    nombres = sorted(installed or [])
    # En paralelo: antes era un POST /api/show por modelo, uno tras otro (≈25 ms × N en la auditoría del 5-dic: 224 ms con 9 modelos).
    declarados = await asyncio.gather(*(_declared(base, n) for n in nombres))
    for name, dec in zip(nombres, declarados, strict=True):
        if not (dec or _vis.is_vision_model(name) or name in medidos):
            continue
        st = vp.status(name, declared=dec, runtime=runtime, hw=hw)
        models.append({"name": name, "installed": True, "declared": dec, "status": st["status"],
                       "measured": st["measured"], "name_hint": _vis.is_vision_model(name)})
    suggestions = [{"name": m, "installed": bool(installed and m in installed), "pull_cmd": f"ollama pull {m}",
                    "status": "unverified"} for m in VISION_MODELS]
    return JSONResponse(content={"models": models, "suggestions": suggestions, "vision_models": VISION_MODELS,
                                 "runtime": runtime, "hardware": hw, "runtime_reachable": installed is not None,
                                 "statuses": list(vp.STATUSES)})


@router.get("/profile")
async def get_vision_profile(request: Request) -> JSONResponse:
    """NEW-13: mediciones guardadas (sin imágenes ni textos), con el runtime y la huella del equipo de cada una."""
    from app.providers import vision_profile as vp
    return JSONResponse({"measurements": vp.all_measurements(), "hardware": _hw(request)})


_MEASURING: dict[str, object] = {}


@router.post("/measure")
async def measure_vision(request: Request) -> JSONResponse:
    """NEW-13: sonda real de visión (imagen generada aquí, color comprobado aparte) contra el runtime local configurado."""
    import asyncio

    from app.providers import vision_profile as vp
    try:
        body = await request.json()
    except Exception:                                    # noqa: BLE001
        body = {}
    model = str((body or {}).get("model") or "").strip()
    if not model:
        return _err(400, "err.vision_model_required")
    base = request.app.state.settings.ollama_base_url
    installed = await _installed(base)
    if installed is None:
        return _err(503, "err.vision_runtime_unreachable")
    if model not in installed:
        return _err(404, "err.vision_model_missing", pull_cmd=f"ollama pull {model}")
    if model in _MEASURING:
        return _err(409, "err.vision_busy")
    dec = await _declared(base, model)

    async def call(messages):
        d = await _ollama_post(base, "/api/chat", {"model": model, "messages": messages, "stream": False,
                                                  "options": {"temperature": 0, "num_predict": 16}}, 120.0)
        return (d.get("message") or {}).get("content", ""), {k: d[k] for k in ("eval_count", "prompt_eval_count") if k in d}
    from app.providers import single_model as _sm
    await _sm.ensure_logged(base, model, donde="sonda de visión")   # un solo LLM
    task = asyncio.ensure_future(vp.measure(call, model, runtime=await _runtime(base), hw=_hw(request), declared=dec))
    _MEASURING[model] = task
    try:
        rec = await task
    except asyncio.CancelledError:
        return _err(409, "err.vision_cancelled")
    finally:
        _MEASURING.pop(model, None)
    return JSONResponse({"measurement": rec, "status": "verified" if rec["measured_ok"] else "failed"})


@router.delete("/measure")
async def cancel_vision_measure(model: str) -> JSONResponse:
    """Cancela una medición en curso: no se guarda nada."""
    task = _MEASURING.pop(model, None)
    if task is not None and hasattr(task, "cancel"):
        task.cancel()
        return JSONResponse({"status": "cancelled"})
    return JSONResponse({"status": "idle"})


@router.post("/analyze")
async def analyze_image(request: Request) -> JSONResponse:
    """
    Analiza una imagen con una pregunta del usuario.

    Body: {"image": "base64 o data URI", "question": "...", "model": "qwen3-vl:8b" (opcional)}
    NEW-13: la imagen se sanea (formato por contenido, topes, re-codificación sin EXIF); el modelo debe estar instalado y no
    figurar como «sin visión» (declarado o medido aquí). No se cambia de modelo ni de proveedor por su cuenta.
    """
    from app.providers import vision_profile as vp
    from app.media.image_safety import ImageRejected, decode_b64, sanitize
    settings = request.app.state.settings
    body = await request.json()
    image_b64 = body.get("image", "")
    question = body.get("_question") or body.get("question") or "Describe esta imagen en detalle"
    model = body.get("model") or (VISION_MODELS[0] if VISION_MODELS else "qwen3-vl:8b")

    if not image_b64:
        return JSONResponse(status_code=400, content={"error_key": "err.image_required"})
    try:
        safe = sanitize(decode_b64(image_b64))
    except ImageRejected as exc:
        return _err(400, "err.vision_bad_image", detail=str(exc))
    base = settings.ollama_base_url
    installed = await _installed(base)
    if installed is not None and model not in installed:
        return _err(404, "err.vision_model_missing", pull_cmd=f"ollama pull {model}")
    dec = await _declared(base, model)
    runtime, hw = await _runtime(base), _hw(request)
    cap = vp.status(model, declared=dec, runtime=runtime, hw=hw)
    if cap["status"] in ("failed", "not_declared"):
        return _err(409, "err.vision_model_incompatible", capability=cap["status"])

    from app.providers import single_model as _sm
    await _sm.ensure_logged(base, model, donde="analizar imagen")   # un solo LLM
    try:
        d = await _ollama_post(base, "/api/chat", {
            "model": model,
            "messages": [{"role": "user", "content": question, "images": [safe.b64()]}],
            "options": {"temperature": 0.3, "num_predict": 1024},
            "stream": False,
        }, 60.0)
        response = (d.get("message") or {}).get("content", "")
        usage = {k: d[k] for k in ("eval_count", "prompt_eval_count", "total_duration") if k in d}
        return JSONResponse(content={
            "response": response,
            "model":    model,
            "question": question,
            "capability": cap["status"],
            "input": {"format": "image/" + safe.format.lower(), "width": safe.width, "height": safe.height,
                      "sanitized": safe.sanitized, "notes": safe.notes},
            "output": "text",
            "usage": usage or None,
        })
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 404:
            return _err(404, "err.vision_model_missing", pull_cmd=f"ollama pull {model}")
        from app.security.errors import public_error
        return public_error(exc, status=500, context="multimodal")  # CORE-06
    except Exception as exc:
        from app.security.errors import public_error
        return public_error(exc, status=500, context="multimodal")  # CORE-06


@router.post("/describe")
async def describe_image(request: Request) -> JSONResponse:
    """Describe automáticamente una imagen sin pregunta específica."""
    body = await request.json()
    if not isinstance(body, dict):
        return _err(400, "err.invalid_input")
    # Starlette guarda el cuerpo ya leído: se modifica el diccionario en caché para que analyze use la instrucción fija.
    body["_question"] = (
        "Describe esta imagen en detalle. Incluye: qué se ve, colores principales, "
        "texto visible si lo hay, y cualquier información relevante sobre el contexto."
    )
    return await analyze_image(request)
