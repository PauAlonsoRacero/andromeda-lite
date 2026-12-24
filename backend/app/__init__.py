"""
__init__.py — Factory de la aplicación FastAPI de Andromeda.
"""
from app.core.consteq import eq as _eq
from app.core.background import spawn
import asyncio
import logging
import os
import re
import sys
import time
from pathlib import Path
from contextlib import asynccontextmanager

try:
    import colorlog
except ImportError:
    colorlog = None
from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.middleware.cors import CORSMiddleware
from app.middleware_security import cors_origins, token_allowed_for
from fastapi.responses import JSONResponse

from app.config import Settings, settings as _resolved_settings, _resolve_config_paths
from app.middleware import RateLimitMiddleware, RequestIDMiddleware, SecurityHeadersMiddleware
from app.hardware.detector import HardwareDetector
from app.hardware.policy import PolicyEngine
from app.memory.store import SemanticMemoryStore
from app.mlops.tracker import MLOpsTracker
from app.execution.mcp_manager import MCPManager
from app.observability.metrics import MetricsCollector
from app.observability.store import TraceStore
from app.observability.tracer import AndromedalTracer
from app.routes.router_registry import include_routers
from app.middleware_security import (
    SecurityMiddleware, AuthGateMiddleware, CsrfGuardMiddleware, content_security_policy, csp_header_name, session_cookie_header,
    WebSocketGuardMiddleware, check_remote_config,
)
from app.specialists.registry import SpecialistRegistry
from app.providers.warmup import warmup_models


# ── Logging ────────────────────────────────────────────────────────────────────

def _configure_logging(level: int = logging.INFO) -> None:
    if colorlog is not None:
        handler = colorlog.StreamHandler()
        handler.setFormatter(
            colorlog.ColoredFormatter(
                "%(log_color)s%(levelname)-8s%(reset)s "
                "%(cyan)s%(name)s%(reset)s: %(message)s",
                log_colors={
                    "DEBUG": "white", "INFO": "green",
                    "WARNING": "yellow", "ERROR": "red", "CRITICAL": "bold_red",
                },
            )
        )
    else:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(levelname)-8s %(name)s: %(message)s"))
    root = logging.getLogger("andromeda")
    if not root.handlers:   # no duplicar handlers en reload
        root.addHandler(handler)
    root.setLevel(level)


# ── Lifespan ───────────────────────────────────────────────────────────────────

@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.started_at = time.time()
    import time as _time_fp0
    _fp_t0 = _time_fp0.perf_counter()               # NEW-49: duración medida del arranque
    # Settings — primera lectura de env vars / .env
    settings = Settings()
    # Resolver rutas de config para que funcionen en binario (.app/.exe) y Docker,
    # no solo cuando se arranca desde backend/ con uvicorn.
    _resolve_config_paths(settings)
    # CORE-06: esta es LA configuración: `app.config.settings` y `app.state.settings` son la misma instancia
    from app.config import set_active as _set_active
    _set_active(settings)

    # 9.8.1 · un único cliente HTTP para Ollama durante toda la vida de la aplicación
    from app.providers import ollama_http as _ollama_http
    _ollama_http.install()

    # Logging level según entorno
    log_level = logging.DEBUG if settings.environment == "development" else logging.INFO
    # En la app instalada, INFO: con DEBUG el registro de Windows se llenaba de
    # líneas (más de mil en una sesión corta) y escribir tiene su coste. Para
    # depurar: ANDROMEDA_LOG_LEVEL=DEBUG.
    import sys as _sys
    if getattr(_sys, "frozen", False):
        log_level = logging.INFO
    _forzado = os.environ.get("ANDROMEDA_LOG_LEVEL", "").upper()
    if _forzado in ("DEBUG", "INFO", "WARNING", "ERROR"):
        log_level = getattr(logging, _forzado)
    _configure_logging(log_level)
    logger = logging.getLogger("andromeda.startup")
    from app.core.data_owner import enforce_at_startup as _own_data     # AND-218: propietario único + rechazo de carpetas sincronizadas
    _own_data(logger)

    # C36 / F69: el CLI, la extensión y el servidor MCP descubren este backend por `runtime.json` (0600).
    # En los tests no se escribe salvo que se pida (ANDROMEDA_FORCE_RUNTIME=1).
    if os.environ.get("ANDROMEDA_ENVIRONMENT") != "test" or os.environ.get("ANDROMEDA_FORCE_RUNTIME") == "1":
        try:
            from app.cli_session import backend_owner
            _otro = backend_owner()
            if _otro:
                logging.getLogger("andromeda.startup").warning(
                    "Otro backend (pid %s, %s) está vivo sobre estos mismos datos: puede haber conflictos en SQLite.",
                    _otro.get("pid"), _otro.get("url"))
        except Exception:      # noqa: BLE001
            pass
        try:
            from app.cli_session import write_runtime_file
            write_runtime_file(app.state.session_token, int(os.environ.get("ANDROMEDA_PORT", "8000")),
                               version=app.version, instance_id=os.environ.get("ANDROMEDA_INSTANCE_ID", ""),
                               mode=os.environ.get("ANDROMEDA_MODE", "desktop"))
        except Exception as _e:      # el CLI es opcional: nunca impide arrancar
            logging.getLogger("andromeda.startup").warning("runtime.json no escrito: %s", _e)

    logger.info("=" * 60)
    logger.info(f"  Andromeda {app.version} arrancando...")
    logger.info("=" * 60)

    # 1. Hardware
    hardware = HardwareDetector().detect()
    app.state.hardware = hardware
    from app.providers.inference_tuning import set_current_hardware
    set_current_hardware(hardware)
    logger.info(
        f"  Hardware: T{hardware.max_tier} | "
        f"VRAM: {hardware.total_vram_gb:.1f}GB | "
        f"Accel: {hardware.acceleration}"
    )

    # 2. Policy Engine
    policy_engine = PolicyEngine(settings.hardware_policies_path)
    app.state.policy_engine = policy_engine
    policy = policy_engine.get_policy(hardware)
    app.state.policy = policy
    logger.info(f"  Política: T{policy.tier}, max_parallel={policy.max_parallel}")

    # 3. Specialists Registry
    # En el binario (.app/.exe), el specialists.yaml empaquetado es de SOLO
    # LECTURA y la ruta por defecto es relativa: las asignaciones de modelo no
    # persisten. Si hay una ruta escribible (carpeta de datos del usuario),
    # copiamos ahí el YAML la primera vez y trabajamos siempre con esa copia.
    _spec_path = settings.specialists_config_path
    _wpath = getattr(settings, "specialists_writable_path", "")
    if _wpath:
        import shutil
        try:
            wp = Path(_wpath)
            wp.parent.mkdir(parents=True, exist_ok=True)
            if not wp.exists():
                src = Path(settings.specialists_config_path)
                if src.exists():
                    shutil.copyfile(src, wp)
                    logger.info(f"  Specialists: copiado a ruta escribible {wp}")
            if wp.exists():
                _spec_path = str(wp)
        except Exception as exc:
            logger.warning(f"  Specialists: no se pudo preparar ruta escribible: {exc}")
    registry = SpecialistRegistry(_spec_path)
    app.state.registry = registry
    status = registry.get_status_summary()
    logger.info(f"  Registry: {status['active']}/{status['total']} activos")
    if status.get("pending", 0) > 0:
        logger.warning(f"  Pendientes: {status.get('pending_ids', [])}")

    # 4. Observabilidad
    store = TraceStore(settings.telemetry_db_path)
    await store.init()
    app.state.store  = store
    app.state.tracer = AndromedalTracer(store)
    app.state.metrics = MetricsCollector()

    # 5. MLOps
    mlflow_uri = settings.mlflow_tracking_uri if settings.mlflow_enabled else None
    app.state.mlops_tracker = MLOpsTracker(
        db_path=settings.mlops_db_path,
        mlflow_uri=mlflow_uri,
    )
    logger.info(
        f"  MLOps: db='{settings.mlops_db_path}' | "
        f"MLflow={'activo' if settings.mlflow_enabled else 'inactivo'}"
    )

    # 6. Settings ref (para los routes que la necesiten)
    app.state.settings = settings
    try:                                                    # UX-012: asignaciones manuales de «Configuración de LLM»
        from app.routes.power import restaurar as _restaurar_niveles
        _restaurar_niveles(app)
    except Exception as exc:                                # noqa: BLE001
        logger.warning(f"  Configuración de LLM: no se pudieron restaurar los niveles manuales: {exc}")
    from app.security.netpolicy import policy as _netpolicy
    _netpolicy.configure(settings)                  # modo «Sin red» y panel de conexiones
    try:                                            # N-06: los registros de diagnóstico de más de 14 días se borran
        from app.observability.diagnostics import purge_old_files as _purge_diag
        _purge_diag()
    except Exception:                               # noqa: BLE001 — la higiene nunca impide arrancar
        pass
    from app.chats.store import init_chat_store     # F53: conversaciones en SQLite
    init_chat_store(app, Path(settings.memory_db_path).parent)

    # 6b. (R6, 4-dic) Resolver la URL de Ollama que realmente funciona: FUERA del camino crítico del arranque. El sondeo, el
    #     filtro de modelos y el calentamiento corren en segundo plano; mientras tanto `app.state.ollama_waiting` es True
    #     (los endpoints que lo consultan ven «cargando» y reintentan). En tests se espera en línea (determinista).
    from app.platform_support import footprint as _fp
    _fp_dir = Path(settings.memory_db_path).parent
    app.state.ollama_waiting = True

    async def _sondear_ollama() -> None:
        from app.core.ollama_boot import sondear_ollama
        await sondear_ollama(app, settings, registry, hardware, _fp, _fp_dir)

    async def _sondear_ollama_seguro() -> None:
        try:
            await _sondear_ollama()
        except Exception as _exs:                                      # noqa: BLE001 — el sondeo nunca tumba el arranque
            logger.warning(f"  Ollama: sondeo inicial fallido: {_exs}")
            app.state.ollama_waiting = False

    app.state.ollama_probe_task = None
    if os.environ.get("ANDROMEDA_ENVIRONMENT") == "test":
        await _sondear_ollama_seguro()
    else:
        app.state.ollama_probe_task = spawn(_sondear_ollama_seguro(), name="sondeo-ollama")

    logger.info(f"  Listo en http://127.0.0.1:{settings.port}")


    # 7b. Vigilantes de la consola de diagnóstico (bloqueos del servidor, recursos, modelos cargados)
    try:
        from app.observability import tracing as _tracing
        from app.providers import single_model

        async def loaded_models():
            base_url = settings.ollama_base_url
            return await single_model.loaded(base_url) if base_url else {"llms": [], "embeddings": []}

        for _t in (_tracing.start_watchers(loaded_models) if _fp.allows("diag_watchers", _fp_dir) else []):
            app.state._trace_tasks = [*getattr(app.state, "_trace_tasks", []), _t]
    except Exception as _exc:                                     # noqa: BLE001
        logger.debug(f"vigilantes de diagnóstico: {_exc}")

    # 8. MCP Manager
    # Aseguramos que ANDROMEDA_WORKSPACE esté en el entorno para que los servidores
    # MCP (filesystem, git, sqlite) apunten al mismo workspace que el resto de la app.
    try:
        from app.core.workspace import get_workspace_root
        ws = str(get_workspace_root())
        os.makedirs(ws, exist_ok=True)
        os.environ.setdefault("ANDROMEDA_WORKSPACE", ws)
        logger.info(f"  Workspace MCP: {os.environ['ANDROMEDA_WORKSPACE']}")
    except Exception as exc:
        logger.warning(f"  No se pudo fijar ANDROMEDA_WORKSPACE: {exc}")

    # Claves de API de los servidores MCP: se cargan del almacén local ANTES de
    # inicializar el manager, para que los servidores que las necesitan puedan
    # conectar sin exigir variables de entorno exportadas a mano.
    from app.security import secrets_store
    secrets_store.init(Path(settings.memory_db_path).parent)

    # Ampliar el PATH del proceso: una app empaquetada (.app/.exe) arranca sin
    # el PATH del shell y no encuentra npx/uvx aunque estén instalados.
    from app.mcp import runtime_installer
    runtime_installer.ensure_path_in_environ()

    mcp_config = os.path.join(
        os.path.dirname(settings.specialists_config_path), "mcp_servers.yaml"
    )
    mcp_manager = MCPManager(config_path=mcp_config)
    app.state.mcp_manager = mcp_manager
    spawn(mcp_manager.initialize(), name="mcp-init")

    logger.info("  MCP: inicializando servidores en background...")

    # 9. Memoria semántica
    memory_db = settings.memory_db_path
    # El modelo de embeddings elegido (variable de entorno o biblioteca) se aplica YA al abrir el almacén;
    # sin elección, `ensure_semantic_memory` elige después el mejor instalado. Antes arrancaba siempre con
    # `nomic-embed-text` fijo y solo cambiaba más tarde.
    from app.memory.embedding_catalog import saved_choice as _embed_saved_choice
    memory_store = SemanticMemoryStore(
        db_path=memory_db,
        ollama_url=settings.ollama_base_url,
        embed_model=os.environ.get("ANDROMEDA_EMBED_MODEL") or _embed_saved_choice() or None,
    )
    app.state.memory_store = memory_store

    # P59: ejecuciones persistidas; lo que estaba activo al cerrar queda «interrumpido» (nunca «completado»)
    try:
        from app.platform_support.paths import data_dir
        from app.data.run_store import RunStore
        from app.eventlog import get_eventlog

        app.state.event_log = get_eventlog(data_dir())
        app.state.run_store = RunStore(app.state.event_log.path, legacy_path=Path(memory_db).parent / "runs.db")
        _n_int = app.state.run_store.recover_after_restart()
        if _n_int:
            logger.info(f"  Ejecuciones interrumpidas por el cierre anterior: {_n_int}")
    except Exception as _exc:                       # noqa: BLE001 — sin almacén de ejecuciones la app funciona igual
        app.state.run_store = None
        logger.warning(f"Almacén de ejecuciones no disponible: {_exc}")

    # Memoria por significado activada de base: si falta el modelo de
    # embeddings se descarga en segundo plano y se completan los recuerdos
    # existentes. En tests no se toca la red.
    if (getattr(settings, "environment", "") != "test" and os.environ.get("ANDROMEDA_ENVIRONMENT") != "test"
            and _fp.allows("semantic_download", _fp_dir)):
        from app.memory.semantic_setup import ensure_semantic_memory
        spawn(ensure_semantic_memory(settings, getattr(app.state, "memory_store", None)),
              name="semantic-memory")
    logger.info("  Memoria semántica: iniciada")

    # 9b. Perfil de memoria del usuario (bloque persistente que se inyecta en
    # los prompts y donde guardan tanto el usuario como el auto-extractor).
    # Sin esto, /api/memory/profile devolvía 503 y el auto-guardado no hacía nada.
    from app.memory.profile import MemoryProfile
    app.state.memory_profile = MemoryProfile(
        Path(memory_db).parent / "memory_profile.json"
    )
    logger.info("  Perfil de memoria: iniciado")

    # 9b-bis. RAG local: índice BM25 persistente sobre los documentos del usuario.
    from app.rag.bm25 import BM25Index
    app.state.rag_index = BM25Index(Path(memory_db).parent / "rag_index.json")
    logger.info(f"  RAG local: iniciado ({app.state.rag_index.stats()['chunks']} chunks)")

    # 9b-ter. Skills: capacidades reutilizables auto-descubiertas por descripción.
    from app.skills.loader import SkillRegistry
    _skills_dir = _find_skills_dir(settings)
    app.state.plugins_dir = _skills_dir.parent / "plugins"
    try:                                               # AD4 IN: lo que viaja en el producto llega a install_tx como «integrada/verificada»
        from app.installation.trust import build as _install_trust
        app.state.install_trust = _install_trust(_skills_dir.parent)
    except Exception as _exc:                          # noqa: BLE001 — sin listas, todo lo instalado cuenta como comunidad/local (más estricto)
        app.state.install_trust = {"builtin_ids": [], "verified": {}}
        logger.warning(f"  Confianza de instalación: sin listas ({_exc})")
    # R6 (4-dic): la carga de plugins activos + el escaneo/parseo de todos los SKILL.md salen del camino crítico del arranque.
    # El registro nace VACÍO (`defer=True`) y se rellena en segundo plano (hilo); mientras tanto `app.state.skills_loading` es
    # True y `GET /api/skills` lo informa. `reload`/`set_extra_dirs` están serializados por el candado del registro, así que
    # una recarga manual (activar un plugin) durante la carga es segura: la última gana y ambas parten del disco.
    app.state.skill_registry = SkillRegistry(
        _skills_dir, user_skills_dir=Path(memory_db).parent / "user_skills", defer=True)
    app.state.skills_loading = True

    def _cargar_skills_y_plugins() -> int:
        try:                                               # plugins activos: sus skills entran en el registro
            from app import plugins as _pl
            _extra = _pl.enabled_skill_dirs(app.state.plugins_dir, Path(memory_db).parent)
        except Exception as _exc:                          # noqa: BLE001 — sin plugins no se rompe el arranque
            logger.warning(f"  Plugins: no se pudieron cargar ({_exc})")
            _extra = []
        return app.state.skill_registry.set_extra_dirs(_extra)     # UNA sola construcción del registro (PERF-ARCH)

    async def _skills_en_segundo_plano() -> None:
        try:
            _n = await asyncio.to_thread(_cargar_skills_y_plugins)
            logger.info(f"  Skills: {_n} cargadas")
        except Exception as _exs:                          # noqa: BLE001
            logger.warning(f"  Skills: carga en segundo plano fallida ({_exs}); se reintenta al activar un plugin o recargar")
        finally:
            app.state.skills_loading = False

    app.state.skills_task = None
    if os.environ.get("ANDROMEDA_ENVIRONMENT") == "test" and os.environ.get("ANDROMEDA_SKILLS_BG") != "1":
        await _skills_en_segundo_plano()                   # tests: determinista (muchos leen el catálogo nada más arrancar)
    else:
        app.state.skills_task = spawn(_skills_en_segundo_plano(), name="carga-skills")

    # 9c. Framework de A/B testing (comparar modelos en producción)
    from app.mlops.ab_testing import ABTesting
    ab_path = Path(memory_db).parent / "ab_experiments.json"
    app.state.ab_testing = ABTesting(ab_path)
    logger.info("  A/B testing: iniciado")

    # 9d. Feedback de usuario (señal de calidad online 👍/👎)
    from app.mlops.feedback import FeedbackStore
    fb_path = Path(memory_db).parent / "feedback.json"
    app.state.feedback_store = FeedbackStore(fb_path)
    logger.info("  Feedback de usuario: iniciado")

    # 9e. Corpus de entrenamiento para Apolo (desactivado hasta que el usuario lo active)
    try:
        from app.mlops.training_corpus import TrainingCorpus
        app.state.training_corpus = TrainingCorpus(Path(memory_db).parent)
        logger.info(f"  Corpus de entrenamiento: {'activo' if app.state.training_corpus.is_enabled() else 'desactivado'}")
    except Exception as _exc:
        app.state.training_corpus = None
        logger.warning(f"  Corpus de entrenamiento no disponible: {_exc}")

    # 9e. Model Registry (versionado + promoción a producción)
    from app.mlops.registry import ModelRegistry
    reg_path = Path(memory_db).parent / "model_registry.json"
    app.state.model_registry = ModelRegistry(reg_path)
    logger.info("  Model Registry: iniciado")

    # 9f. Histórico de calidad (serie temporal + drift + SLO)
    from app.mlops.quality_history import QualityHistory
    qh_path = Path(memory_db).parent / "quality_history.json"
    app.state.quality_history = QualityHistory(qh_path)
    logger.info("  Histórico de calidad: iniciado")

    # Snapshot periódico de calidad (cada 5 min) mientras la app esté viva. CORE-05: medido y en pausa si nadie
    # usa la app (las métricas no cambian en reposo).
    def _quality_snapshot():
        m = app.state.metrics.get_summary()
        fb = app.state.feedback_store.stats() if getattr(app.state, "feedback_store", None) else {}
        app.state.quality_history.snapshot(m, fb.get("satisfaction"))

    def _quality_snapshot_loop():
        from app.core.periodic import run_every
        return run_every("instantanea_calidad", 300, _quality_snapshot)
    if _fp.allows("quality_snapshots", _fp_dir):
        app.state._quality_task = asyncio.create_task(_quality_snapshot_loop())

    # DBG-038: las terminales sin cliente se recogen solas (antes solo al crear/listar). Barata: sin pausa en reposo.
    if os.environ.get("ANDROMEDA_ENVIRONMENT") != "test":
        from app.execution.code_pty import HUB as _hub
        from app.core.periodic import run_every as _run_every
        app.state._pty_reap_task = asyncio.create_task(_run_every("pty_reap", 60, _hub.reap, pause_when_idle_s=0))

    # Tareas programadas (1.3): bucle en segundo plano mientras la app está abierta (no en los tests: se manejan a mano).
    from app.control_plane.schedules import init_schedules
    init_schedules(app, Path(settings.memory_db_path).parent)
    if os.environ.get("ANDROMEDA_ENVIRONMENT") != "test":
        app.state._schedule_task = asyncio.create_task(app.state.scheduler.loop())
        from app.platform_support import footprint as _fp_b                       # NEW-49: el perfil mínimo no arranca trabajos de fondo
        _fp_bg = _fp_b.allows("background_jobs", Path(settings.memory_db_path).parent)
        if _fp_bg:
            from app.memory import consolidation_job as _cj              # P15: consolidar la memoria en reposo
            app.state._consolidation_task = asyncio.create_task(_cj.loop(app))
            from app.control_plane import daily_report as _dr                     # NEW-44: como mucho un informe al día, a la hora configurada
            from app.core.periodic import run_every as _run_every_dr
            app.state._daily_report_task = asyncio.create_task(_run_every_dr("daily_report", 300, lambda: _dr.tick(app), pause_when_idle_s=0))
        if _fp_bg:
            from app.core.periodic import run_every as _re_wiki                # NEW-36: wiki nocturna (consentimiento, hora, 1/día)
            from app.memory import wiki as _wiki
            app.state._wiki_task = asyncio.create_task(_re_wiki("wiki_nocturna", 600, lambda: _wiki.nightly_tick(app), pause_when_idle_s=0))
            from app.memory import vector_index as _vi                          # AND-15: purga diaria de vectores caducados
            app.state._purge_task = _vi.start_purge_task(app)
            from app.artifacts.tools import store as _art_store            # ART2-020: la papelera de artefactos se purga a los 30 días
            app.state._art_trash_task = asyncio.create_task(
                _re_wiki("papelera_artefactos", 21600, lambda: _art_store().trash_purge(older_than_days=30), pause_when_idle_s=0))
            from app.routes.ad4_models import sweep_tick as _llama_sweep       # AD4 BE-03: cierra llama.cpp gestionado por inactividad (solo si está habilitado)
            app.state._llamacpp_sweep_task = asyncio.create_task(_re_wiki("llamacpp_sweep", 30, lambda: _llama_sweep(app), pause_when_idle_s=0))

    # 10. Project context placeholder
    app.state.project_context = None

    if not getattr(app.state, "read_only_reason", None) and os.environ.get("ANDROMEDA_ENVIRONMENT") != "test":
        from app.control_plane import doctor as _doctor             # NEW-67: esta versión arrancó bien (camino de vuelta tras una actualización)
        _doctor.record_good_start(Path(settings.memory_db_path).parent, str(app.version or ""))
        try:                                                # NEW-49: medición REAL del arranque para el perfil activo
            import time as _time_fp
            _fp.record_startup((_time_fp.perf_counter() - _fp_t0) * 1000, _fp.rss_bytes(), _fp_dir)
        except Exception:                                   # noqa: BLE001 — medir nunca impide arrancar
            pass

    logger.info(f"  Docs: http://127.0.0.1:{settings.port}/docs")
    logger.info("=" * 60)
    if _diagnostics_available():
        try:                                            # ADV-DIAG (temporal): reanuda «Diagnóstico avanzado» si quedó activo
            from app import advanced_diag as _advdiag   # ADV-DIAG
            _advdiag.startup(app)                       # ADV-DIAG
        except ImportError:                             # ADV-DIAG
            pass                                        # ADV-DIAG

    yield

    logger.info("Andromeda apagándose...")
    if _diagnostics_available():
        try:                                            # ADV-DIAG
            from app import advanced_diag as _advdiag_close  # ADV-DIAG
            _advdiag_close.shutdown()                   # ADV-DIAG
        except ImportError:                             # ADV-DIAG
            pass                                        # ADV-DIAG
    try:
        from app.observability import diagnostics as _diag_close
        _diag_close.flush()                        # PERF-2: el escritor con búfer no pierde líneas al cerrar
    except Exception:      # noqa: BLE001
        pass
    try:
        from app.execution.code_pty import HUB as _term_hub
        _term_hub.close_all()                      # PANE-02: ningún proceso huérfano al salir
        from app.execution import background as _bg
        _bg.stop_all()                             # HAR-A03: comandos del agente en segundo plano
        _jm = getattr(app.state, "agent_jobs", None)
        if _jm is not None and hasattr(_jm, "shutdown"):
            _jm.shutdown()                         # NEW-48: cerrar el servicio cancela sus tareas
    except Exception:      # noqa: BLE001
        pass
    try:
        from app.providers import ollama_http as _oh
        await _oh.close()
    except Exception:      # noqa: BLE001
        pass

    # Cerrar los servidores MCP: cada uno es un proceso hijo (npx/uvx) que, sin
    # esto, queda huérfano tras cerrar la aplicación.
    try:
        _mgr = getattr(app.state, "mcp_manager", None)
        if _mgr is not None:
            _n = await _mgr.disconnect_all()
            if _n:
                logger.info(f"  MCP: {_n} servidores cerrados")
    except Exception as _exc:
        logger.warning(f"  No se pudieron cerrar los servidores MCP: {_exc}")
    try:                                            # CORE-05: red de seguridad para cualquier MCP que no cerró solo
        from app.core import processes as _procs
        _procs.terminate_all(timeout=3.0, owner_prefix="mcp:")
    except Exception:                               # noqa: BLE001
        pass
    try:
        from app.cli_session import remove_runtime_files
        remove_runtime_files()
    except Exception:
        pass
    _st = getattr(app.state, "_schedule_task", None)
    if _st:
        _st.cancel()
    _ct = getattr(app.state, "_consolidation_task", None)
    if _ct:
        _ct.cancel()
    _dt = getattr(app.state, "_daily_report_task", None)
    if _dt:
        _dt.cancel()
    _rs = getattr(app.state, "run_store", None)
    if _rs is not None:
        try:
            _rs.close()
        except Exception:                           # noqa: BLE001
            pass
    event_log = getattr(app.state, "event_log", None)
    if event_log is not None:
        await asyncio.to_thread(event_log.close)
    from app.core.hooks import close_pool as close_hook_pool
    from app.routes.files import close_pool as close_file_pool

    close_hook_pool()
    close_file_pool()
    # Fugas de descriptores (28 nov): memory.db y summaries.db quedaban abiertos (3 fds cada uno con WAL) al apagar.
    for _cerrar in (getattr(getattr(app.state, "memory_store", None), "close", None), _close_summary_store):
        try:
            if _cerrar is not None:
                _cerrar()
        except Exception:                           # noqa: BLE001
            pass
    # Cancelar la tarea de snapshot de calidad y guardar una foto final.
    try:
        t = getattr(app.state, "_quality_task", None)
        if t:
            t.cancel()
        t = getattr(app.state, "_pty_reap_task", None)
        if t:
            t.cancel()
        t = getattr(app.state, "_art_trash_task", None)
        if t:
            t.cancel()
        t = getattr(app.state, "_llamacpp_sweep_task", None)
        if t:
            t.cancel()
        m = app.state.metrics.get_summary()
        fb = app.state.feedback_store.stats() if getattr(app.state, "feedback_store", None) else {}
        app.state.quality_history.snapshot(m, fb.get("satisfaction"))
    except Exception:
        pass


def _close_summary_store() -> None:
    """Cierra el almacén de resúmenes de conversación (routes/agent) si se llegó a abrir."""
    from app.routes import agent as _ar
    st, _ar._SUMMARIES = _ar._SUMMARIES, None
    if st is not None:
        st.close()


# ── App factory ────────────────────────────────────────────────────────────────


def _find_skills_dir(settings) -> Path:
    """Carpeta de las skills integradas.

    Antes se calculaba subiendo tres niveles desde este archivo. En desarrollo da
    <raíz>/config/skills, pero en la app empaquetada el código vive en otra
    carpeta y esa ruta no existe: las skills integradas NUNCA se cargaban en la
    app instalada ("0 skills · 0 integradas"), ni en macOS ni en Windows.
    """
    import sys as _sys
    candidatos = []
    if os.environ.get("ANDROMEDA_SKILLS_DIR"):
        candidatos.append(Path(os.environ["ANDROMEDA_SKILLS_DIR"]))
    spec = getattr(settings, "specialists_config_path", None) or os.environ.get("ANDROMEDA_SPECIALISTS_CONFIG_PATH")
    if spec:
        candidatos.append(Path(spec).resolve().parent / "skills")       # misma carpeta config/
    if getattr(_sys, "_MEIPASS", None):
        candidatos.append(Path(_sys._MEIPASS) / "config" / "skills")    # PyInstaller
    candidatos.append(Path(__file__).resolve().parent.parent.parent / "config" / "skills")  # desarrollo
    for c in candidatos:
        if c.is_dir() and any(c.iterdir()):
            return c
    return candidatos[-1]

def _diagnostics_available() -> bool:
    """Diagnóstico básico y avanzado visibles también en la app compilada; ANDROMEDA_DIAGNOSTICS=0 los retira de ella.

    Que se vean no graba nada: en la app compilada el registro empieza apagado y el contenido exige activarlo a propósito.
    """
    return not getattr(sys, "frozen", False) or os.getenv("ANDROMEDA_DIAGNOSTICS", "").strip().lower() not in {
        "0", "false", "off", "no",
    }


def create_app() -> FastAPI:
    # SEC-06 (G-019): la documentación interactiva y el esquema solo existen en desarrollo.
    _dev = os.environ.get("ANDROMEDA_ENVIRONMENT") == "development"
    check_remote_config()                 # V2-SEC-04: API abierta a la red sin inicio de sesión obligatorio = no arranca
    app = FastAPI(
        title="Andromeda API",
        version=_resolved_settings.app_version,
        description="Enterprise AI Orchestration Platform — local-first, hardware-aware.",
        lifespan=lifespan,
        docs_url="/docs" if _dev else None,
        redoc_url="/redoc" if _dev else None,
        openapi_url="/openapi.json" if _dev else None,
    )

    # CORS
    # Límite de peticiones DENTRO de la autenticación (10-nov): antes era la capa más externa y las escrituras rechazadas por
    # falta de token también gastaban el cubo de 127.0.0.1, así que una web ajena podía dejar al usuario sin poder escribir.
    # ANDROMEDA_RATE_LIMIT=0 solo lo pone el arnés e2e: un recorrido de 60 secciones supera 200 peticiones/min desde una sola IP.
    app.add_middleware(RateLimitMiddleware, enabled=os.environ.get("ANDROMEDA_RATE_LIMIT", "1").strip().lower() not in ("0", "off", "false"))
    app.add_middleware(SecurityMiddleware)
    app.add_middleware(WebSocketGuardMiddleware)     # V2-SEC-04: los WebSocket también pasan por red local + Host
    from app.routes import auth

    def resolve_user(request):
        return auth.current_user(request)

    app.add_middleware(AuthGateMiddleware, resolve_user=resolve_user)
    # F21/F43: token de sesión + Host/Origin + Content-Type en TODOS los routers.
    app.add_middleware(CsrfGuardMiddleware)
    app.add_middleware(
        CORSMiddleware,
        # SEC-06 (G-018): la interfaz se sirve desde el MISMO origen que la API, así que fuera de desarrollo no hace falta
        # CORS. Antes los puertos de Vite (5173/3000) estaban permitidos siempre y cualquier servidor local en ellos podía
        # leer el index.html con el token de sesión. Un origen extra solo entra si se configura a propósito.
        allow_origins=cors_origins(),
        # F42: la autenticación va en cabecera (Authorization), no en cookies;
        # sin credenciales y con métodos/cabeceras explícitos.
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "Authorization", "Accept",
                       "X-Andromeda-Token"],
    )

    # Security + rate limiting middleware
    app.add_middleware(SecurityHeadersMiddleware)
    app.add_middleware(RequestIDMiddleware)

    # SEC-05: límite de cuerpo sobre los bytes recibidos (también con Transfer-Encoding: chunked). Va por FUERA de todos los
    # middlewares que leen el cuerpo y por dentro de la caja negra, que así registra el 413.
    from app.security.body_limits import BodyLimitMiddleware
    app.add_middleware(BodyLimitMiddleware)
    # CORE-06: ninguna respuesta 5xx sale con trazas ni rutas internas, y todas llevan request_id
    from app.security.errors import ErrorScrubMiddleware
    app.add_middleware(ErrorScrubMiddleware)

    # Caja negra: lo MÁS EXTERNO (ve también lo que rechazan los demás middlewares)
    from app.observability import tracing as _tracing
    _tracing.install(app)
    from app.observability import diagnostics as _diag
    from app.security import pi_probe

    def report_external_probe(source, findings):
        _diag.log("seguridad", f"posible inyección en {source}", data={"señales": findings}, level="warn")

    pi_probe.set_detection_reporter(report_external_probe)

    # Latency header
    @app.middleware("http")
    async def add_latency_header(request, call_next):
        t = time.perf_counter()
        response = await call_next(request)
        response.headers["X-Andromeda-Latency-Ms"] = (
            f"{(time.perf_counter() - t) * 1000:.1f}"
        )
        return response

    # Global error handler — siempre JSON
    @app.exception_handler(Exception)
    async def global_error_handler(request, exc):
        # CORE-06: formato único (error_key + request_id); el detalle, saneado, solo en el registro.
        from app.security.errors import public_error
        return public_error(exc, key="err.internal", request=request, context=f"{request.method} {request.url.path}")

    # Solo desarrollo: Vite sirve su propio index.html (sin token inyectado).
    if os.environ.get("ANDROMEDA_ENVIRONMENT") == "development":
        @app.get("/api/session", include_in_schema=False)
        async def dev_session_token():
            return JSONResponse({"token": app.state.session_token},
                                headers={"Set-Cookie": session_cookie_header(app.state.session_token)})

    # Routers
    # Respuestas progresivas para escritorio. Se registra ANTES que el chat para
    # que /api/chat/jobs no lo capture ninguna ruta genérica de /api/chat.
    # Token aleatorio por arranque para reconocer las llamadas internas.
    import secrets as _secrets
    app.state.internal_token = _secrets.token_urlsafe(24)
    # F21: token de sesión por instancia. La UI lo recibe inyectado en el
    # index.html (mismo origen); una web ajena no puede leerlo.
    app.state.read_only_reason = None      # F60: texto si una migración falló
    app.state.session_token = (os.environ.get("ANDROMEDA_SESSION_TOKEN")
                               or _secrets.token_urlsafe(32))
    include_routers(app, diagnostics_available=_diagnostics_available())

    # ── Endpoint /metrics para Prometheus (texto de exposición estándar) ──────
    from fastapi.responses import PlainTextResponse

    @app.get("/metrics", include_in_schema=False)
    async def prometheus_metrics(request: Request):
        """Métricas en formato Prometheus. Lo scrapea un servidor Prometheus y
        Grafana las visualiza. Ver deploy/monitoring/.

        Exige el token de sesión como el resto (Authorization: Bearer, X-Andromeda-Token o cookie) salvo que la
        configuración diga lo contrario (`ANDROMEDA_METRICS_PUBLIC=1`, p. ej. un Prometheus en red privada)."""
        if os.environ.get("ANDROMEDA_METRICS_PUBLIC", "").strip().lower() not in ("1", "true", "yes"):
            import hmac
            expected = getattr(app.state, "session_token", None) or ""
            auth = request.headers.get("authorization", "")
            sent = (auth[7:].strip() if auth.lower().startswith("bearer ") else "") \
                or request.headers.get("x-andromeda-token", "") or request.cookies.get("andromeda_t", "")
            if not (sent and expected and _eq(sent, expected)):
                return JSONResponse(status_code=403, content={"error": "Token de sesión ausente o inválido."})
        from app.observability.prometheus import render_metrics
        try:
            summary = app.state.metrics.get_summary()
            tools = app.state.metrics.get_tool_summary()
        except Exception:
            summary, tools = {"total_requests": 0}, {}
        ab = None
        try:
            ab = app.state.ab_testing.export_metrics()
        except Exception:
            pass
        _ver = ""
        try:
            _ver = getattr(app.state.settings, "app_version", "") or getattr(app.state.settings, "version", "") or app.version or ""
        except Exception:
            pass
        return PlainTextResponse(render_metrics(summary, tools, ab, version=_ver))

    # Servir el frontend SolidJS compilado (para el modo app de escritorio)
    import sys as _sys
    if getattr(_sys, 'frozen', False):
        _base = os.path.dirname(_sys.executable)
    else:
        _base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    _frontend_dist = os.environ.get(
        'ANDROMEDA_FRONTEND_DIST',
        os.path.join(_base, 'frontend_dist')
    )
    if os.path.isdir(_frontend_dist):
        app.state.token_on_reads = True          # P32: la UI la sirve este backend → las lecturas de /api piden token
        app.mount("/assets", StaticFiles(directory=os.path.join(_frontend_dist, 'assets')), name="assets")

        # index.html SIEMPRE fresco: el navegador interno (WebView2 en Windows)
        # guarda caché por origen, y con el puerto fijo podía reutilizar el
        # index.html de una versión anterior, que apunta a su propia interfaz.
        # Los archivos de /assets llevan un hash en el nombre: esos sí se cachean.
        _sin_cache = {"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
                      "Pragma": "no-cache", "Expires": "0"}

        def _index_html(request: Request | None = None) -> HTMLResponse:
            """index.html con el token de sesión (F21), siempre fresco."""
            import html as _html
            with open(os.path.join(_frontend_dist, "index.html"), encoding="utf-8") as index:
                raw = index.read()
            headers = dict(_sin_cache)
            # SEC-06 (G-018): el token solo acompaña a una carga de la propia ventana. Una petición fetch/XHR lanzada
            # desde otro sitio recibe el HTML sin token ni cookie.
            # S-01: en el escritorio, desktop.py fija ANDROMEDA_BOOT_SECRET (el mismo valor que lleva `?v=` en la URL de su ventana). Un
            # proceso local cualquiera (curl, un script) ya no obtiene el token solo con pedir «/»: necesita ese secreto de arranque o la cookie
            # de sesión que la propia ventana ya recibió. Sin la variable (navegador de desarrollo, pruebas) nada cambia.
            _boot = os.environ.get("ANDROMEDA_BOOT_SECRET", "")
            _ok_boot = True
            if request is not None and _boot:
                import hmac as _hm
                _v = request.query_params.get("v", "")
                _ck = request.cookies.get("andromeda_t", "")
                _tok = getattr(app.state, "session_token", "") or ""
                _ok_boot = (bool(_v) and _hm.compare_digest(_v, _boot)) or (bool(_ck) and bool(_tok) and _hm.compare_digest(_ck, _tok))
            if _ok_boot and (request is None or token_allowed_for(request.headers)):
                meta = ('<meta name="andromeda-token" content="%s">'
                        % _html.escape(app.state.session_token, quote=True))
                raw = raw.replace("</head>", meta + "</head>", 1) if "</head>" in raw else meta + raw
                headers["Set-Cookie"] = session_cookie_header(app.state.session_token)   # P32: lecturas por <img>/<iframe>
            raw = _inject_first_paint(raw)                 # VIS-12: tema, diseño e idioma ya en el primer pintado
            csp = content_security_policy(raw)
            if csp:
                headers[csp_header_name()] = csp
            return HTMLResponse(raw, headers=headers)

        def _inject_first_paint(raw: str) -> str:
            """VIS-12 (G-064/066): sin esto el HTML llegaba sin clases y la interfaz pintaba un instante con el tema y el
            diseño por defecto antes de leer los ajustes (parpadeo). Se leen de ui_state.json (los mismos que guarda
            /api/uistate) y se ponen en <body class> y <html lang>. Solo valores de una lista cerrada: nada del archivo
            llega al HTML tal cual."""
            import json as _json
            try:
                base = Path(getattr(app.state.settings, "memory_db_path", "")).parent
                st = _json.loads((base / "ui_state.json").read_text(encoding="utf-8"))
            except Exception:                                  # noqa: BLE001 — sin ajustes guardados: valores por defecto
                st = {}
            tema = "light" if st.get("andromeda_theme") == "light" else "dark"
            # VIS-01: misma tabla que designClasses() en stores/settings.js. Sin ningún ajuste (instalación nueva) → 1.2;
            # con ajustes pero sin diseño guardado → 1.1 (instalación existente).
            clases = [f"theme-{tema}", "design-11", "design-12"]
            if st.get("andromeda_compact") is True:
                clases.append("compact")
            idioma = st.get("andromeda_lang") if st.get("andromeda_lang") in ("es", "en", "de", "zh", "fr", "ca") else None
            if "<body>" in raw:
                raw = raw.replace("<body>", f'<body class="{" ".join(clases)}" data-first-paint="server">', 1)
            if idioma:
                raw = re.sub(r'<html lang="[a-z]{2}"', f'<html lang="{idioma}"', raw, count=1)
            return raw

        @app.get("/", include_in_schema=False)
        async def serve_spa(request: Request):
            return _index_html(request)

        @app.get("/{path:path}", include_in_schema=False)
        async def serve_spa_catch_all(path: str, request: Request):
            if path in ("docs", "redoc", "openapi.json") or path.startswith("api/"):
                return JSONResponse(status_code=404, content={"error": True, "code": "NOT_FOUND"})   # SEC-06: no disfrazar un 404 de la API como la interfaz
            # API routes are handled before this catch-all
            file_path = os.path.realpath(os.path.join(_frontend_dist, path))
            # Sin salir de la carpeta de la interfaz ("../" en la ruta)
            if file_path.startswith(os.path.realpath(_frontend_dist) + os.sep) and os.path.isfile(file_path):
                return FileResponse(file_path)
            return _index_html(request)
    else:
        @app.get("/", tags=["Root"])
        async def root():
            return {"name": "Andromeda API", "version": _resolved_settings.app_version, **({"docs": "/docs"} if _dev else {})}

    return app
