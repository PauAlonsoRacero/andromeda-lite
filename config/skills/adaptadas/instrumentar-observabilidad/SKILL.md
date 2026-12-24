---
name: instrumentar-observabilidad
description: "Instrumenta el código para que su comportamiento en producción se vea y se pueda diagnosticar: definir qué es funcionar, elegir log, métrica o traza para cada pregunta, registros estructurados sin datos sensibles, métricas útiles, trazas entre servicios, alertas por síntomas y comprobar que la telemetría funciona. Úsala cuando pidan añadir logs, métricas, trazas o alertas a un código o no se sepa qué pasó en producción."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "read_file search_files find_symbol edit_file run_command"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Instrumentar observabilidad"
  andromeda-triggers: "añadir logs logging estructurado métricas trazas tracing opentelemetry instrumentar el código no sabemos qué pasó en producción telemetría prometheus observability instrumentation structured logging afegir logs métricas de latencia y errores del servicio"
  andromeda-modes: "code, chat"
  andromeda-network: "none"
  andromeda-invocation: "both"
  upstream-repo: "addyosmani/agent-skills"
  upstream-path: "skills/observability-and-instrumentation"
  upstream-commit: "57d90c8b288b6d87787e6451f24af6e095ef4488"
  upstream-license: "MIT"
  upstream-author: "Addy Osmani"
  upstream-adaptation: "reescrita para Andromeda (no es copia literal)"
---
Instrumentar es poder responder preguntas sobre producción sin desplegar otra vez.

1. **Qué es funcionar**: escribe las preguntas que hay que poder contestar («¿cuántos pagos fallan y por qué?», «¿qué paso es lento?»).
2. **Señal por pregunta**: métrica para cuánto y con qué tendencia; log para qué pasó en un caso concreto; traza para dónde se va el tiempo entre servicios.
3. **Logs estructurados** (clave-valor o JSON): evento, identificador de petición, resultado y duración. Nunca contraseñas, tokens ni datos personales; nivel adecuado (error solo si alguien debe actuar). Sigue la librería que ya use el proyecto (`search_files`).
4. **Métricas**: contadores de peticiones y errores, histograma de latencia, saturación (colas, conexiones). Etiquetas de baja cardinalidad: nunca el id de usuario como etiqueta.
5. **Trazas**: propaga el contexto entre servicios y colas; un tramo por operación que importe.
6. **Alertas por síntoma** que nota el usuario (errores, latencia) y no por causa; cada alerta enlaza a un procedimiento.
7. **Comprueba la telemetría**: provoca un error en local (`run_command`, con permiso) y verifica que aparece el log, sube la métrica y la traza se ve completa.

## Ejemplo
Pagos: log `pago.fallido` con id de petición, pasarela y código; contador `pagos_total{resultado}`; histograma de latencia de la pasarela; alerta si los fallos superan el 2 % durante 5 minutos con enlace al procedimiento.

## Versión compacta
Decide qué preguntas debe responder la telemetría. Logs estructurados con id de petición y sin datos sensibles; métricas de peticiones, errores y latencia sin etiquetas de alta cardinalidad; alertas por síntomas. Provoca un error y comprueba que se ve.

## Ampliación
- Muestreo de trazas: guarda siempre las que tienen error y un porcentaje de las normales.
- Cuida el coste: logs de depuración desactivados por defecto y retención acordada.
- Une log, métrica y traza con el mismo identificador para saltar de una a otra.

## Cuándo no usarla
Para definir objetivos de nivel de servicio y presupuestos de error (slo-y-alertas) o diagnosticar una caída en curso (incident-response).

## Formato de salida
Preguntas a responder, cambios de instrumentación en el código (diff), métricas y alertas propuestas y prueba hecha.

## Verificación
Ningún log ni etiqueta lleva secretos o datos personales y un error provocado aparece en log, métrica y traza.
