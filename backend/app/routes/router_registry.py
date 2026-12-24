"""Registro HTTP de Andromeda en orden de resolución."""

import logging

from fastapi import FastAPI

from app.routes import (
    chat,
    health,
    models,
    traces,
    mcp as mcp_routes,
    context as context_routes,
    adr as adr_routes,
    alerts as alerts_routes,
    memory as memory_routes,
    multimodal as multimodal_routes,
    sandbox as sandbox_routes,
    files as files_routes,
    auth as auth_routes,
    edition as edition_routes,
)


def include_routers(app: FastAPI, *, diagnostics_available: bool) -> None:
    from app.routes import system_open as system_open_routes
    app.include_router(system_open_routes.router)
    from app.routes import browser as browser_routes
    app.include_router(browser_routes.router)           # PANE-03: política del visor integrado
    from app.routes import projects as projects_routes
    app.include_router(projects_routes.router)
    from app.routes import plugins as _plugins_routes
    app.include_router(_plugins_routes.router)
    from app.routes import imports as _imports_routes      # ECO-06: asistente de importación
    app.include_router(_imports_routes.router)
    from app.routes import egress as _egress_routes
    app.include_router(_egress_routes.router)   # AND-71: aprobación humana de salida
    from app.routes import art as art_routes
    app.include_router(art_routes.router)               # ART-01: artefactos docs/slides/design/data/whiteboard
    from app.routes import art_sheet as art_sheet_routes
    app.include_router(art_sheet_routes.router)         # ART2-012/013/018: /values (hoja) e /import (archivos reales)
    from app.routes import art_extra as art_extra_routes
    app.include_router(art_extra_routes.router)         # A5: diseño compartido, plantillas, página, comprobaciones, ramas
    from app.routes import art_collab as art_collab_routes
    app.include_router(art_collab_routes.router)        # ART2-006/008/009/010: bloques con id, diff/deshacer de revisión, comentarios, selección
    from app.routes import studio as studio_routes
    app.include_router(studio_routes.router)            # temas, marca, Blueprint, control visual y complementos de los entornos
    from app.routes import viz as viz_routes
    app.include_router(viz_routes.router)               # 1.2: gráficos del chat (datos, enlace, edición, exportación)
    from app.routes import chat_jobs as chat_jobs_routes
    app.include_router(chat_jobs_routes.router)
    from app.routes import improve as improve_routes
    app.include_router(improve_routes.router)     # 1.3: «Mejorar prompt»
    from app.routes import cc_goal as _cc_goal_routes
    app.include_router(_cc_goal_routes.router)       # CC-13: /api/goal (meta de la sesión)
    from app.routes import cc_review as _cc_review_routes
    app.include_router(_cc_review_routes.router)     # CC-15: /api/review (revisores sin contexto, solo lectura)
    from app.routes import cc_ui as _cc_ui_routes
    app.include_router(_cc_ui_routes.router)         # CC-16/17/27/28: /api/cc (estilos, teclas, línea de estado, worktree-include)
    from app.routes import suggest as suggest_routes
    app.include_router(suggest_routes.router)     # 1.3: sugerencias de seguimiento
    from app.routes import schedules as schedules_routes
    app.include_router(schedules_routes.router)   # 1.3: tareas programadas
    from app.routes import overview as overview_routes
    app.include_router(overview_routes.router)    # 1.3: resumen en audio
    from app.routes import cc_security as _cc_security_routes
    app.include_router(_cc_security_routes.router)   # C1: /api/cc/{hooks,safe-mode,config-precedence,permission-notes} (solo lectura)
    from app.routes import cc_context as _cc_context_routes
    app.include_router(_cc_context_routes.router)  # C3: contexto, subagentes, recetas y datos locales (CC-04/05/06/07/08/24/25)
    from app.routes import ad4_backends as _ad4_backends_routes
    app.include_router(_ad4_backends_routes.router)  # AD4 BE-01/02: /api/backends (perfiles, sondas, cadena)
    from app.routes import ad4_models as _ad4_models_routes
    app.include_router(_ad4_models_routes.supply_router, prefix="/api/models-supply")  # AD4 IN-06
    app.include_router(_ad4_models_routes.llamacpp_router, prefix="/api/llamacpp")  # AD4 BE-03 (apagado por defecto)
    from app.routes import ad4_decisions as _ad4_decisions_routes
    app.include_router(_ad4_decisions_routes.router)  # AD4 DC-01/03/05 (solo lectura)
    from app.routes import ad4_thresholds as _ad4_thresholds_routes
    app.include_router(_ad4_thresholds_routes.router)  # AD4 DC-04/06 (solo lectura)
    from app.routes import ad4_install as _ad4_install_routes
    app.include_router(_ad4_install_routes.router)  # AD4 IN-01..04
    from app.routes import ad4_installed as _ad4_installed_routes
    app.include_router(_ad4_installed_routes.router)  # AD4 IN-05/07
    from app.routes import ad4_codeindex as _ad4_codeindex_routes
    app.include_router(_ad4_codeindex_routes.router)  # AD4 IX-02/03
    app.include_router(chat.router,                prefix="/api/chat",    tags=["Chat"])
    app.include_router(models.router,              prefix="/api/models",  tags=["Models"])
    app.include_router(health.router,              prefix="/api/health",  tags=["Health"])
    app.include_router(traces.router,              prefix="/api/traces",  tags=["Traces"])
    from app.editions import feature_enabled as _fe
    if _fe("mlops_local"):  # MLOps avanzado solo en Pro
        from app.routes import mlops   # solo Pro: Lite ni lo carga ni lo empaqueta (docs/FRONTERA-LITE-PRO.md)
        app.include_router(mlops.router,           prefix="/api/mlops",   tags=["MLOps"])
    app.include_router(mcp_routes.router,          prefix="/api/mcp",     tags=["MCP"])
    app.include_router(context_routes.router,      prefix="/api/context", tags=["Context"])
    app.include_router(adr_routes.router,          prefix="/api/adr",     tags=["ADR"])
    app.include_router(alerts_routes.router,       prefix="/api/alerts",  tags=["Alerts"])
    app.include_router(memory_routes.router,       prefix="/api/memory",  tags=["Memory"])
    app.include_router(multimodal_routes.router,   prefix="/api/vision",  tags=["Vision"])
    app.include_router(sandbox_routes.router,      prefix="/api/sandbox", tags=["Sandbox"])
    app.include_router(files_routes.router,        prefix="/api/files",   tags=["Files"])
    from app.routes import routing as routing_routes
    app.include_router(routing_routes.router)            # P25/P34/P35: explicar el router y aprender
    from app.routes import runs as runs_routes
    app.include_router(runs_routes.router)               # P59: ejecuciones persistidas
    from app.routes import coordinator as coordinator_routes
    app.include_router(coordinator_routes.router)        # PMN-011..015: coordinador de proyecto (opt-in)
    from app.routes import incidents as incidents_routes
    app.include_router(incidents_routes.router)          # P52: incidentes (opt-in)
    from app.routes import security_settings as security_routes
    app.include_router(security_routes.router)          # P48: ajustes de seguridad por ámbitos
    from app.routes import documents as documents_routes
    app.include_router(documents_routes.router,    prefix="/api/documents", tags=["Documents"])
    from app.editions import feature_enabled as _fe_orch
    if _fe_orch("orchestration_multi"):  # explicación del plan multi-IA: solo Pro
        from app.routes import orchestra_eval as orchestra_eval_routes
        app.include_router(orchestra_eval_routes.router, prefix="/api/orchestra", tags=["Orchestra"])
    from app.routes import settings_routes
    app.include_router(settings_routes.router,     prefix="/api/settings", tags=["Settings"])
    try:
        settings_routes.apply_saved_language()
    except Exception:
        pass

    from app.editions import feature_enabled as _fe_lab
    if _fe_lab("fine_tuning"):  # Laboratorio de fine-tuning solo en Pro
        from app.routes import lab as lab_routes   # solo Pro
        app.include_router(lab_routes.router)  # lab.py ya lleva prefix="/api/lab"
    from app.routes import emergency as emergency_routes
    app.include_router(emergency_routes.router)   # 18.3: «detener todo»
    app.include_router(auth_routes.router)
    app.include_router(edition_routes.router,      prefix="/api/edition", tags=["Edition"])
    from app.routes import cloud_routes
    app.include_router(cloud_routes.router)  # ya lleva prefix="/api/cloud"
    from app.routes import updates as updates_routes
    app.include_router(updates_routes.router)  # ya lleva prefix="/api/updates"
    from app.routes import backup as backup_routes
    app.include_router(backup_routes.router)  # ya lleva prefix="/api/backup"
    from app.routes import status as status_routes
    app.include_router(status_routes.router)  # panel «Estado» (§4.13)
    from app.routes import storage as storage_routes
    app.include_router(storage_routes.router)  # panel «Almacenamiento»: desglose y limpieza
    from app.routes import sysmon as sysmon_routes
    app.include_router(sysmon_routes.router)  # panel «Sistema»: info, muestras en vivo y avisos
    from app.routes import security as security_routes
    app.include_router(security_routes.router)  # panel «Privacidad y seguridad»: estado real de cada control
    from app.routes import inference_health as inference_health_routes
    from app.routes import image_jobs as image_jobs_routes
    from app.routes import share as share_routes
    app.include_router(share_routes.router)          # 11.3: compartir chat como paquete local / HTML (sin subir nada)
    app.include_router(image_jobs_routes.router)     # 9.5: cola de generación de imágenes (proceso externo): /api/image-jobs
    app.include_router(inference_health_routes.router)  # 9.8.4: salud de la inferencia (/api/ps) + perfil de carga
    from app.routes import metrics as metrics_routes
    app.include_router(metrics_routes.router)  # 1.3: /api/metrics (ya lleva prefix)
    from app.routes import images as images_routes
    app.include_router(images_routes.router)   # 1.3: /api/images (ya lleva prefix)
    from app.routes import voice as voice_routes
    app.include_router(voice_routes.router)    # 1.3: /api/voice (ya lleva prefix)
    from app.core import support_report as _support_report
    from app.routes import support as support_routes
    _support_report.install()                  # §4.16-6: últimos avisos en memoria, para el informe de soporte
    app.include_router(support_routes.router)
    from app.routes import uistate as uistate_routes
    app.include_router(uistate_routes.router)  # ya lleva prefix="/api/uistate"
    from app.routes import chats as chats_routes
    app.include_router(chats_routes.router)    # F53: /api/chats (ya lleva prefix)
    from app.routes import agent as agent_routes
    async def start_agent_job(request, body):
        return await agent_routes.start_job_body(request, body)

    app.state.start_agent_job = start_agent_job
    app.include_router(agent_routes.router)    # §4.2: /api/agent (ya lleva prefix)
    from app.routes import session_events as session_events_routes
    app.include_router(session_events_routes.router)    # Fase 0.4: /api/session/{id}/events
    from app.routes import code as code_routes
    app.include_router(code_routes.router)     # 1.4 §7: /api/code (ya lleva prefix)
    from app.routes import codefiles as codefiles_routes
    app.include_router(codefiles_routes.router)   # PANE-04: archivos de la carpeta de Code
    from app.routes import network as network_routes
    app.include_router(network_routes.router)  # §4.16-5: /api/network (ya lleva prefix)
    from app.routes import search as search_routes
    app.include_router(search_routes.router)   # §4.23-2: /api/search (ya lleva prefix)
    from app.routes import ab as ab_routes
    app.include_router(ab_routes.router, prefix="/api/ab", tags=["AB-Testing"])
    from app.routes import feedback as feedback_routes
    app.include_router(feedback_routes.router, prefix="/api/feedback", tags=["Feedback"])
    from app.routes import registry as registry_routes
    app.include_router(registry_routes.router, prefix="/api/registry", tags=["Model-Registry"])
    from app.routes import rag as rag_routes
    app.include_router(rag_routes.router, prefix="/api/rag", tags=["RAG"])
    from app.routes import skills as skills_routes
    from app.routes import policy as policy_routes
    app.include_router(policy_routes.router, prefix="/api/policy", tags=["Policy"])
    from app.routes import rules as rules_routes
    app.include_router(rules_routes.router, prefix="/api/rules", tags=["Policy"])            # NEW-43: reglas en lenguaje llano
    from app.routes import commitments as commitments_routes
    app.include_router(commitments_routes.router, prefix="/api/commitments", tags=["Policy"])  # NEW-42: compromisos con terceros
    from app.routes import next_step as next_step_routes
    from app.core import next_step as _next_step
    app.include_router(next_step_routes.router, prefix="/api/next-step", tags=["Suggest"])  # NEW-02: siguiente paso (P7a)
    from app.routes import attention as attention_routes
    app.include_router(attention_routes.router)    # NEW-90: bandeja de atención (solo lectura)
    from app.routes import topic_map as topic_map_routes
    app.include_router(topic_map_routes.router)    # NEW-80: mapa de temas (solo lectura, opcional)
    _next_step.install()                                                                     # disparador post_tool (solo observa)
    from app.routes import skill_learning as skill_learning_routes
    app.include_router(skill_learning_routes.router, prefix="/api/skill-learning", tags=["Skills"])  # NEW-01/20/26/63: aprender con revisión
    from app.routes import research as research_routes
    app.include_router(research_routes.router, prefix="/api/research", tags=["Research"])
    app.include_router(skills_routes.router, prefix="/api/skills", tags=["Skills"])
    from app.routes import capabilities as _cap_routes
    app.include_router(_cap_routes.router, prefix="/api/capabilities", tags=["Skills"])   # r2: enrutado de capacidades
    from app.routes import workflows as workflows_routes
    app.include_router(workflows_routes.router, prefix="/api/workflows", tags=["Skills"])   # NEW-25/28/52: workflows tipados
    from app.routes import learning as learning_routes
    app.include_router(learning_routes.router, prefix="/api/learning", tags=["Skills"])     # NEW-27: aprendizaje en git local
    from app.routes import rooms as rooms_routes                                             # lote P5c · NEW-39: salas de agentes
    app.include_router(rooms_routes.router, prefix="/api/rooms", tags=["Agent"])
    from app.routes import analyses as analyses_routes                                       # lote P5c · NEW-51: análisis reproducibles
    app.include_router(analyses_routes.router, prefix="/api/analyses", tags=["Agent"])
    # lote P5a (NEW-11/32/65/53/45/36)
    from app.routes import memory_review as memory_review_routes
    app.include_router(memory_review_routes.router, prefix="/api/memory-review", tags=["Memory"])   # NEW-11: propuestas de revisión
    from app.routes import memory_mcp as memory_mcp_routes
    app.include_router(memory_mcp_routes.router, prefix="/api/memory-mcp", tags=["Memory"])         # NEW-32: memoria por MCP con clientes
    from app.routes import memory_seed as memory_seed_routes
    app.include_router(memory_seed_routes.router, prefix="/api/memory-seed", tags=["Memory"])       # NEW-65: sembrar la memoria
    from app.routes import wiki as wiki_routes
    app.include_router(wiki_routes.router, prefix="/api/wiki", tags=["Memory"])                     # NEW-36: wiki nocturna
    from app.routes import personas as personas_routes
    app.include_router(personas_routes.router, prefix="/api/personas", tags=["Agent"])               # NEW-53: perfiles de agente
    from app.routes import conventions as conventions_routes
    app.include_router(conventions_routes.router, prefix="/api/conventions", tags=["Projects"])     # NEW-45: convenciones de otros agentes
    from app.routes import customize as customize_routes
    app.include_router(customize_routes.router, prefix="/api/customize", tags=["Customize"])  # UX-004: Descubrir
    from app.routes import power as power_routes
    app.include_router(power_routes.router, prefix="/api/power", tags=["Power"])  # UX-012: Configuración de LLM
    from app.routes import environments as environments_routes
    app.include_router(environments_routes.router, prefix="/api/code/environments", tags=["Code"])  # entornos de Code
    from app.routes import code_threads as code_threads_routes
    app.include_router(code_threads_routes.router, prefix="/api/code/threads", tags=["Code"])     # HILOS-CODE: hilos de Code
    from app.routes import code_settings as code_settings_routes
    app.include_router(code_settings_routes.router)                                                # ajustes por capas y memoria de la carpeta
    from app.routes import code_review as code_review_routes
    app.include_router(code_review_routes.router)                                                  # «Revisión» por conversación e hilo
    from app.routes import code_lease as code_lease_routes
    app.include_router(code_lease_routes.router, prefix="/api/code", tags=["Code"])                  # ACC-03: reserva por carpeta
    from app.routes import code_commands as code_commands_routes
    app.include_router(code_commands_routes.router, prefix="/api/code", tags=["Code"])               # 22-dic: comandos «/» de la carpeta
    from app.routes import code_env_profiles as code_env_profiles_routes
    app.include_router(code_env_profiles_routes.router, prefix="/api/code/env-profiles", tags=["Code"])   # perfiles de entorno
    from app.routes import commands as commands_routes
    app.include_router(commands_routes.router, prefix="/api/commands", tags=["Commands"])
    from app.routes import save_file as save_file_routes
    app.include_router(save_file_routes.router, prefix="/api/save-file", tags=["Files"])
    from app.routes import components_health as comp_routes
    app.include_router(comp_routes.router, prefix="/api/components", tags=["Observability"])

    # Panel de diagnóstico: registra qué hace la aplicación por dentro. Apagado
    # por defecto; se activa desde el panel o con ANDROMEDA_DIAGNOSTICS=1.
    try:
        from app.routes import training as training_routes
        app.include_router(training_routes.router)
    except Exception as _exc:
        logging.getLogger("andromeda").warning(f"Rutas de entrenamiento no disponibles: {_exc}")

    if diagnostics_available:
        try:
            from app.routes import diagnostics as diag_routes
            app.include_router(diag_routes.router, tags=["Diagnostics"])
        except Exception as _exc:
            logging.getLogger("andromeda").warning(f"Panel de diagnóstico no disponible: {_exc}")
        try:                                                                    # ADV-DIAG (temporal, se quita antes de publicar la 1.2)
            from app import advanced_diag as _advdiag_routes                    # ADV-DIAG
            app.include_router(_advdiag_routes.router)                          # ADV-DIAG
        except ImportError:                                                     # ADV-DIAG
            pass                                                                # ADV-DIAG
    else:
        @app.get("/api/diagnostics", include_in_schema=False)
        async def diagnostics_unavailable():
            return {"available": False}
