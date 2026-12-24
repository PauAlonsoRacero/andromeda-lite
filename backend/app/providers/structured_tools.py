"""Esquema y descripción del protocolo de llamadas estructuradas."""

import json

from app.providers.tool_arguments import example_args


SIDE_CHANNEL_MIN_CHARS = 4000


def _structured_schema(names: list[str], *, al_menos_una: bool = False, esquemas: list[dict] | None = None) -> dict:
    """`al_menos_una` (HARNESS-EVIDENCIA): 2.º aviso de «promesa sin acción» a un modelo que anuncia y no actúa: la gramática exige
    una llamada en ESA respuesta (solo una vez por tarea; el modo nativo de Ollama no permite forzarlo).
    `esquemas` (HARNESS-RONDA2, opcional por perfil): la gramática fija también los ARGUMENTOS de cada herramienta (anyOf por nombre),
    para modelos con `argumentos_invalidos` medidos. Por defecto, como antes (arguments = objeto libre)."""
    item: dict = {"type": "object", "required": ["name", "arguments"], "properties": {
        "name": {"type": "string", "enum": names}, "arguments": {"type": "object"}}}
    if esquemas:
        variantes = []
        for sc in esquemas:
            fn = sc.get("function") or {}
            if fn.get("name") not in names:
                continue
            params = fn.get("parameters") or {"type": "object"}
            args = {k: v for k, v in params.items() if k in ("type", "properties", "required")} or {"type": "object"}
            variantes.append({"type": "object", "required": ["name", "arguments"],
                              "properties": {"name": {"const": fn["name"]}, "arguments": args}})
        if variantes:
            item = {"anyOf": variantes}
    calls = {"type": "array", "items": item}
    if al_menos_una:
        calls["minItems"] = 1
    return {"type": "object", "required": ["message", "tool_calls"], "properties": {"message": {"type": "string"}, "tool_calls": calls}}


def _structured_hint(schemas: list[dict], extra: str = "") -> str:
    desc = "\n".join(f"- {s['function']['name']}: {s['function']['description']} "
                     f"Parámetros: {json.dumps(s['function']['parameters'], ensure_ascii=False)} "
                     f"Ejemplo: {json.dumps({'name': s['function']['name'], 'arguments': example_args(s['function'].get('parameters') or {})}, ensure_ascii=False)}"
                     for s in schemas)
    return ("Responde SIEMPRE con un objeto JSON {\"message\": texto para el usuario, \"tool_calls\": "
            "[{\"name\": ..., \"arguments\": {...}}]}. Si no necesitas herramientas, tool_calls = [].\n"
            # AUDIT-TC-07 (26-nov, structured: ambigua-1, multi-correo-2, simple-leer-0 = sin_llamada con la petición clara)
            "Si una herramienta resuelve la petición, llámala YA en tool_calls: no la describas en \"message\", no pidas datos "
            "opcionales y, si dos herramientas sirven, elige la más directa.\n"
            f"Contenidos de archivo de más de {SIDE_CHANNEL_MIN_CHARS} caracteres: NO los metas en el JSON; pon \"content\": "
            "\"@cuerpo:1\" (o 2, 3…) y se te pedirá cada contenido aparte, como texto plano.\n"
            f"{extra}Herramientas:\n{desc}")
