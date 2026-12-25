# Telemetría de Andromeda Lite

`ANDROMEDA_TELEMETRY_ENABLED=true` (valor por defecto) activa **trazas locales**: por cada turno se guardan rondas,
herramienta, duración y resultado en `data/traces.db` (SQLite en tu volumen). Esa información **no sale de tu equipo**:
no hay exportador (OTLP, Jaeger, Sentry…) ni envío a ningún servidor. Para desactivarla: `ANDROMEDA_TELEMETRY_ENABLED=false`.
La única petición saliente que hace la app por sí sola es la comprobación opcional de versión nueva (lectura a GitHub,
sin datos tuyos).

## Pasos guardados de un turno del agente

Mientras el agente trabaja, cada paso terminado se guarda en `<datos>/turn_log/` para poder reanudarlo si la app se cierra.
Se quitan los secretos y las imágenes, el archivo solo lo puede leer tu usuario y no sale de tu equipo. Se borra al terminar,
cancelar o fallar el turno y al borrar la conversación; lo que quede caduca a los 7 días o al pasar de 100 MB. No se escribe en
incógnito ni con `write_transcripts=false`. Para desactivarlo: `ANDROMEDA_TURN_LOG=0`.

## Diario de acciones

Antes de cada acción que cambia algo, el agente la apunta en `<datos>/agent_effects.db`: nombre de la herramienta, huella de los argumentos y,
si es un archivo, su ruta, la ruta de la carpeta de trabajo y la huella de cómo estaba y cómo va a quedar. Nunca se guarda el contenido, la orden
ni el mensaje. Sirve para que, tras un cierre inesperado, se compruebe qué pasó en lugar de repetirlo. En incógnito solo vive en memoria. Se escribe
también con `write_transcripts=false`, porque no contiene la conversación. Se borra con la conversación y a los 7 días. Para desactivarlo:
`ANDROMEDA_EFFECT_LEDGER=0` (al reanudar una tarea que esperaba tu permiso se usa igualmente).
