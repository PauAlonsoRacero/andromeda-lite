"""selftest_coverage.py — contabilidad de cobertura: qué operaciones de la API se han probado, cuáles se omiten a propósito y por qué,
y cuáles quedan sin cubrir. Más: barrido de GET con parámetros y prueba de robustez con cuerpos vacíos (siempre 4xx, nunca 5xx)."""
from __future__ import annotations

import re
import time
from collections import defaultdict

import httpx

from app.diagnostics.selftest import FAIL, OK, WARN, Skip
from app.diagnostics.selftest_steps import Ctx

# Operaciones que la Prueba NO ejecuta jamás, con el motivo (acciones destructivas, que abren ventanas, que salen a internet con cuenta, etc.)
OMITIDAS = [
    (r"/api/emergency/stop", "parada de emergencia: cortaría la propia prueba"),
    (r"/api/system/open-url|/api/storage/open-folder|/api/code/pick-folder|/api/files/open-in", "abre ventanas/navegador del sistema"),
    (r"/api/backup/(import|restore)", "restaurar una copia sobrescribiría los datos reales"),
    (r"/api/backup/export", "genera una copia completa de los datos"),
    (r"/api/(auth|cloud)/", "cuenta/inicio de sesión: modifica credenciales"),
    (r"/api/storage/(delete-model|empty-trash|prune-backups)|/api/files/storage/clean", "borrado masivo de datos del usuario"),
    (r"/api/models/(pull|unload|bake-identity|auto-classify)|/api/mcp/install-runtime|/api/sandbox/install|/api/voice/(model|tts)/install", "descarga/instala componentes pesados"),
    (r"/api/memory$|/api/memory/purge-sensitive|/api/context$|/api/traces$|/api/network/log$|/api/diagnostics/events$|/api/diagnostics/files$", "borra datos reales de golpe"),
    (r"/api/diagnostics/selftest", "es la propia Prueba"),
    (r"/api/files/restore|/api/files/checkpoints/.*/restore|/api/code/folders/.*/checkpoints/.*/restore|/api/session/.*/rewind", "restaura estados anteriores sobre datos reales"),
    (r"/api/images/generate|/api/image-jobs/jobs$|/api/research/start|/api/chat/benchmark|/api/vision/|/api/agent/reliability$", "consume mucho GPU/tiempo o requiere un archivo concreto (se prueba solo su estado)"),
    (r"/api/voice/(transcribe|speak)", "requiere audio/voz instalada (se prueba solo su estado)"),
    (r"/api/mcp/(call|chat)|/api/mcp/imported|/api/mcp/changes|/api/mcp/keys|/api/mcp/servers/", "ejecuta servidores MCP externos del usuario"),
    (r"/api/share/(export|import)|/api/support/(export|save)|/api/save-file", "escribe archivos fuera de la carpeta de datos"),
    (r"/api/chat$|/api/chat/jobs|/api/agent/jobs$", "se cubre con los escenarios de chat y agente"),
    (r"/api/schedules/.*/run|/api/schedules/.*/grant", "ejecutaría una tarea programada real"),
    (r"/api/memory/profile/file", "reescribe archivos de perfil con IA"),
    (r"/api/agent/instructions|/api/files/root|/api/memory/profile$", "sobrescribe o borra ajustes/instrucciones/perfil reales del usuario (solo se lee)"),
    (r"/api/agent/trust", "cambia la confianza del agente (permisos de escritura)"),
    (r"/api/models/warm/", "cambia el precalentamiento de modelos del usuario"),
    (r"/api/search/consent", "revoca el consentimiento de búsqueda del usuario"),
    (r"/api/training$|/api/training/export", "borra o exporta datos de entrenamiento del usuario"),
    (r"/api/voice/(model|tts)$|/api/voice/tts/voice/", "desinstala voces/modelos de voz del usuario"),
    (r"/api/system/stream", "flujo SSE infinito (se prueba el estado puntual)"),
    (r"/api/plugins/install|/api/mcp/directory/.*/add", "descarga un plugin de internet o añade un conector del usuario"),
    (r"^/api/plugins/\{plugin_id\}$", "desinstalar borra un plugin instalado por el usuario (se prueba solo la ficha)"),
    (r"/api/mcp/cli/run", "ejecuta una CLI real del usuario (se prueba el sandbox con /api/mcp/cli/selftest)"),
    (r"/api/memory/consolidate", "reorganiza la memoria real del usuario (deshacible; se prueba en tests/test_p14_p15_bloques.py)"),
    (r"/api/routing/feedback", "registra o borra el aprendizaje real del router (se prueba en tests/test_p23_p35_router.py)"),
    (r"/api/adr/generate", "genera un documento con el modelo cargado (se prueba en tests de ADR)"),
    (r"/api/incidents$", "registra un incidente real del usuario (se prueba en tests/test_p52_mantenimiento.py)"),
    (r"/api/research/batch/", "lanza investigación real con modelo y red (se prueba en tests/test_p73_lotes.py)"),
    (r"/api/agent/plan/decision|/api/code/folders/.*/(changes/.*/review|rewind/)|/api/code/session/(redact|transcript)", "decide sobre un plan/cambio/sesión real del usuario (se prueba en tests/test_v10_code04_plan.py, code06, code07 y code09)"),
    (r"/api/code/rewind-queue/", "guarda/borra la cola de rehacer de una conversación real del usuario (se prueba en tests/test_v10_code07_cola_rehacer.py)"),
    (r"/api/art(/|$)|/api/art\b", "crea/modifica/restaura artefactos del usuario (se prueba en tests/test_v10_art*.py)"),
    (r"/api/imports/|/api/plugins/marketplaces|/api/plugins/\{plugin_id\}/compat/|/api/skills/exclusions", "importa, instala o excluye componentes del ecosistema del usuario (se prueba en tests/test_v10_eco0*.py)"),
    (r"/api/health/welcome/replay|/api/memory/semantic/download|/api/search/test|/api/security/settings|/api/security/trust/revoke", "reinicia la bienvenida, descarga un modelo, sale a internet o cambia ajustes de seguridad reales (se prueba en sus tests)"),
    (r"/api/mcp/prompts/get", "pide un prompt a un servidor MCP externo del usuario (necesita un servidor y un prompt concretos; se prueba en tests/test_v10_mcp_prompts.py)"),
    (r"/api/runs/.*/messages", "redirige una ejecución real en curso (se prueba en tests/test_p76_redireccion.py)"),
    (r"^/api/code/agent-settings$|^/api/code/folders/\{fid\}/memory$", "cambia el modelo de cada papel o borra la memoria real de la carpeta (se prueba en tests/test_code_calidad_23dic.py y tests/test_code_ajustes_23dic.py)"),
    (r"^/api/code/threads/\{tid\}(/(review|worktree|files))?$|^/api/code/thread-settings$|^/api/code/folders/\{fid\}/review/findings/", "lee, cambia o borra hilos reales del usuario (se prueba en tests/test_hilos_aislados_23dic.py)"),
    (r"^/api/code/folders/\{fid\}/(trust|settings/approve|agents/\{name\}/approve)$", "decide en nombre de la persona sobre una carpeta (se prueba en tests/test_code_ajustes_23dic.py y tests/test_code_calidad_23dic.py)"),
    (r"/api/code/background/\{bid\}$", "detiene un proceso real del usuario (se prueba en tests/test_har_a03_segundo_plano.py)"),
    (r"/api/code/environments/.*/(start|stop|exec|receipt)", "arranca, apaga, ejecuta o autoriza (recibo de un solo uso) en un simulador o máquina virtual real (se prueba con comandos simulados en tests/test_code_environments.py)"),
    (r"^/api/rules$|/api/rules/\{rid\}", "activa, cambia o borra reglas de política reales (se prueba en tests/test_new43_reglas_llano.py)"),
    (r"/api/commitments/(tools|templates)", "cambia la clasificación o las plantillas de compromisos reales (se prueba en tests/test_new42_compromisos.py)"),
    (r"/api/mail/(accounts|drafts)", "conecta, lee, revoca o ENVÍA correo real (se prueba con servidores simulados en tests/test_new16_correo.py)"),
    (r"/api/channels/telegram", "configura, empareja o revoca el canal de Telegram (se prueba en tests/test_new12_telegram.py)"),
    (r"/api/next-step/(prefs|\{pid\})", "descarta, acepta o ajusta propuestas reales del usuario (se prueba en tests/test_new02_siguiente_paso.py)"),
    (r"/api/browser/handoff/", "cambia el estado de cesión del navegador del agente (se prueba en tests/test_new15_cesion_navegador.py)"),
    (r"/api/browser/delegated/", "autoriza sitios, abre o cierra sesiones delegadas y borra perfiles reales (se prueba en tests/test_new38_navegador_delegado.py)"),
    (r"/api/skills/trust/keys", "añade o revoca claves de confianza reales (se prueba en tests/test_new60_firmas.py)"),
    (r"/api/mcp/isolation/", "cambia el perfil de aislamiento de un componente real (se prueba en tests/test_new56_perfiles_aislamiento.py)"),
    (r"/api/mcp/catalog/(sources|review|install)", "añade fuentes, descarga un catálogo o instala un servidor (se prueba en tests/test_new61_catalogo_mcp.py)"),
    (r"/api/power/levels/.*/\{level\}", "cambia el modelo asignado a un nivel real (se prueba en tests/test_ux012_configuracion_llm.py)"),
    (r"/api/memory/import-v2/|/api/memory/export-v2$", "importa memoria a la real o exporta todos los datos (se prueba en tests/test_new34_memoria_portable.py)"),
    (r"/api/rag/documents", "añade o borra documentos reales de la base documental (se prueba en los tests de RAG)"),
    (r"/api/skill-learning/(propose|analyze|proposals/|repair|trials/|sessions|usage/|distill|curation|archive/)", "lee conversaciones reales con consentimiento, propone, aprueba, retira, revierte, fija, destila, archiva o restaura skills reales (se prueba en tests/test_new01/20/26/63/113/114/115_*.py)"),
    (r"/api/workflows/(propose|\{wid\})", "propone, guarda, valida, activa, ejecuta o reejecuta workflows reales con herramientas reales (se prueba en tests/test_new25_workflows.py, test_new28_*.py y test_new52_*.py)"),
    (r"/api/learning/\{scope\}/(init|runs|revert|import)", "crea, cambia, fusiona, revierte o importa el repositorio git de aprendizaje real (se prueba en tests/test_new27_aprendizaje_git.py)"),
    (r"/api/voice/intent", "aplica una orden de voz a una tarea real en curso (cancelar, redirigir) (se prueba en tests/test_new21_voz_durante_tareas.py)"),
    (r"/api/analyses/\{aid\}/reproduce", "vuelve a ejecutar un script de análisis guardado en el sandbox (se prueba en tests/test_new51_analisis_codigo.py)"),
    (r"/api/memory-review/(\{pid\}|config)", "aplica o descarta propuestas reales de la revisión de memoria o cambia su configuración (se prueba en tests/test_new11_revision_periodica.py)"),
    (r"/api/memory-mcp/(clients|query|wiki|propose)", "crea o revoca clientes MCP reales (con token) o consulta/propone como cliente (se prueba en tests/test_new32_memoria_mcp.py)"),
    (r"/api/memory-seed/", "lee carpetas elegidas, siembra o deshace datos en la memoria real (se prueba en tests/test_new65_sembrar_memoria.py)"),
    (r"/api/wiki/(build|config|pages/\{pid\}(/approve|/reject)?$)", "genera, publica, corrige o rechaza páginas reales de la wiki o cambia su consentimiento (se prueba en tests/test_new36_wiki_nocturna.py)"),
    (r"^/api/personas(/bind|/\{pid\})?$", "crea, versiona, borra o asigna perfiles de agente reales (se prueba en tests/test_new53_personas.py)"),
    (r"^/api/conventions/", "importa o retira convenciones en un proyecto real (se prueba en tests/test_new45_convenciones_agentes.py)"),
    (r"^/api/rooms$|^/api/rooms/\{rid\}/(cancel|review)$", "crea una sala que ejecuta agentes con el modelo, la cancela o decide su revisión (se prueba en tests/test_new39_salas_agentes.py)"),
    (r"^/api/agent/console/(approve|mute)$", "aprueba una acción real de un agente o silencia avisos reales (se prueba en tests/test_new47_consola_agentes.py)"),
    (r"^/api/code/folders/\{fid\}/autocommit$", "necesita una carpeta git registrada y activa commits reales (se prueba en tests/test_new46_autocommit.py)"),
    (r"^/api/diagnostics/doctor/(apply|undo)$", "aparta o restaura archivos reales de la carpeta de datos (se prueba en tests/test_new67_doctor.py)"),
    (r"^/api/schedules/daily-report($|/\{date\}/publish$)", "cambia la configuración real del informe diario o publica un artefacto (se prueba en tests/test_new44_informe_diario.py)"),
    (r"^/api/power/footprint$", "cambia el perfil de arranque real (se prueba en tests/test_new49_huella_minima.py)"),
    (r"^/api/mcp/tasks(/\{tid\}/(refresh|cancel))?$|^/api/mcp/apps(/\{sid\}(/call)?)?$", "inicia, consulta o cancela tareas o abre interfaces y acciones de servidores MCP reales (se prueba con servidores simulados en tests/test_new03_mcp_tareas.py y tests/test_new05_mcp_apps.py)"),
    (r"^/api/models/setup/(plan|uninstall|\{wid\}/(run|cancel))$", "descarga, instala o desinstala modelos y herramientas reales (se prueba con ejecutores simulados en tests/test_new50_asistente_instalacion.py)"),    (r"^/api/code/environments/\{env_id\}/(open-url|install)$", "abre una URL o instala una app en un simulador real (UI-B: se prueba con comandos simulados en tests/test_uib_entornos.py)"),
    (r"^/api/code/folders/\{fid\}/fs/delete$", "mueve archivos a la papelera de la carpeta de datos (UI-B: se prueba en tests/test_uib_archivos_navegador.py)"),
    (r"^/api/egress/grant$", "emite un token de aprobación humana para una escritura retenida por el puente de salida (AND-71: no debe dispararse sola; se prueba en tests/test_and71_cableado_exportadores.py)"),
    (r"^/api/capabilities/(route|bench|feedback)$", "simulación del enrutador, banco de evaluación y veredictos de capacidades: no tocan datos reales (se prueban en tests/test_capacidades_cableado_5dic.py)"),
    (r"^/api/capabilities/install-suggest(/answer|/settings)?$", "propone o recuerda (ids) respuestas a propuestas de instalación y cambia su ajuste real: la prueba automática no debe apagarlas ni marcar «no volver a sugerir» (se prueba en tests/test_install_suggest_15dic.py)"),
    (r"^/api/agent/(console/\{job_id\}/reply|jobs/\{job_id\}/handoff)$", "responde a un agente real en curso o cede su trabajo a otro modelo (se prueba en tests/test_cc_c2_consola.py y tests/test_new109_relevo_modelo.py)"),
    (r"^/api/art2/(branch|session-report|design-system/import-css|design-system/\{pid\}(/apply)?|templates/instantiate|templates/\{pid\}/\{tid\}|\{aid\}/(fix|page/download|data/sources/\{sid\}/(approve|check)))$", "cambia el sistema de diseño, las plantillas o las fuentes de datos de un artefacto del usuario, corrige o exporta una página (se prueba en tests/test_art2_check_datos_ramas.py y tests/test_art2_pagina_informe.py)"),
    (r"^/api/backends/(profiles/\{backend_id\}|\{backend_id\}/deactivate)$", "borra un perfil de backend real o lo desactiva (se prueba en tests/test_ad4_backends.py)"),
    (r"^/api/cc/(context/(compaction-notes|summarize-range)|instruction-audit/apply|keybindings|local-data/(plan|purge|settings)|model-switch/(estimate|measure)|recipes/(approve|revoke|run-plan)|statusline|worktree-include/(apply|cleanup|preview))$", "resume el contexto real, aplica una auditoría de instrucciones, cambia atajos/línea de estado, purga datos locales, mide un cambio de modelo o aprueba y ejecuta recetas y worktrees reales (se prueba en tests/test_cc_04_resumir_tramo.py, test_cc_06_recetas.py, test_cc_08_auditoria_instrucciones.py, test_cc_24_penalizacion_cache.py, test_cc_25_datos_locales.py y test_cc_ui_routes.py)"),
    (r"^/api/code-index/(reset|update)$", "borra o reconstruye el índice de código real de la carpeta del usuario (se prueba en tests/test_w3_indice_cableado.py)"),
    (r"^/api/code/environments/project/venv$", "crea un entorno virtual real en la carpeta del proyecto (se prueba en tests/test_env_mlops_01dic.py)"),
    (r"^/api/coordinator/(changes/\{change_id\}/\{action\}|resume|suspend|tasks/\{task_id\}/(changes|\{action\})|\{pid\}/(dispatch|enable|message))$", "activa, suspende, despacha o decide sobre tareas y cambios reales del coordinador (se prueba en tests/test_pmn_coordinador_rutas.py y tests/test_pmn_cableado.py)"),
    (r"^/api/diagnostics/power$", "cambia el perfil de energía real del equipo (se prueba en tests/test_pmn025_energia.py)"),
    (r"^/api/goal$", "fija o borra la meta real de una conversación (se prueba en tests/test_cc_c2_goal.py)"),
    (r"^/api/import-preview$", "lee un paquete elegido por el usuario para previsualizar su instalación (se prueba en tests/test_ad4_in07_installed_cost.py)"),
    (r"^/api/install/(installs/\{iid\}/uninstall|plan|plan/\{plan_id\}/(apply|approve|rollback)|prune|quarantine/\{qid\})$", "planifica, aprueba, aplica, revierte o desinstala componentes reales y vacía la cuarentena (se prueba en tests/test_w2_install_cableado.py y tests/test_ad4_in07_installed_cost.py)"),
    (r"^/api/llamacpp/(command|config|measurement|start|stop)$", "arranca, para o configura el servidor llama.cpp real y mide con su binario (se prueba en tests/test_ad4_be03_llamacpp.py)"),
    (r"^/api/memory-review/(promote/\{block_id\}|run(/cancel)?|scope/\{project_id\})$", "promueve bloques o lanza y cancela la revisión de la memoria real (se prueba en tests/test_pmn_cableado.py)"),
    (r"^/api/models-supply(/(preview|register|verify))?$", "registra, verifica o borra el suministro de modelos real (se prueba en tests/test_ad4_in06_supply.py)"),
    (r"^/api/projects/\{project_id\}/(context-preview|instructions/analyze)$", "analiza con el modelo las instrucciones y el contexto de un proyecto real (se prueba en tests/test_pmn_cableado.py)"),
    (r"^/api/registry/(policy|\{vid\}/(approve|request-approval))$", "cambia la política del registro o aprueba versiones reales (se prueba en tests/test_env_mlops_01dic.py)"),
    (r"^/api/review/(fix/request|\{kind\})$", "lanza una revisión con modelo sobre los cambios git reales (se prueba en tests/test_cc_c2_review.py)"),
    (r"^/api/runs/shutdown$", "cierra las ejecuciones en curso del usuario (se prueba en tests/test_pmn_cableado.py)"),
    (r"^/api/skills/user/\{skill_id\}/review$", "revisa con el modelo una skill real del usuario (se prueba en tests/test_new111_skills_estandar.py)"),
    (r"^/api/advdiag/", "diagnóstico avanzado (temporal, se retira antes de la 1.2 final): lanza pruebas de modelos y escribe informes (se prueba en tests/test_advanced_diag.py)"),  # ADV-DIAG
]
_OM = [(re.compile(p), why) for p, why in OMITIDAS]


def omitida(path: str) -> str | None:
    for rx, why in _OM:
        if rx.search(path):
            return why
    return None


def _tmpl(path: str) -> str:
    return re.sub(r"\{[^}]*\}", "{}", path)


class Recorder:
    """Engancha el cliente httpx y apunta cada llamada contra su plantilla de ruta (método + ruta)."""

    def __init__(self, app):
        self.ops: dict[tuple[str, str], dict] = {}
        self.rx: list[tuple[str, re.Pattern, str]] = []
        for path, item in app.openapi()["paths"].items():
            for m, op in item.items():
                if m.upper() not in ("GET", "POST", "PUT", "PATCH", "DELETE"):
                    continue
                key = (m.upper(), path)
                self.ops[key] = {"n": 0, "codigos": defaultdict(int), "ms": [], "tags": op.get("tags") or [], "resumen": op.get("summary") or ""}
                rx = re.compile("^" + re.sub(r"\\\{[^}]*\\\}", "[^/]+", re.escape(path)).replace(r"\{", "{") + "$")
                self.rx.append((m.upper(), rx, path))
        self.rx.sort(key=lambda t: (t[2].count("{"), -len(t[2])))   # primero las rutas literales, luego las que llevan parámetros
        self.extra: dict[str, int] = defaultdict(int)

    def hooks(self) -> dict:
        async def req(r: httpx.Request):
            r.extensions["t0"] = time.perf_counter()

        async def resp(r: httpx.Response):
            t0 = r.request.extensions.get("t0")
            ms = round((time.perf_counter() - t0) * 1000) if t0 else None
            path = r.request.url.path
            for m, rx, tpl in self.rx:
                if m == r.request.method and rx.match(path):
                    o = self.ops[(m, tpl)]
                    o["n"] += 1
                    o["codigos"][r.status_code] += 1
                    if ms is not None:
                        o["ms"].append(ms)
                    return
            self.extra[f"{r.request.method} {path}"] += 1
        return {"request": [req], "response": [resp]}

    def resumen(self) -> dict:
        probadas, omit, sin = [], [], []
        for (m, p), o in sorted(self.ops.items(), key=lambda kv: kv[0][1]):
            fila = {"op": f"{m} {p}", "n": o["n"], "codigos": dict(o["codigos"]), "etiqueta": (o["tags"] or [""])[0]}
            if o["ms"]:
                v = sorted(o["ms"])
                fila.update({"ms_medio": round(sum(v) / len(v)), "ms_p95": v[min(len(v) - 1, int(len(v) * 0.95))], "ms_max": v[-1]})
            if o["n"]:
                fila["errores_5xx"] = sum(c for k, c in o["codigos"].items() if k >= 500 and k != 503)
                probadas.append(fila)
            else:
                why = omitida(p)
                if why:
                    fila["motivo"] = why
                    omit.append(fila)
                else:
                    sin.append(fila)
        total = len(self.ops)
        evaluables = total - len(omit)
        return {"total": total, "probadas": len(probadas), "omitidas": len(omit), "sin_cubrir": len(sin),
                "pct": round(100 * len(probadas) / evaluables, 1) if evaluables else 0.0,
                "detalle_probadas": probadas, "detalle_omitidas": omit, "detalle_sin_cubrir": sin}


# ── Pasos ─────────────────────────────────────────────────────────────────────────────────────────
def _ejemplo(sch: dict, comps: dict, depth: int = 0):
    if "$ref" in sch:
        sch = comps.get(sch["$ref"].split("/")[-1], {})
    if "default" in sch:
        return sch["default"]
    if "enum" in sch:
        return sch["enum"][0]
    for k in ("anyOf", "oneOf"):
        if sch.get(k):
            return _ejemplo(next((s for s in sch[k] if s.get("type") != "null"), sch[k][0]), comps, depth)
    t = sch.get("type")
    return {"string": "a", "integer": 1, "number": 1, "boolean": False, "array": [], "object": {}}.get(t, "a")


async def get_parametrizado(x: Ctx) -> None:
    """GET con parámetros: rellena los obligatorios con valores neutros; los ids inventados deben dar un 4xx controlado, nunca 5xx."""
    spec = x.run.app.openapi()
    comps = spec.get("components", {}).get("schemas", {})
    ya = {(m, p) for (m, p), o in x.run.rec.ops.items() if o["n"]}
    lista = []
    for path, item in sorted(spec["paths"].items()):
        op = item.get("get")
        if not op or ("GET", path) in ya or omitida(path) or any(s in path for s in ("/stream", "/sse", "/selftest", "/openapi", "/docs", "/events")):
            continue
        lista.append((path, op))
    x.run.total_est += len(lista)
    for path, op in lista:
        async def un(path=path, op=op):
            url, q = path, {}
            for prm in op.get("parameters", []):
                v = _ejemplo(prm.get("schema", {}), comps)
                if prm["in"] == "path":
                    url = url.replace("{" + prm["name"] + "}", "zzselftest")
                elif prm.get("required"):
                    q[prm["name"]] = v
            t0 = time.perf_counter()
            r = await x.c.get(url, params=q, timeout=25)
            ms = round((time.perf_counter() - t0) * 1000)
            st = FAIL if r.status_code >= 500 and r.status_code != 503 else (WARN if ms > 1500 else OK)
            return {"status": st, "http": r.status_code, "bytes": len(r.content), "detail": f"HTTP {r.status_code} · {ms} ms · id/valores inventados"}
        await x.run.step("GET con parámetros", path, un, timeout=30)


async def robustez(x: Ctx) -> None:
    """POST/PUT/PATCH/DELETE con cuerpo vacío en las operaciones con campos obligatorios: FastAPI debe responder 422 antes de ejecutar nada."""
    spec = x.run.app.openapi()
    comps = spec.get("components", {}).get("schemas", {})
    lista = []
    for path, item in sorted(spec["paths"].items()):
        for m in ("post", "put", "patch"):
            op = item.get(m)
            if not op or omitida(path):
                continue
            rb = (op.get("requestBody") or {}).get("content", {}).get("application/json")
            if not rb:
                continue
            sch = rb.get("schema", {})
            if "$ref" in sch:
                sch = comps.get(sch["$ref"].split("/")[-1], {})
            if sch.get("required"):
                lista.append((m.upper(), path, op))
    x.run.total_est += len(lista)
    for m, path, op in lista:
        async def un(m=m, path=path, op=op):
            url = path
            for prm in op.get("parameters", []):
                if prm["in"] == "path":
                    url = url.replace("{" + prm["name"] + "}", "zzselftest")
            r = await x.c.request(m, url, json={}, timeout=25)
            c = r.status_code
            if c >= 500 and c != 503:
                return {"status": FAIL, "http": c, "detail": f"HTTP {c} con cuerpo vacío: el servidor revienta en vez de validar"}
            if c in (200, 201, 202, 204):
                return {"status": WARN, "http": c, "detail": f"HTTP {c}: acepta un cuerpo vacío aunque declara campos obligatorios"}
            return {"status": OK, "http": c, "detail": f"HTTP {c} (validación correcta)"}
        await x.run.step("Robustez entradas", f"{m} {path}", un, timeout=30)
