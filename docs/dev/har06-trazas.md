# HAR-06 · Trazas saneadas y retención

## Política

| Qué | Por defecto | Dónde se cambia |
|---|---|---|
| Contenido en trazas (principio del prompt, razonamiento del enrutador, atributos de texto de los spans) | **No se guarda** | Ajustes → Capacidades → «Guardar el texto en las trazas» (`andromeda_trace_content`) |
| Retención por edad | 30 días | `trace_retention_days` (0 = sin límite por edad) |
| Retención por número | 200 trazas | `trace_history_limit` (antes el SQL tenía 200 fijo e ignoraba el ajuste) |
| Exportación | Siempre saneada y sin contenido | `GET /api/traces/export` |

- **Estructura que siempre se guarda:** ids, fecha, estrategia, especialistas, tiempos, nivel de hardware,
  política, éxito, nombres y duración de los spans, y atributos numéricos o de modelo.
- **Errores:** se guardan siempre, pero pasan por `core.errors.scrub_text` (quita trazas de pila y rutas internas)
  y por `mcp.spill.redact_secrets` (quita claves y credenciales), con un tope de 500 caracteres.
- **Atributos de contenido:** los de nombre `prompt`, `content`, `text`, `message(s)`, `query`, `input`, `output`,
  `answer`, `response`, `body`, `args`, `arguments`, `result`, `snippet`, `preview`, `title`, `path` o `url`, o con
  esos prefijos o sufijos (`tool_args`, `output_text`…), se sustituyen por `[omitido]`.
- **Falla en seguro:** si no se puede leer la política, se aplica «sin contenido». Si el saneador falla, el texto
  se guarda como `[omitido]`.
- **Incógnito:** sigue sin guardar nada del prompt, como antes.
- **Un solo punto:** el saneado se hace en `TraceStore._insert_trace`, antes de escribir en disco.

## Pruebas

`tests/test_v10_har06_trazas.py`: un canario y una clave falsa no llegan al disco con la política por defecto; con
contenido activado el canario sí llega, pero la clave y las rutas no; la retención por edad y por número funciona; la
exportación no lleva canarios.

## Pendiente

No se ha probado con trazas reales de Ollama ni con OTLP: `eventlog/otlp.py` exporta por su cuenta y está apagado
de serie.

`GET /api/traces/{request_id}` tiene la función escrita pero no tiene decorador de ruta, así que no existe. Se deja
como está; queda anotado en STATE.
