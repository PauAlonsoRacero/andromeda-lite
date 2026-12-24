"""
models.py — Gestión de especialistas en runtime + escritura en YAML.

Endpoints:
  GET  /api/models           → todos los especialistas
  GET  /api/models/active    → solo activos y configurados
  GET  /api/models/status    → resumen + ping a Ollama
  PUT  /api/models/{id}      → actualizar modelo — persiste en specialists.yaml
  POST /api/models/{id}/test → probar que el modelo responde
  GET  /api/models/ollama    → modelos disponibles en Ollama ahora mismo
"""

from app.core.background import spawn
import logging
import time

import httpx
import yaml
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pathlib import Path
from pydantic import BaseModel

logger = logging.getLogger("andromeda.routes.models")

from app.providers.hardware_limits import memory_for_models as _memoria_para_modelos
from app.core.ollama_disk import con_rastro

router = APIRouter()


class UpdateModelRequest(BaseModel):
    model_name: str
    active: bool = True


@router.get("")
async def get_all_models(request: Request) -> JSONResponse:
    registry = request.app.state.registry
    specialists = registry.get_all()
    return JSONResponse(content={
        "specialists": [s.model_dump() for s in specialists],
        "total": len(specialists),
    })


@router.get("/active")
async def get_active_models(request: Request) -> JSONResponse:
    registry = request.app.state.registry
    hardware  = request.app.state.hardware
    active    = registry.get_eligible_for_tier(hardware.max_tier)
    from app.providers import model_class
    from app.providers.single_model import is_embedding

    installed = sorted(registry.available_models)
    eligible = [s.model_name for s in active if s.model_name in installed]
    models = list(dict.fromkeys([*eligible, *installed]))
    models = [name for name in models if not is_embedding(name) and not name.endswith(("-cloud", ":cloud"))]
    from app.artifacts.env_llm import provider_models      # 1.2: también los de servidores locales compatibles con OpenAI ya configurados
    models += [name for name in provider_models() if name not in models]
    profiles = model_class._load()
    return JSONResponse(content={
        "specialists": [s.model_dump() for s in active],
        "count": len(active),
        "hardware_tier": hardware.max_tier,
        "models": models,
        "classes": {name: model_class.classify(name, data=profiles) for name in models},
    })



@router.get("/status")
async def get_models_status(request: Request) -> JSONResponse:
    registry = request.app.state.registry
    settings = request.app.state.settings

    ollama_ok = False
    available_models = []
    try:
        from app.ollama_resolver import resolve_ollama_url
        working_url = await resolve_ollama_url(settings.ollama_base_url)
        if working_url:
            async with httpx.AsyncClient(trust_env=False) as client:
                resp = await client.get(
                    f"{working_url}/api/tags", timeout=5.0
                )
                if resp.status_code == 200:
                    ollama_ok = True
                    data = resp.json()
                    available_models = [m["name"] for m in data.get("models", [])]
    except Exception:
        logger.debug("error ignorado a propósito", exc_info=True)

    status = registry.get_status_summary()
    status["ollama_reachable"] = ollama_ok
    status["ollama_models"]    = available_models
    return JSONResponse(content=status)


@router.get("/ollama")
async def get_ollama_models(request: Request) -> JSONResponse:
    """Modelos disponibles en Ollama ahora mismo."""
    settings = request.app.state.settings
    from app.ollama_resolver import resolve_ollama_url
    working_url = await resolve_ollama_url(settings.ollama_base_url)
    if working_url:
        try:
            async with httpx.AsyncClient(trust_env=False) as client:
                resp = await client.get(f"{working_url}/api/tags", timeout=5.0)
                if resp.status_code == 200:
                    tags = resp.json().get("models", [])
                    models = [m["name"] for m in tags]
                    return JSONResponse(content={
                        "models": models,
                        "count": len(models),
                        "reachable": True,
                        "url": working_url,
                        "classes": await _model_classes(working_url, tags),
                        "disk_trace": await con_rastro(working_url, tags),
                    })
        except Exception:
            logger.debug("error ignorado a propósito", exc_info=True)
    return JSONResponse(content={"models": [], "count": 0, "reachable": False})


async def _model_classes(base: str, tags: list[dict]) -> dict:
    """BANCO-RAPIDO-CLASES: clase de cada modelo instalado (adaptado / compatible / solo_chat) con su origen y caducidad (digest de
    /api/tags). Las capacidades declaradas salen de la caché de /api/show (como mucho 3 s en total; sin ellas, «desconocido»)."""
    import asyncio
    from app.providers.tool_capabilities import model_capabilities
    from app.providers import model_class
    from app.platform_support import paths as _p
    out: dict = {}
    try:
        datos = model_class._load(_p.data_dir() / "model_profiles.json")
        nombres = [m.get("name") for m in tags if m.get("name")][:80]
        try:
            caps = await asyncio.wait_for(asyncio.gather(*(model_capabilities(base, n) for n in nombres), return_exceptions=True), 3.0)
        except Exception:                                   # noqa: BLE001
            caps = [None] * len(nombres)
        dig = {m.get("name"): m.get("digest") for m in tags}
        for n, c in zip(nombres, caps, strict=False):
            k = model_class.classify(n, None if isinstance(c, BaseException) else c, data=datos, digest=dig.get(n))
            out[n] = {kk: k.get(kk) for kk in ("class", "source", "date", "reason", "expired", "verify", "mode", "nativo", "rendimiento")}
    except Exception:                                       # noqa: BLE001 — la clase es informativa: nunca rompe la lista
        logger.debug("clases de modelo no disponibles", exc_info=True)
    return out


@router.put("/{specialist_id}")
async def update_model(
    specialist_id: str,
    body: UpdateModelRequest,
    request: Request,
) -> JSONResponse:
    """
    Actualiza el modelo de un especialista.
    Persiste el cambio en specialists.yaml para que sobreviva reinicios.
    """
    registry = request.app.state.registry
    settings = request.app.state.settings

    try:
        # Actualizar en memoria
        updated = registry.update_model(
            specialist_id=specialist_id,
            model_name=body.model_name,
            active=body.active,
        )

        # CRÍTICO: el motor de chat resuelve el modelo vía get_model_override().
        # Sin esto, ignora la asignación y usa el modelo por defecto del nivel
        # (p.ej. llama3.2:3b), fallando si el usuario no lo tiene descargado.
        try:
            if body.active and body.model_name:
                registry.set_model_override(specialist_id, body.model_name)
            elif not body.active:
                registry.set_model_override(specialist_id, None)
        except Exception as _exc:
            logger.warning(f"No se pudo fijar override: {_exc}")

        # Persistir en specialists.yaml (ruta escribible si está definida)
        _wpath = getattr(settings, "specialists_writable_path", "") or settings.specialists_config_path
        _save_to_yaml(
            specialist_id=specialist_id,
            model_name=body.model_name,
            active=body.active,
            config_path=_wpath,
        )

        return JSONResponse(content={
            "success": True,
            "specialist": updated.model_dump(),
            "persisted": True,
            "message": "Guardado en specialists.yaml — cambio permanente.",
        })
    except ValueError as exc:
        return JSONResponse(
            status_code=404,
            content={"error": True, "code": "NOT_FOUND", "message": str(exc)},
        )
    except Exception as exc:
        logger.error(f"Error guardando en YAML: {exc}")
        return JSONResponse(
            status_code=500,
            content={"error": True, "message": f"Error al guardar: {exc}"},
        )


def _save_to_yaml(specialist_id: str, model_name: str, active: bool, config_path: str):
    """Escribe el cambio de modelo directamente en specialists.yaml."""
    path = Path(config_path)
    if not path.exists():
        logger.warning(f"specialists.yaml no encontrado en {config_path}")
        return

    with path.open("r", encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}

    specialists = data.get("specialists", [])
    updated = False

    for spec in specialists:
        if spec.get("id") == specialist_id:
            spec["model_name"] = model_name
            spec["active"] = active
            # CRÍTICO: el motor de chat elige un NIVEL (low/mid/high/ultra) y
            # usa levels[nivel].model_name, no spec.model_name. Si solo
            # cambiáramos model_name, el chat seguiría usando el modelo por
            # defecto del nivel (p.ej. llama3.2:3b) y fallaría si no lo tienes.
            # En Lite (un modelo por IA) ponemos el modelo elegido en TODOS los
            # niveles, así siempre se usa el que el usuario asignó.
            levels = spec.get("levels")
            if isinstance(levels, dict):
                for lvl in levels.values():
                    if isinstance(lvl, dict):
                        lvl["model_name"] = model_name
            updated = True
            break

    # Si no existía en el YAML, añadirlo
    if not updated:
        specialists.append({
            "id": specialist_id,
            "model_name": model_name,
            "active": active,
        })

    data["specialists"] = specialists

    with path.open("w", encoding="utf-8") as f:
        yaml.dump(data, f, allow_unicode=True, default_flow_style=False, sort_keys=False)

    logger.info(f"specialists.yaml actualizado: {specialist_id} → {model_name} (active={active})")


@router.post("/{specialist_id}/test")
async def test_specialist(specialist_id: str, request: Request) -> JSONResponse:
    registry = request.app.state.registry
    settings = request.app.state.settings

    try:
        specialist = registry.get_by_id(specialist_id)
    except ValueError as exc:
        return JSONResponse(status_code=404, content={"error": True, "message": str(exc)})

    if specialist.model_name == "PENDIENTE_CONFIGURAR":
        return JSONResponse(status_code=400, content={
            "error": True,
            "code": "NOT_CONFIGURED",
            "message": "Asigna un modelo primero desde la pestaña Modelos.",
        })

    t_start = time.perf_counter()
    try:
        await __import__("app.providers.single_model", fromlist=["ensure_logged"]).ensure_logged(settings.ollama_base_url, specialist.model_name, donde="probar especialista")   # un solo LLM
        async with httpx.AsyncClient(trust_env=False) as client:
            resp = await client.post(
                f"{settings.ollama_base_url}/api/chat",
                json={
                    "model": specialist.model_name,
                    "messages": [
                        {"role": "system",  "content": specialist.system_prompt[:500]},
                        {"role": "user",    "content": "Responde en una frase: ¿cuál es tu especialidad?"},
                    ],
                    "options": {"temperature": 0.1, "num_predict": 80},
                    "stream": False,
                },
                timeout=30.0,
            )
            resp.raise_for_status()

        data      = resp.json()
        content   = data.get("message", {}).get("content", "")
        latency   = round((time.perf_counter() - t_start) * 1000, 0)

        return JSONResponse(content={
            "success": True,
            "specialist_id": specialist_id,
            "model_name": specialist.model_name,
            "response": content[:300],
            "latency_ms": latency,
        })

    except httpx.HTTPStatusError as exc:
        error = (
            f"Modelo '{specialist.model_name}' no encontrado. "
            f"Descárgalo con: ollama pull {specialist.model_name}"
            if exc.response.status_code == 404
            else f"HTTP {exc.response.status_code}"
        )
        return JSONResponse(status_code=503, content={
            "success": False, "specialist_id": specialist_id, "error": error,
        })
    except Exception as exc:
        return JSONResponse(status_code=503, content={
            "success": False, "specialist_id": specialist_id, "error": str(exc),
        })


@router.get("/kv")
async def kv_budget_info(request: Request, model: str) -> JSONResponse:
    """K1: caché KV por 1.000 tokens, de dónde sale (declarado / medido), pesos, contexto máximo del modelo y el que CABE en el
    presupuesto de GPU, más el num_ctx que se está usando de verdad (perfil de carga)."""
    from app.context.kv_budget import model_budget
    from app.providers.load_profile import PROFILES
    from app.ollama_resolver import ollama_url
    hw = getattr(request.app.state, "hardware", None)
    pres = float(getattr(hw, "total_vram_gb", 0) or 0) or None
    b = await model_budget(ollama_url(), model, pres)
    prof = PROFILES.get(model)
    return JSONResponse({"model": model, **b["kv"].as_dict(), "peso_gib": b["peso_gib"], "max_ctx_modelo": b["max_ctx"],
                         "cabe_ctx": b["cabe_ctx"], "presupuesto_gpu_gib": pres, "num_ctx_en_uso": prof.num_ctx if prof else None})


@router.get("/warm-status")
async def get_warm_status(request: Request) -> JSONResponse:
    """
    Retorna qué modelos están actualmente cargados en VRAM (calientes).
    Usa el endpoint /api/ps de Ollama.
    """
    from app.providers.warmup import check_warm_status
    settings = request.app.state.settings
    registry = request.app.state.registry
    loaded   = await check_warm_status(registry, settings.ollama_base_url)
    warm_ids = registry.get_warm_specialists()
    return JSONResponse(content={
        "loaded_in_vram": loaded,
        "configured_warm": warm_ids,
        "count_hot": len(loaded),
    })


async def refresh_available_models(app) -> list[str]:
    """Relee de Ollama los modelos instalados y reasigna los niveles de potencia (p. ej. tras descargar uno)."""
    try:
        from app.ollama_resolver import resolve_ollama_url
        url = await resolve_ollama_url(app.state.settings.ollama_base_url)
        if not url:
            return []
        async with httpx.AsyncClient(trust_env=False) as c:
            r = await c.get(f"{url}/api/tags", timeout=5.0)
        fichas = r.json().get("models", [])
        nombres = [m.get("name", "") for m in fichas if m.get("name")]
        if nombres:
            app.state.registry.set_available_models(nombres, fichas)
        return nombres
    except Exception as exc:                              # noqa: BLE001
        logger.debug(f"No se pudo refrescar la lista de modelos: {exc}")
        return []


@router.get("/levels/{specialist_id}")
async def get_specialist_levels(specialist_id: str, request: Request) -> JSONResponse:
    """
    Retorna los 4 niveles de potencia de un especialista y
    cuál se usaría con el hardware actual.
    """
    await refresh_available_models(request.app)       # lo recién descargado, ya visible
    registry = request.app.state.registry
    hardware = request.app.state.hardware

    try:
        registry.get_by_id(specialist_id)
    except ValueError as exc:
        return JSONResponse(status_code=404, content={"error": str(exc)})

    tiers = registry.get_tiers(specialist_id)
    if not tiers:
        return JSONResponse(content={
            "specialist_id": specialist_id,
            "levels": None,
            "message": "Este especialista no tiene sistema de niveles configurado",
        })

    current_model, current_level = registry.resolve_model_for_tier(
        specialist_id,
        hardware.max_tier,
        hardware.total_vram_gb * 0.8,
    )

    forced = registry.get_forced_level(specialist_id)
    _avail = getattr(registry, "_available_models", set()) or set()

    def _installed(model: str) -> bool:
        # Sin lista de Ollama (no arrancado) no se afirma nada: se trata como instalado.
        return (not _avail) or (model in _avail and not registry.is_non_chat_model(model))

    from app.core.linear_orchestrator import usable_levels
    usable = usable_levels(hardware, tiers)

    return JSONResponse(content={
        "specialist_id":  specialist_id,
        "hardware_tier":  hardware.max_tier,
        "vram_total_gb":  hardware.total_vram_gb,
        "active_model":   current_model,
        "active_level":   current_level,
        "forced_level":   forced,
        "auto_selection": forced is None,
        "levels": {
            name: {
                "model_name":      lv.model_name,
                "params_b":        lv.params_b,
                "vram_required_gb":lv.vram_required_gb,
                "min_tier":        lv.min_tier,
                "description":     lv.description,
                "installed":       _installed(lv.model_name),
                "available":       name in usable,
            }
            for name, lv in [("low", tiers.low), ("mid", tiers.mid),
                              ("high", tiers.high), ("ultra", tiers.ultra)]
            if lv
        },
    })


@router.put("/levels/{specialist_id}/force")
async def set_forced_level(specialist_id: str, request: Request) -> JSONResponse:
    """
    Fuerza un nivel específico para un especialista.
    Body: {"level": "low"|"mid"|"high"|"ultra"|null}
    null = volver a selección automática
    """
    registry = request.app.state.registry
    body = await request.json()
    level = body.get("level")  # None = automático

    try:
        registry.get_by_id(specialist_id)
    except ValueError as exc:
        return JSONResponse(status_code=404, content={"error": str(exc)})

    registry.set_forced_level(specialist_id, level)

    return JSONResponse(content={
        "success": True,
        "specialist_id": specialist_id,
        "forced_level": level,
        "mode": "automático" if level is None else f"forzado a {level}",
    })


@router.post("/unload")
async def unload_models(request: Request) -> JSONResponse:
    """
    Descarga modelos de la VRAM (los "apaga"). Útil al cambiar de IA: el modelo
    viejo debe dejar de estar caliente.

    Body opcional:
      {"models": ["mistral:7b", ...]}  → descarga esos modelos concretos
      {}  o  {"all": true}             → descarga todos los que estén cargados

    Implementación: Ollama descarga un modelo de VRAM con una petición de
    generación vacía y keep_alive=0.
    """
    import httpx
    settings = request.app.state.settings
    body = {}
    try:
        body = await request.json()
    except Exception:
        logger.debug("error ignorado a propósito", exc_info=True)

    targets = body.get("models") or []
    if not isinstance(targets, list):
        return JSONResponse(status_code=400, content={"error_key": "err.invalid_input"})
    # Si no se especifican, descargar todos los cargados ahora mismo
    if not targets:
        try:
            async with httpx.AsyncClient(trust_env=False) as client:
                r = await client.get(f"{settings.ollama_base_url}/api/ps", timeout=5.0)
                if r.status_code == 200:
                    targets = [m.get("name") or m.get("model") for m in r.json().get("models", [])]
        except Exception as exc:
            return JSONResponse(status_code=502, content={"error": f"No se pudo consultar Ollama: {exc}"})

    targets = [t for t in targets if t]
    unloaded = []
    async with httpx.AsyncClient(trust_env=False) as client:
        for model in targets:
            try:
                # keep_alive=0 → Ollama libera el modelo de VRAM inmediatamente
                await client.post(
                    f"{settings.ollama_base_url}/api/generate",
                    json={"model": model, "keep_alive": 0, "prompt": ""},
                    timeout=10.0,
                )
                unloaded.append(model)
            except Exception:
                logger.debug("error ignorado a propósito", exc_info=True)

    return JSONResponse(content={"success": True, "unloaded": unloaded})


@router.put("/warm/{specialist_id}")
async def set_warm(specialist_id: str, request: Request) -> JSONResponse:
    """
    Activa o desactiva el precalentamiento de un especialista.
    Body: {"warm": true|false}
    """
    from app.providers.warmup import warmup_models
    registry = request.app.state.registry
    hardware = request.app.state.hardware
    body = await request.json()
    warm = bool(body.get("warm", False))

    try:
        registry.get_by_id(specialist_id)
    except ValueError as exc:
        return JSONResponse(status_code=404, content={"error": str(exc)})

    registry.set_warm(specialist_id, warm)

    if warm:
        spawn(warmup_models(
            registry=registry,
            ollama_url=request.app.state.settings.ollama_base_url,
            hardware_tier=hardware.max_tier,
        ))

    return JSONResponse(content={
        "success": True,
        "specialist_id": specialist_id,
        "keep_warm": warm,
    })


@router.get("/catalog")
async def model_catalog(request: Request, q: str = "", quant: str = "Q4") -> JSONResponse:
    """
    Catálogo de modelos de Ollama para buscar y descargar.
    Cada modelo incluye: tier, VRAM estimada, GPUs de referencia,
    y — si se detecta tu hardware — velocidad estimada y si cabe en tu GPU.
    """
    from app.models.catalog import get_catalog, lookup_bandwidth

    # Detectar hardware del usuario (guardado al arranque)
    user_bandwidth = 0.0
    user_vram = 0.0
    try:
        hardware = request.app.state.hardware
        if hardware and hardware.gpus:
            gpu = hardware.gpus[0]  # GPU principal
            user_vram = gpu.get("vram_total_gb", 0.0)
            user_bandwidth = lookup_bandwidth(gpu.get("name", ""))
    except Exception:
        logger.debug("error ignorado a propósito", exc_info=True)

    from app.models import gamas as G                       # CATALOGO-GAMAS-01DIC: gama, estado (medido/sin medir/legado) y sustituto
    models = [{**m, **G.anotar(m)} for m in get_catalog(q, quant, user_bandwidth, user_vram)]
    return JSONResponse(content={
        "models": models,
        "hardware_detected": user_vram > 0,
        "user_vram_gb": user_vram,
        "user_bandwidth_gbs": user_bandwidth,
        "gamas": G.criterios(),
        "gama_equipo": G.gama_equipo(user_vram) if user_vram > 0 else None,
    })


# MOD-01: registro de descargas en app/core/model_pulls.py (una por modelo, cancelable, con velocidad y tiempo restante).
@router.post("/pull")
async def pull_model(request: Request) -> JSONResponse:
    """
    Descarga un modelo de Ollama (ollama pull). Body: {"model_name": "qwen2.5-coder:7b"}.
    Si ya se está descargando, devuelve esa misma descarga (sin duplicados).
    Progreso: GET /api/models/pulls · Cancelar: POST /api/models/pull/{id}/cancel.
    """
    from app.core import model_pulls
    body = await request.json()
    model_name = str(body.get("model_name", "")).strip()
    if not model_pulls.is_valid_pull_name(model_name):
        return JSONResponse(content={"error_key": "err.model_required"}, status_code=400)
    try:
        from ..ollama_resolver import resolve_ollama_url
        base_url = await resolve_ollama_url() or request.app.state.settings.ollama_base_url
    except Exception:                                          # noqa: BLE001
        base_url = request.app.state.settings.ollama_base_url
    async def _tras_descarga():                                # AD4 IN-06: además de refrescar, registra el modelo en el manifiesto
        r = await refresh_available_models(request.app)
        try:
            from app.routes.ad4_models import register_pull
            await register_pull(request.app, model_name)
        except Exception:                                      # noqa: BLE001 — el registro nunca rompe una descarga correcta
            pass
        return r
    job, nuevo = model_pulls.start(model_name, base_url, on_success=_tras_descarga)
    return JSONResponse(content={"id": job.id, "status": "descargando", "model": model_name, "new": nuevo,
                                 "job": job.public(), "message": f"Descarga de {model_name} iniciada."})


@router.get("/pulls")
async def list_pulls() -> JSONResponse:
    """MOD-01: todas las descargas (en curso y recientes), para que la interfaz las recupere al volver a la pantalla."""
    from app.core import model_pulls
    return JSONResponse({"pulls": model_pulls.listing(), "active": len(model_pulls.active())})


@router.post("/pull/{job_id}/cancel")
async def cancel_pull(job_id: str) -> JSONResponse:
    from app.core import model_pulls
    ok = model_pulls.cancel(job_id)
    return JSONResponse(status_code=200 if ok else 404, content={"cancelled": ok, **({} if ok else {"error_key": "err.not_found"})})


@router.get("/pull-progress/{model_name:path}")
async def pull_progress(model_name: str) -> JSONResponse:
    """Compatibilidad: progreso por nombre de modelo. pct 0-100, -1 = error o cancelada."""
    from app.core import model_pulls
    job = model_pulls.by_model(model_name)
    if not job:
        return JSONResponse(content={"status": "desconocido", "pct": 0, "total_mb": 0, "done_mb": 0})
    d = job.public()
    if job.status in ("error", "cancelled"):
        d["pct"] = -1
    return JSONResponse(content=d)


@router.post("/auto-classify")
async def auto_classify(request: Request) -> JSONResponse:
    """
    Dado un modelo (params o nombre), devuelve tier, VRAM, GPUs de referencia
    y — si hay hardware detectado — velocidad estimada y si cabe en tu GPU.
    Body: {"params_b": 7} o {"model_name": "qwen2.5-coder:7b"}
    """
    from app.models.catalog import classify_tier, estimate_vram, CATALOG, TIER_INFO, estimate_tokens_per_sec, lookup_bandwidth
    body = await request.json()
    params_b = body.get("params_b") or 0
    model_name = body.get("model_name") or ""
    if isinstance(params_b, bool) or not isinstance(params_b, (int, float)) or not isinstance(model_name, str):
        return JSONResponse(status_code=400, content={"error_key": "err.invalid_input"})

    # Si dan nombre, buscar en catálogo
    if model_name and not params_b:
        for m in CATALOG:
            if m["name"] == model_name:
                params_b = m["params_b"]
                break
        # Intentar extraer de "modelo:7b"
        if not params_b and ":" in model_name:
            suffix = model_name.split(":")[-1].lower().replace("b", "")
            try: params_b = float(suffix)
            except ValueError: params_b = 0

    vram = estimate_vram(params_b)
    tier = classify_tier(params_b, vram)
    info = TIER_INFO[tier]

    result = {
        "params_b": params_b,
        "vram_estimated_gb": vram,
        "tier": tier,
        "tier_name": info["name"],
        "tier_vram_range": info["vram_range"],
        "tier_desc": info["desc"],
        "gpus_desktop": info["gpus_desktop"],
        "gpus_laptop": info["gpus_laptop"],
    }

    # Datos según hardware del usuario
    try:
        hardware = request.app.state.hardware
        if hardware and hardware.gpus:
            gpu = hardware.gpus[0]
            user_vram = gpu.get("vram_total_gb", 0.0)
            bw = lookup_bandwidth(gpu.get("name", ""))
            if bw > 0:
                tps = estimate_tokens_per_sec(params_b, bw)
                result["est_tokens_per_sec"] = tps
            if user_vram > 0:
                result["fits_in_vram"] = vram <= user_vram
                result["vram_headroom_gb"] = round(user_vram - vram, 1)
    except Exception:
        logger.debug("error ignorado a propósito", exc_info=True)

    return JSONResponse(content=result)


@router.post("/bake-identity")
async def bake_identity(request: Request) -> JSONResponse:
    """
    Crea una variante del modelo con la identidad de Andromeda GRABADA dentro
    (vía Modelfile de Ollama). Mucho más difícil de saltar que un system prompt.
    Body: {"model_name": "qwen2.5-coder:7b",
           "topic": "ciberseguridad",          (opcional)
           "instructions": "...",               (opcional)
           "specialist_id": "generalist"}       (opcional, lee el rol guardado)
    Si se da topic (o un specialist_id con rol asignado), se hornea también
    la especialización y la variante lleva sufijo del topic.
    """
    import httpx
    import re
    from ..specialists.identity import ANDROMEDA_IDENTITY
    from ..specialists.custom_roles import get_role, build_specialization

    body = await request.json()
    model_name = body.get("model_name", "").strip()
    if not model_name:
        return JSONResponse(content={"error_key": "err.model_required"}, status_code=400)
    if model_name.endswith("-andromeda") or "-andromeda-" in model_name:
        return JSONResponse(content={"variant": model_name, "message": "Ya es una variante Andromeda."})

    topic = body.get("topic", "").strip()
    instructions = body.get("instructions", "").strip()

    # Si dan specialist_id y no topic explícito, leer el rol guardado
    specialist_id = body.get("specialist_id", "").strip()
    if specialist_id and not topic:
        role = get_role(specialist_id)
        if role:
            topic = role.get("topic", "")
            instructions = role.get("instructions", "")

    # Construir el system: identidad + (especialización si hay topic)
    system_parts = ANDROMEDA_IDENTITY
    if topic:
        system_parts += build_specialization(topic, instructions)
    system_line = system_parts.replace("\n", " ").replace('"', "'").strip()

    # Nombre de la variante: incluye el topic si lo hay (slug limpio)
    if topic:
        slug = re.sub(r"[^a-z0-9]+", "-", topic.lower()).strip("-")[:24]
        variant = f"{model_name}-andromeda-{slug}"
    else:
        variant = model_name + "-andromeda"

    modelfile = f'FROM {model_name}\nSYSTEM """{system_line}"""\nPARAMETER temperature 0.7\nPARAMETER top_p 0.9'

    try:
        from ..ollama_resolver import resolve_ollama_url
        base_url = await resolve_ollama_url()
    except Exception:
        base_url = request.app.state.settings.ollama_base_url

    async def do_create():
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(None, connect=15.0), trust_env=False) as client:
                async with client.stream("POST", f"{base_url}/api/create",
                                          json={"name": variant, "modelfile": modelfile}) as resp:
                    async for _ in resp.aiter_lines():
                        pass
        except Exception:
            logger.debug("error ignorado a propósito", exc_info=True)

    spawn(do_create(), name="model-create")

    msg = f"Creando {variant} con identidad grabada"
    if topic:
        msg += f" y especialización en «{topic}»"
    msg += ". Asígnalo a un especialista cuando termine."
    return JSONResponse(content={"variant": variant, "topic": topic or None, "message": msg})


# ── Pack de potencia ──────────────────────────────────────────────────────
# Un modelo por nivel de potencia, elegido según la memoria del equipo. Así la
# potencia automática tiene de dónde escoger sin que el usuario sepa de modelos.
# (Sustituye a /recommended-setup, que nadie usaba y sugería modelos antiguos.)
# CATALOGO-GAMAS-01DIC: generación nueva (qwen3→qwen3.5, gemma3→gemma4; core/model_gamas.SUCESORES); los tamaños salen del catálogo.
_PACK_NOMBRES = ("phi4-mini:3.8b", "qwen3.5:4b", "qwen3.5:9b", "gemma4:12b", "gpt-oss:20b", "gemma4:31b")


def _pack_modelos() -> dict[str, tuple[float, float]]:
    """nombre → (GB de descarga aproximados, GB de memoria a 8k) según el catálogo (estimaciones, no medidas)."""
    from app.models import gamas as G
    from app.models.catalog import CATALOG
    por = {m["name"]: m for m in CATALOG}
    return {n: (float(por[n].get("size_gb") or round(float(por[n]["params_b"]) * 0.65, 1)), G.memoria_8k(por[n]))
            for n in _PACK_NOMBRES if n in por}


def power_pack_for(memoria: float) -> dict:
    if memoria < 6:
        pack = {"low": "phi4-mini:3.8b", "mid": "qwen3.5:4b"}
    elif memoria < 12:
        pack = {"low": "phi4-mini:3.8b", "mid": "qwen3.5:4b", "high": "qwen3.5:9b"}
    elif memoria < 24:
        pack = {"low": "qwen3.5:4b", "mid": "qwen3.5:9b", "high": "gemma4:12b"}
    elif memoria < 40:
        pack = {"low": "qwen3.5:4b", "mid": "qwen3.5:9b", "high": "gpt-oss:20b"}
    else:
        pack = {"low": "qwen3.5:4b", "mid": "qwen3.5:9b", "high": "gpt-oss:20b", "ultra": "gemma4:31b"}
    return pack


@router.get("/recommend")
async def recommend_models(request: Request) -> JSONResponse:
    """MOD-02: recomendaciones por memoria medida y capacidades (chat, herramientas, visión, embeddings), con razones."""
    from app.models.recommend import recommend
    hw = getattr(request.app.state, "hardware", None)
    memoria, origen = _memoria_para_modelos(hw)
    instalados: set[str] = set()
    try:
        from app.ollama_resolver import resolve_ollama_url
        import httpx
        url = await resolve_ollama_url(request.app.state.settings.ollama_base_url)
        if url:
            async with httpx.AsyncClient(timeout=3, trust_env=False) as c:
                instalados = {m.get("name", "") for m in (await c.get(f"{url}/api/tags")).json().get("models", [])}
    except Exception:                                         # noqa: BLE001 — sin Ollama: recomendaciones igual
        pass
    bw = 0.0
    try:
        from app.models.catalog import lookup_bandwidth
        bw = float(lookup_bandwidth(str(getattr(hw, "gpu_name", "") or "")) or 0)
    except Exception:                                         # noqa: BLE001
        pass
    return JSONResponse(content=recommend(memoria, source=origen, bandwidth=bw, installed=instalados))


@router.get("/power-pack")
async def power_pack(request: Request) -> JSONResponse:
    """Pack recomendado para este equipo, con lo que ya está instalado."""
    memoria, origen = _memoria_para_modelos(getattr(request.app.state, "hardware", None))
    pack = power_pack_for(memoria)
    instalados = set(getattr(request.app.state.registry, "available_models", []) or [])
    niveles = []
    for nivel, modelo in pack.items():
        descarga, _ = _pack_modelos()[modelo]
        niveles.append({"level": nivel, "model": modelo, "download_gb": descarga,
                        "installed": modelo in instalados})
    return JSONResponse({
        "memory_gb": memoria, "memory_source": origen, "levels": niveles,
        "missing_download_gb": round(sum(n["download_gb"] for n in niveles if not n["installed"]), 1),
    })

@router.get("/role/{specialist_id}")
async def get_custom_role(specialist_id: str) -> JSONResponse:
    """Devuelve el rol/topic personalizado de un especialista."""
    from ..specialists.custom_roles import get_role
    role = get_role(specialist_id)
    return JSONResponse(content={"specialist_id": specialist_id, "role": role})


@router.put("/role/{specialist_id}")
async def set_custom_role(specialist_id: str, request: Request) -> JSONResponse:
    """
    Asigna un topic + instrucciones a un especialista, especializándolo.
    Body: {"topic": "ciberseguridad", "instructions": "Enfócate en pentesting..."}
    """
    from ..specialists.custom_roles import set_role
    body = await request.json()
    topic = body.get("topic", "").strip()
    instructions = body.get("instructions", "").strip()
    if not topic:
        return JSONResponse(content={"error_key": "err.topic_required"}, status_code=400)
    role = set_role(specialist_id, topic, instructions)
    return JSONResponse(content={"specialist_id": specialist_id, "role": role,
                                 "message": f"Especialista enfocado en: {topic}"})


@router.delete("/role/{specialist_id}")
async def clear_custom_role(specialist_id: str) -> JSONResponse:
    """Elimina el rol personalizado de un especialista."""
    from ..specialists.custom_roles import clear_role
    clear_role(specialist_id)
    return JSONResponse(content={"specialist_id": specialist_id, "message": "Rol personalizado eliminado"})


# ── Embeddings (apartado propio de la biblioteca: no cuentan como LLM) ────────────────────────────
@router.get("/embeddings")
async def embeddings_library(request: Request) -> JSONResponse:
    """Modelos de embeddings comparables, cuáles están instalados, cuál se usa y el comando para instalar cada uno."""
    from app.memory import embeddings as emb
    from app.memory.embedding_catalog import CATALOG, saved_choice
    base = request.app.state.settings.ollama_base_url
    try:
        instalados = await emb.EmbedClient(base).list_installed()
    except Exception:                                      # noqa: BLE001
        instalados = []
    store = getattr(request.app.state, "memory_store", None)
    activo = getattr(getattr(store, "embed", None), "model", None)
    nombres = {emb.base_name(n) for n in instalados}
    inst_set = {n.lower() for n in instalados}
    filas = []
    for c in CATALOG:
        con_etiqueta = ":" in c["id"]            # qwen3-embedding:4b solo cuenta como instalado si existe ESA etiqueta
        instalado = c["id"].lower() in inst_set if con_etiqueta else emb.base_name(c["id"]) in nombres
        en_uso = bool(activo) and (emb.full_name(activo) == emb.full_name(c["id"]) if con_etiqueta else emb.base_name(activo) == emb.base_name(c["id"]))
        filas.append({**c, "installed": instalado, "active": en_uso, "pull": f"ollama pull {c['id']}",
                      "prefixes": emb.spec_for(c["id"]).prefix_id != "none"})
    estado = store.embeddings_status() if store is not None and hasattr(store, "embeddings_status") else None
    return JSONResponse({"models": filas, "active": activo, "chosen": saved_choice(), "ollama_online": bool(instalados), "status": estado,
                         "note": "Tamaños aproximados. Cambiar de modelo reindexa la memoria sola en segundo plano."})


@router.put("/embeddings/active")
async def embeddings_set_active(request: Request) -> JSONResponse:
    """Elige el modelo de embeddings (debe estar instalado). `model: null` vuelve al automático."""
    import os

    from app.memory import embeddings as emb
    from app.memory.embedding_catalog import save_choice, valid_ids
    body = await request.json()
    model = (body.get("model") or "").strip() or None
    if model and model not in valid_ids():
        return JSONResponse(status_code=400, content={"error": "modelo de embeddings desconocido"})
    base = request.app.state.settings.ollama_base_url
    if model:
        instalados = await emb.EmbedClient(base).list_installed()
        if emb.choose_model(instalados, forced=model) is None:
            return JSONResponse(status_code=409, content={"error": f"«{model}» no está instalado", "pull": f"ollama pull {model}"})
    if model:
        # Comprobación real ANTES de guardar: si el modelo no devuelve vectores, no se cambia nada.
        elegido = emb.choose_model(instalados, forced=model) or model
        prueba = emb.EmbedClient(base, elegido)
        vec = await prueba.embed_one("prueba de embeddings", "query")
        if vec is None:
            return JSONResponse(status_code=502, content={"error": f"«{model}» no devuelve vectores: {prueba.last_error or 'sin respuesta de Ollama'}",
                                                          "hint": "Actualiza Ollama (los embeddings de qwen3 necesitan una versión reciente) o prueba otro modelo."})
    save_choice(model)
    if model:
        os.environ["ANDROMEDA_EMBED_MODEL"] = model
    else:
        os.environ.pop("ANDROMEDA_EMBED_MODEL", None)
    store = getattr(request.app.state, "memory_store", None)
    activo = None
    if store is not None:
        activo = await store.select_model()
        spawn(store.backfill_embeddings())                  # reindexa en segundo plano
    return JSONResponse({"ok": True, "active": activo, "reindexando": store is not None})


@router.get("/embeddings/status")
async def embeddings_status(request: Request) -> JSONResponse:
    """Estado ligero para el sondeo de la biblioteca: modelo, dimensión, pendientes de reindexar y error actual."""
    store = getattr(request.app.state, "memory_store", None)
    if store is None or not hasattr(store, "embeddings_status"):
        return JSONResponse({"status": None})
    return JSONResponse({"status": store.embeddings_status()})


# ── NEW-50: asistente único de instalación (plan con órdenes exactas → aprobación por huella → ejecución con registro) ──
def _wz_err(exc) -> JSONResponse:
    code = {"err.setup_not_found": 404, "err.setup_not_approved": 409, "err.setup_busy": 409}.get(exc.key, 400)
    return JSONResponse(status_code=code, content={"error": "setup", "error_key": exc.key})


async def _wz_body(request: Request) -> dict:
    try:
        b = await request.json()
    except ValueError:
        b = {}
    return b if isinstance(b, dict) else {}


@router.get("/setup")
async def setup_detect(request: Request) -> JSONResponse:
    """NEW-50: detecta hardware, Ollama y modelos instalados; recomienda con coste en disco/RAM y enseña el registro de lo instalado."""
    import httpx

    from app.core import setup_wizard as sw
    st = request.app.state
    tags = None
    try:
        async with httpx.AsyncClient(timeout=3.0, trust_env=False) as c:
            r = await c.get(f"{st.settings.ollama_base_url.rstrip('/')}/api/tags")
            tags = r.json() if r.status_code == 200 else None
    except Exception:                                                  # noqa: BLE001 — caído = dato
        tags = None
    det = sw.detect(getattr(st, "hardware", None), tags)
    mem = getattr(getattr(st, "hardware", None), "total_vram_gb", 0) or getattr(getattr(st, "hardware", None), "ram_total_gb", 0) or 0
    return JSONResponse({**det, "suggestions": sw.suggest(float(mem), det["installed_models"]) if mem else [],
                         "log": sw.read_log(), "uninstall": sw.uninstall_plan()})


@router.post("/setup/plan")
async def setup_plan(request: Request) -> JSONResponse:
    """NEW-50: {steps: [{kind: model|package|mcp, target, pm?, cost?}]} → pasos con la orden exacta y su huella. No ejecuta nada."""
    from app.core import setup_wizard as sw
    try:
        return JSONResponse(sw.plan((await _wz_body(request)).get("steps")))
    except sw.WizardError as exc:
        return _wz_err(exc)


@router.get("/setup/{wid}")
async def setup_get(wid: str) -> JSONResponse:
    from app.core import setup_wizard as sw
    w = sw.get(wid)
    return JSONResponse(w) if w else JSONResponse(status_code=404, content={"error": "setup", "error_key": "err.setup_not_found"})


@router.post("/setup/{wid}/run")
async def setup_run(wid: str, request: Request) -> JSONResponse:
    """NEW-50: ejecuta los pasos aprobados ({approved: [huellas]}). Sin TODAS las huellas pendientes → 409, nada se descarga."""
    from app.core import setup_wizard as sw
    try:
        return JSONResponse(await sw.run(wid, (await _wz_body(request)).get("approved") or [], sw.real_executors(request.app)))
    except sw.WizardError as exc:
        return _wz_err(exc)


@router.post("/setup/{wid}/cancel")
async def setup_cancel(wid: str) -> JSONResponse:
    from app.core import setup_wizard as sw
    return JSONResponse({"cancelled": sw.cancel(wid)})


@router.post("/setup/uninstall")
async def setup_uninstall(request: Request) -> JSONResponse:
    """NEW-50: deshace lo registrado por el asistente ({approved: [huellas de desinstalación]}, opcional {wizard})."""
    from app.core import setup_wizard as sw
    b = await _wz_body(request)
    return JSONResponse(await sw.uninstall(b.get("approved") or [], sw.real_executors(request.app),
                                           wizard=str(b["wizard"]) if b.get("wizard") else None))
