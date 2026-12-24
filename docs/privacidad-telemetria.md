# Telemetría de Andromeda Lite

`ANDROMEDA_TELEMETRY_ENABLED=true` (valor por defecto) activa **trazas locales**: por cada turno se guardan rondas,
herramienta, duración y resultado en `data/traces.db` (SQLite en tu volumen). Esa información **no sale de tu equipo**:
no hay exportador (OTLP, Jaeger, Sentry…) ni envío a ningún servidor. Para desactivarla: `ANDROMEDA_TELEMETRY_ENABLED=false`.
La única petición saliente que hace la app por sí sola es la comprobación opcional de versión nueva (lectura a GitHub,
sin datos tuyos).
