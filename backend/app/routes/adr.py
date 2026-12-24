"""
adr.py — Generador de ADRs con IA.

Los ADRs (Architecture Decision Records) son documentos que registran
decisiones técnicas importantes. Este endpoint genera ADRs completos
usando las IAs de Andromeda.

Formato: MADR (Markdown Architecture Decision Records)
"""

import json
import logging
import datetime
import httpx
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

logger = logging.getLogger("andromeda.adr")
router = APIRouter()

# Tiempo máximo SIN recibir ningún trozo de Ollama. Es de inactividad, no un tope
# total: un modelo lento (p. ej. gemma3:27b a ~8 tok/s) que sigue escribiendo no falla.
ADR_INACTIVIDAD_S = 120.0

ADR_SYSTEM_PROMPT = """Eres un arquitecto de software senior experto en documentar decisiones técnicas.
Tu tarea es generar Architecture Decision Records (ADRs) completos y profesionales en formato MADR.

Un ADR debe incluir:
1. Título descriptivo
2. Estado (Proposed/Accepted/Deprecated/Superseded)
3. Contexto y problema
4. Opciones consideradas (con pros y contras de cada una)
5. Decisión tomada y justificación
6. Consecuencias positivas y negativas
7. Pros y contras de las opciones no elegidas

Formato MADR estricto con secciones en Markdown.
Sé específico, técnico y directo. No uses lenguaje vago."""


@router.post("/generate")
async def generate_adr(request: Request) -> JSONResponse:
    """
    Genera un ADR completo a partir de una descripción de la decisión.

    Body: {
        "decision": "Usar FastAPI en lugar de Flask",
        "context": "Necesitamos un framework async para SSE",
        "options": ["FastAPI", "Flask", "Django"],
        "chosen": "FastAPI",
        "project": "Andromeda"
    }
    """
    body     = await request.json()
    decision = body.get("decision", "")
    context  = body.get("context", "")
    options  = body.get("options", [])
    chosen   = body.get("chosen", "")
    project  = body.get("project", "Sistema")
    adr_num  = body.get("number") or 1
    # HF121-03: se valida ANTES de cargar el modelo; un número como texto rompía el nombre del archivo tras generar el ADR entero.
    if not isinstance(decision, str) or not isinstance(options, list) or isinstance(adr_num, bool) or not isinstance(adr_num, int):
        return JSONResponse(status_code=400, content={"error_key": "err.invalid_input"})

    if not decision:
        return JSONResponse(status_code=400, content={"error_key": "err.decision_required"})

    settings = request.app.state.settings
    registry = request.app.state.registry

    # Usar technical-writer o generalist
    active  = registry.get_active()
    writer  = next((s for s in active if s.id in ('technical-writer','generalist')), None)
    model   = None
    if writer:
        try:
            model = registry._pick_available(writer.model_name)      # la misma ruta que el chat: uno instalado
        except Exception:                                             # noqa: BLE001
            model = writer.model_name
    if not model:
        return JSONResponse(status_code=409, content={
            "error_key": "err.no_model_available",
        })
    # Lite: una sola IA cargada cada vez. Sin esto el ADR dejaba cargado el LLM anterior y el nuevo a la vez.
    from app.providers import single_model
    await single_model.ensure(settings.ollama_base_url, model)

    options_text = "\n".join(f"- {o}" for o in options) if options else "No especificadas"
    prompt = f"""Genera un ADR completo para el proyecto {project}.

DECISIÓN: {decision}
CONTEXTO ADICIONAL: {context or 'No especificado'}
OPCIONES CONSIDERADAS: {options_text}
OPCIÓN ELEGIDA: {chosen or 'No especificada'}
NÚMERO DE ADR: {adr_num}
FECHA: {datetime.date.today().isoformat()}

Genera el ADR completo en formato MADR con todas las secciones.
Incluye pros y contras de cada opción, consecuencias de la decisión, y referencias si aplica."""

    try:
        adr_content = await _generar_en_streaming(
            settings.ollama_base_url,
            model,
            [
                {"role": "system", "content": ADR_SYSTEM_PROMPT},
                {"role": "user",   "content": prompt},
            ],
        )

        # Generar nombre de archivo
        slug = decision.lower().replace(" ", "-")[:50]
        slug = "".join(c for c in slug if c.isalnum() or c == "-")
        filename = f"ADR-{adr_num:03d}-{slug}.md"

        return JSONResponse(content={
            "success":  True,
            "filename": filename,
            "content":  adr_content,
            "model":    model,
            "number":   adr_num,
        })
    except httpx.TimeoutException:
        logger.warning("ADR: el modelo %s dejó de responder %.0f s", model, ADR_INACTIVIDAD_S)
        return JSONResponse(status_code=504, content={
            "error": f"El modelo {model} dejó de responder durante {int(ADR_INACTIVIDAD_S)} s. "
                     "Prueba con un modelo más pequeño o reintenta cuando no haya otra carga.",
        })
    except httpx.ConnectError:
        return JSONResponse(status_code=503, content={"error": "Ollama no responde. Ábrelo y vuelve a intentarlo."})
    except Exception as exc:
        # str(ReadTimeout) puede ser vacío: usar siempre el tipo de error.
        detalle = str(exc) or type(exc).__name__
        logger.error("ADR: fallo generando el ADR: %s", detalle)
        return JSONResponse(status_code=500, content={"error": detalle})


async def _generar_en_streaming(base_url: str, model: str, messages: list[dict]) -> str:
    """Pide la respuesta a Ollama en streaming internamente y devuelve el texto completo."""
    partes: list[str] = []
    timeout = httpx.Timeout(connect=10.0, read=ADR_INACTIVIDAD_S, write=30.0, pool=10.0)
    await __import__("app.providers.single_model", fromlist=["ensure_logged"]).ensure_logged(base_url, model, donde="ADR")   # un solo LLM
    async with httpx.AsyncClient(timeout=timeout, trust_env=False) as client:
        async with client.stream(
            "POST",
            f"{base_url}/api/chat",
            json={
                "model":    model,
                "messages": messages,
                "options":  {"temperature": 0.2, "num_predict": 2000},
                "stream":   True,
            },
        ) as r:
            r.raise_for_status()
            async for linea in r.aiter_lines():
                if not linea.strip():
                    continue
                trozo = json.loads(linea)
                partes.append((trozo.get("message") or {}).get("content", ""))
                if trozo.get("done"):
                    break
    return "".join(partes)


@router.post("/list-templates")
async def list_templates(request: Request) -> JSONResponse:
    """Retorna templates de decisiones técnicas comunes."""
    templates = [
        {"id":"framework",   "title":"Elección de framework",      "description":"Comparar frameworks web, ML, etc."},
        {"id":"database",    "title":"Elección de base de datos",   "description":"SQL vs NoSQL, RDBMS específico"},
        {"id":"architecture","title":"Decisión arquitectónica",      "description":"Monolito vs microservicios, etc."},
        {"id":"library",     "title":"Elección de librería",        "description":"Comparar librerías para una función"},
        {"id":"pattern",     "title":"Patrón de diseño",            "description":"Factory, Observer, Repository, etc."},
        {"id":"deployment",  "title":"Estrategia de deployment",    "description":"Docker, K8s, serverless, etc."},
        {"id":"testing",     "title":"Estrategia de testing",       "description":"Unit, integration, e2e, TDD"},
        {"id":"auth",        "title":"Autenticación y autorización", "description":"JWT, OAuth2, sessions, etc."},
        {"id":"api",         "title":"Diseño de API",               "description":"REST vs GraphQL vs gRPC"},
        {"id":"monitoring",  "title":"Monitorización y observabilidad","description":"OpenTelemetry, Prometheus, etc."},
    ]
    return JSONResponse(content={"templates": templates})
