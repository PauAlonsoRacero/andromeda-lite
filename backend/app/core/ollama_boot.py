"""Sondeo de Ollama del arranque (R6, 4-dic): resolución de URL, modelos, versión y warmup, FUERA del camino crítico del lifespan.

Extraído de `app/__init__.py` (presupuesto de tamaño); el comportamiento es el mismo."""
from __future__ import annotations

import logging
import os
from pathlib import Path

from app.core.background import spawn
from app.providers.warmup import warmup_models

logger = logging.getLogger("andromeda.startup")


async def sondear_ollama(app, settings, registry, hardware, fp, fp_dir) -> None:
    #     Así todo el código (chat, classifier, warmup) usa la URL correcta.
    from app.ollama_resolver import resolve_ollama_url
    working_url = await resolve_ollama_url(settings.ollama_base_url)
    if working_url:
        settings.ollama_base_url = working_url
        logger.info(f"  Ollama: {working_url} ✓")
        # Detectar modelos descargados para el fallback inteligente
        try:
            import httpx as _httpx
            async with _httpx.AsyncClient(trust_env=False) as _c:
                _tags_timeout = 0.5 if os.environ.get("ANDROMEDA_ENVIRONMENT") == "test" else 5.0
                _r = await _c.get(f"{working_url}/api/tags", timeout=_tags_timeout)
                if _r.status_code == 200:
                    _tags = _r.json().get("models", [])
                    _models = [m["name"] for m in _tags]
                    registry.set_available_models(_models, _tags)       # lista cruda: el arranque NO espera a `/api/show`
                    if os.environ.get("ANDROMEDA_ENVIRONMENT") != "test":

                        async def _refinar_modelos(_url: str = working_url, _raw: list[str] = _models) -> None:
                            """Segundo plano: filtra por capacidad (un `/api/show` por modelo) y comprueba la versión de Ollama."""
                            try:
                                from app.providers.tool_capabilities import filter_chat_models   # F50: fuera «decision»/embeddings
                                registry.set_available_models(await filter_chat_models(_url, _raw))
                            except Exception as _ef:                                   # noqa: BLE001
                                logger.debug(f"  filtro de modelos en segundo plano: {_ef}")
                            try:                                                       # §4.13: versión de Ollama frente a la tabla
                                from app.providers import ollama_compat as _oc
                                _ver = await _oc.fetch_version(_url)
                                try:
                                    from app.providers import memory_profile as _mp
                                    _mp.set_ollama_version(_ver if isinstance(_ver, str) else None)
                                except Exception:                                      # noqa: BLE001
                                    pass
                                for _w in _oc.assess(_ver)["warnings"]:
                                    logger.warning(f"  Ollama: {_w}")
                            except Exception as _ev:                                   # noqa: BLE001
                                logger.debug(f"  versión de Ollama en segundo plano: {_ev}")

                        spawn(_refinar_modelos(), name="refinar-modelos-ollama")
        except Exception as _e:
            logger.warning(f"  No se pudieron detectar modelos de Ollama: {_e}")
    else:
        # No se bloquea el arranque ni se llena el registro de errores: se espera en segundo plano
        # (espera creciente, hasta ~60 s). El backend NUNCA arranca Ollama; la app de escritorio solo lo hace con el ajuste «Arrancar Ollama» (SEC-11).
        logger.info("  Ollama: esperando a que esté listo (hasta 60 s)…")
        app.state.ollama_waiting = True

        async def _esperar_ollama() -> None:
            from app.ollama_resolver import wait_for_ollama
            try:
                url, modelos = await wait_for_ollama(settings.ollama_base_url)
                if not url:
                    logger.warning("  Ollama: no encontrado tras esperar; arráncalo y recarga la interfaz")
                    return
                settings.ollama_base_url = url
                try:
                    if os.environ.get("ANDROMEDA_ENVIRONMENT") != "test":
                        from app.providers.tool_capabilities import filter_chat_models
                        modelos = await filter_chat_models(url, modelos)
                    registry.set_available_models(modelos)
                except Exception as _e:                                   # noqa: BLE001
                    logger.debug(f"  modelos de Ollama tras la espera: {_e}")
                logger.info(f"  Ollama: {url} ✓ (listo tras esperar)")
                from app.platform_support import footprint as _fpw
                if _fpw.allows("warmup", Path(settings.memory_db_path).parent):      # NEW-49
                    spawn(warmup_models(registry=registry, ollama_url=url, hardware_tier=hardware.max_tier,
                                        vram_free_gb=hardware.total_vram_gb * 0.8))
            finally:
                app.state.ollama_waiting = False

        if os.environ.get("ANDROMEDA_ENVIRONMENT") != "test":          # en tests no hay Ollama: no se espera
            spawn(_esperar_ollama(), name="esperar-ollama")
        else:
            app.state.ollama_waiting = False
    if working_url:
        app.state.ollama_waiting = False
    # 7. Warmup modelos en background (NEW-49: no en el perfil de huella mínima), ya con la URL resuelta
    if fp.allows("warmup", fp_dir):
        spawn(warmup_models(
            registry=registry,
            ollama_url=settings.ollama_base_url,
            hardware_tier=hardware.max_tier,
            vram_free_gb=hardware.total_vram_gb * 0.8,
        ))
