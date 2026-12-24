"""core/decision_registry.py — DC-01: inventario de decisiones CERRADAS (Adenda 4, D1).

Una decisión cerrada elige UNA opción de un conjunto finito (met/continue, S1/S2/S3, allow/ask/deny…). Aquí se declara cuál
la toma (modelo, regla o mixta), con qué riesgo, qué pasa si falla y qué automatiza. Es solo DATOS: no cambia ningún comportamiento.

Regla dura (declarada y comprobada por test): una decisión del modelo NUNCA concede permisos ni sustituye un control
determinista. Las decisiones de permisos (`tipo="regla"`, `categoria="permisos"`) no dependen de ninguna probabilidad y no son
candidatas a `decide()`. Si un hueco latente permitiría lo contrario, se declara en `relaja_control`/`hallazgo` y el test lo vigila.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

CONCEDE_PERMISOS_PROHIBIDO = True       # invariante global: ninguna entrada puede poner concede_permisos=True
TIPOS = ("modelo", "regla", "mixta")
RIESGOS = ("bajo", "medio", "alto", "critico")
ESTADOS = ("activa", "latente", "desactivada")


@dataclass(frozen=True)
class Decision:
    id: str
    tipo: str                       # modelo | regla | mixta
    categoria: str                  # permisos | privacidad | enrutado | bucle | memoria | seguridad | evaluacion | voz | plan
    opciones: tuple[str, ...]
    riesgo: str                     # bajo | medio | alto | critico (daño si se decide mal)
    fallback: str                   # qué ocurre si falla / no se puede decidir
    automatiza: str                 # qué automatiza (vacío = nada: solo informa)
    ubicacion: str                  # archivo:símbolo
    estado: str = "activa"
    concede_permisos: bool = False  # SIEMPRE False (test)
    relaja_control: bool = False    # ¿una opción del modelo puede aflojar un control determinista? (hallazgo si True)
    candidata_decide: bool = False  # ¿migrable a core.decide.decide()?
    dueno: str = "D1"
    hallazgo: str = ""

    @property
    def usa_modelo(self) -> bool:
        return self.tipo in ("modelo", "mixta")

    def a_dict(self) -> dict:
        d = asdict(self)
        d["opciones"] = list(self.opciones)
        d["usa_modelo"] = self.usa_modelo
        return d


def _d(**kw) -> Decision:
    return Decision(**kw)


REGISTRO: tuple[Decision, ...] = (
    # ── decisiones que toma un MODELO ────────────────────────────────────────────────────────────────
    _d(id="goal.evaluador", tipo="modelo", categoria="bucle", opciones=("met", "impossible", "continue"), riesgo="medio",
       fallback="continue (cualquier salida ilegible); nunca se da por cumplida por un fallo de formato",
       automatiza="parar o seguir el bucle autónomo de una meta", ubicacion="backend/app/agent/goal.py:EVAL_SYSTEM,parse_verdict",
       candidata_decide=True),
    _d(id="workflow.verificador", tipo="modelo", categoria="evaluacion", opciones=("confirmed", "refuted", "unclear"), riesgo="medio",
       fallback="unclear (palabra no reconocida)", automatiza="marcar un hallazgo de un workflow como verificado/refutado",
       ubicacion="backend/app/skills/workflows.py:VERIFY_PREFIX,parse_verdict", candidata_decide=True),
    _d(id="privacidad.juez_local", tipo="mixta", categoria="privacidad", opciones=("S1", "S2", "S3"), riesgo="alto",
       fallback="S3 (privado) sin modelo configurado, error o salida ilegible",
       automatiza="qué sale del equipo hacia un proveedor remoto (solo lo ambiguo tras el clasificador determinista)",
       ubicacion="backend/app/providers/gate.py:local_judge,GatedProvider._level", relaja_control=True, candidata_decide=True,
       hallazgo="El juez puede bajar un texto ambiguo a S1/S2 y así permitir envío remoto: es un control relajado por el modelo. "
                "Recomendación D2/maestro: que el juez solo pueda SUBIR el nivel fijado por las reglas, nunca bajarlo. Sin cambiar aquí."),
    _d(id="guard.etapa_b", tipo="mixta", categoria="seguridad", opciones=("allow", "deny", "ask"), riesgo="critico",
       fallback="ask (sin juez o ante cualquier excepción)", automatiza="resolver una duda del guardián sin preguntar a la persona",
       ubicacion="backend/app/security/guard.py:set_judge,evaluate", estado="latente", relaja_control=True,
       hallazgo="`set_judge` no tiene llamadores hoy (latente, verificado por test). Si se cableara, un `allow` del modelo convertiría un 'ask' "
                "en 'allow': VIOLA la regla. No cablear sin limitarlo a ask/deny (nunca allow)."),
    _d(id="complejidad.juez", tipo="mixta", categoria="enrutado", opciones=("low", "mid", "high", "ultra"), riesgo="bajo",
       fallback="mandan las reglas (juez caído) y la salida queda acotada a ±1 nivel", automatiza="nivel de modelo para un prompt dudoso",
       ubicacion="backend/app/core/routing/complexity.py:estimate", candidata_decide=True),
    _d(id="exemplars.juez_ciego", tipo="modelo", categoria="evaluacion", opciones=("A", "B", "EMPATE", "dudoso"), riesgo="bajo",
       fallback="None: veredicto dudoso no escribe nada; con comprobación verificable manda ella",
       automatiza="aprender si la ruta barata basta (ejemplos del enrutador)", ubicacion="backend/app/capabilities/exemplars.py:blind_verdict",
       candidata_decide=True),
    _d(id="utility_trial.juez_ciego", tipo="modelo", categoria="evaluacion", opciones=("x", "y", "tie"), riesgo="bajo",
       fallback="tie; acusaciones sin verificar descartan el voto", automatiza="elegir entre dos versiones de una skill en un ensayo A/B",
       ubicacion="backend/app/skills/utility_trial.py:blind_judge", candidata_decide=True),
    _d(id="retrieval.juez_correccion", tipo="modelo", categoria="evaluacion", opciones=("correcta", "incorrecta"), riesgo="bajo",
       fallback="sin juez validado no se usa (acuerdo ≥0.8 y n≥10 con muestra humana)", automatiza="medir corrección factual del RAG",
       ubicacion="backend/app/memory/retrieval_bench.py:validate_judge,answer_quality", candidata_decide=True),
    _d(id="plan.estado_paso", tipo="modelo", categoria="plan", opciones=("pending", "in_progress", "done"), riesgo="bajo",
       fallback="se valida el formato; `done` sin evidencia solo se exige con ANDROMEDA_PLAN_DONE=1 (apagado)",
       automatiza="nada fuera de la lista del plan", ubicacion="backend/app/agent/plan.py:STATUSES,update_plan"),
    _d(id="memoria.extractor", tipo="modelo", categoria="memoria", opciones=("guardar", "no_guardar"), riesgo="medio",
       fallback="sin modelo pequeño no se extrae; la revisión de memoria muestra lo pendiente",
       automatiza="qué hechos entran en la memoria del usuario", ubicacion="backend/app/memory/llm_extractor.py:should_run,pick_small_model",
       candidata_decide=True),
    _d(id="rerank.modelo", tipo="mixta", categoria="enrutado", opciones=("orden_de_fragmentos",), riesgo="bajo",
       fallback="orden original (RRF con el del modelo como un voto más)", automatiza="reordenar fragmentos recuperados",
       ubicacion="backend/app/core/model_rerank.py", hallazgo="No es decisión cerrada (es una ordenación): fuera de decide()."),
    # ── decisiones DETERMINISTAS de permisos y seguridad: el modelo NO participa ────────────────────
    _d(id="permisos.agente", tipo="regla", categoria="permisos", opciones=("allow", "ask", "deny"), riesgo="critico",
       fallback="ask/deny (el modo manda; nada de probabilidades)", automatiza="aprobar o bloquear herramientas del agente",
       ubicacion="backend/app/agent/permissions.py:PermissionEngine.decide"),
    _d(id="permisos.nucleo", tipo="regla", categoria="permisos", opciones=("allow", "ask", "deny"), riesgo="critico",
       fallback="ask", automatiza="decisión de permisos por clase de herramienta", ubicacion="backend/app/security/permissions.py:decide,classify"),
    _d(id="permisos.politica_m12", tipo="regla", categoria="permisos", opciones=("allow", "ask", "deny"), riesgo="critico",
       fallback="ask", automatiza="veredicto de la política Maestro 12", ubicacion="backend/app/core/m12_policy.py:decide"),
    _d(id="permisos.cli", tipo="regla", categoria="permisos", opciones=("allow", "ask", "deny"), riesgo="critico",
       fallback="ask/deny", automatiza="comandos CLI de MCP", ubicacion="backend/app/mcp/cli_policy.py:decide,backend/app/execution/cli_runner.py:decide"),
    _d(id="permisos.coordinador", tipo="regla", categoria="permisos", opciones=("allow", "ask", "deny"), riesgo="critico",
       fallback="ask", automatiza="puerta de seguridad del coordinador", ubicacion="backend/app/control_plane/project_coordination/security_gate.py:decide"),
    _d(id="permisos.agenda", tipo="regla", categoria="permisos", opciones=("allow", "ask", "deny"), riesgo="alto",
       fallback="ask", automatiza="herramientas permitidas a tareas programadas", ubicacion="backend/app/control_plane/schedule_agent.py:decide"),
    _d(id="permisos.aprobacion_plan", tipo="regla", categoria="permisos", opciones=("approve", "reject", "revise"), riesgo="alto",
       fallback="sin decisión humana el plan no se ejecuta", automatiza="nada: lo decide una persona", ubicacion="backend/app/agent/plan_approval.py:decide"),
    _d(id="seguridad.guardian_reglas", tipo="regla", categoria="seguridad", opciones=("allow", "ask", "deny"), riesgo="critico",
       fallback="ask ante duda; deny salvo petición explícita del usuario", automatiza="bloquear borrados masivos, secretos, red desconocida",
       ubicacion="backend/app/security/guard.py:evaluate (etapa A)"),
    _d(id="seguridad.sonda_inyeccion", tipo="regla", categoria="seguridad", opciones=("limpio", "sospechoso"), riesgo="alto",
       fallback="se neutraliza siempre; sospechoso antepone aviso y marca la sesión", automatiza="marcar salida externa como no fiable",
       ubicacion="backend/app/security/pi_probe.py:probe,scan"),
    _d(id="seguridad.clasificador_comandos", tipo="regla", categoria="seguridad", opciones=("seguro", "peligroso", "desconocido"), riesgo="alto",
       fallback="desconocido ⇒ pregunta", automatiza="clase de riesgo de un comando", ubicacion="backend/app/execution/command_classifier.py:classify_command"),
    # ── enrutado y voz deterministas ──────────────────────────────────────────────────────────────────
    _d(id="enrutado.especialista", tipo="regla", categoria="enrutado", opciones=("generalist",), riesgo="bajo",
       fallback="generalista (Lite: IA única; la clasificación multi-IA es de Pro)", automatiza="qué especialista atiende el prompt",
       ubicacion="backend/app/core/classifier.py:classify_prompt"),
    _d(id="enrutado.intencion_explicita", tipo="regla", categoria="enrutado", opciones=("min_level", "max_level", "force_local"), riesgo="bajo",
       fallback="sin coincidencia no se aplica nada", automatiza="respetar «piensa a fondo»/«rápido»/«en privado»",
       ubicacion="backend/app/core/routing/signals.py:parse_intent"),
    _d(id="enrutado.capacidades", tipo="regla", categoria="enrutado", opciones=("usar_capacidad", "no_usar"), riesgo="medio",
       fallback="sin capacidad: respuesta directa; umbrales por nivel de riesgo", automatiza="activar capacidades (RAG, herramientas)",
       ubicacion="backend/app/capabilities/decision.py:route_capabilities"),
    _d(id="enrutado.escalado", tipo="regla", categoria="enrutado", opciones=("escalar", "no_escalar"), riesgo="medio",
       fallback="no escalar por encima del tope", automatiza="subir de nivel de modelo por confianza baja",
       ubicacion="backend/app/core/confidence.py:should_escalate,backend/app/core/escalation.py,backend/app/core/capable_model.py", dueno="D2",
       hallazgo="Propiedad de D2: consume la salida de decide() ({opcion, probabilidades, calibrada}); solo si calibrada=True puede usarla como señal."),
    _d(id="voz.intenciones", tipo="regla", categoria="voz", opciones=("stop_speech", "cancel_task", "redirect_task", "progress", "aside", "new_task", "unclear"),
       riesgo="medio", fallback="unclear (sin tarea en marcha nada se aplica); cancelar exige nombrar la tarea",
       automatiza="controlar una tarea en marcha por voz", ubicacion="backend/app/agent/voice_intents.py:classify"),
    _d(id="memoria.operacion", tipo="regla", categoria="memoria", opciones=("new", "duplicate", "update"), riesgo="medio",
       fallback="new (las dudas conviven; nunca se borra)", automatiza="alta/actualización de memoria", ubicacion="backend/app/memory/ranking.py:decide_op"),
    _d(id="correo.triaje", tipo="regla", categoria="enrutado", opciones=("high", "normal", "low"), riesgo="bajo",
       fallback="normal; solo informa, nunca produce acciones", automatiza="", ubicacion="backend/app/core/mail.py:triage"),
    _d(id="fiabilidad.modo_herramientas", tipo="regla", categoria="enrutado", opciones=("native", "structured", "text"), riesgo="medio",
       fallback="modo estructurado", automatiza="cómo llamar a herramientas según la medición", ubicacion="backend/app/providers/tool_reliability.py:decide"),
)

_POR_ID = {d.id: d for d in REGISTRO}


def todas() -> list[Decision]:
    return list(REGISTRO)


def get(decision_id: str) -> Decision | None:
    return _POR_ID.get(decision_id)


def es_decision_de_permisos(decision_id: str) -> bool:
    d = _POR_ID.get(decision_id)
    return bool(d and d.categoria == "permisos")


def validar() -> list[str]:
    """Problemas del registro (vacío = coherente). Lo usa el test y /api/decisions."""
    errs: list[str] = []
    ids = [d.id for d in REGISTRO]
    if len(set(ids)) != len(ids):
        errs.append("ids duplicados")
    for d in REGISTRO:
        if d.tipo not in TIPOS or d.riesgo not in RIESGOS or d.estado not in ESTADOS:
            errs.append(f"{d.id}: tipo/riesgo/estado no válido")
        if len(d.opciones) < 1 or not d.fallback or not d.ubicacion:
            errs.append(f"{d.id}: faltan opciones, fallback o ubicación")
        if d.concede_permisos:
            errs.append(f"{d.id}: una decisión nunca puede declararse con concede_permisos=True")
        if d.categoria == "permisos" and (d.usa_modelo or d.candidata_decide):
            errs.append(f"{d.id}: las decisiones de permisos no usan modelo ni son candidatas a decide()")
        if d.relaja_control and not d.hallazgo:
            errs.append(f"{d.id}: relaja_control exige un hallazgo explicado")
    return errs


def render_markdown() -> str:
    """Tabla en Markdown de las decisiones, generada desde los datos."""
    cab = ("# Decisiones cerradas de Andromeda Lite 1.2 (Adenda 4, DC-01)\n\n"
           "Generado desde `backend/app/core/decision_registry.py` (`render_markdown()`); no editar a mano.\n\n"
           "**Regla dura:** una decisión del modelo NUNCA concede permisos ni sustituye un control determinista. Ninguna decisión de permisos "
           "depende de una probabilidad. `decide()` solo se usa donde `tipo` incluye modelo y la categoría no es `permisos`.\n\n"
           "| id | tipo | categoría | opciones | riesgo | fallback | automatiza | estado | ubicación |\n|---|---|---|---|---|---|---|---|---|\n")
    filas = []
    for d in REGISTRO:
        c = lambda s: str(s).replace("|", "\\|").replace("\n", " ")  # noqa: E731
        filas.append(f"| `{d.id}` | {d.tipo} | {d.categoria} | {c(', '.join(d.opciones))} | {d.riesgo} | {c(d.fallback)} | "
                     f"{c(d.automatiza) or '—'} | {d.estado} | `{c(d.ubicacion)}` |")
    hall = [f"- `{d.id}`: {d.hallazgo}" for d in REGISTRO if d.hallazgo]
    return cab + "\n".join(filas) + "\n\n## Hallazgos\n\n" + "\n".join(hall) + "\n"
