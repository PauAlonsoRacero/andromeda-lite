# Compatibilidad con Ollama

Andromeda Lite funciona con **Ollama como único backend** (1.2). Al arrancar compara la versión de tu Ollama con esta tabla y,
si algo no está disponible, te lo dice en lenguaje llano y usa una alternativa. Las funciones no se «suponen»: las marcadas
como *verificado* se comprobaron en las notas de versión oficiales (19-oct-2026); el resto se detecta probando el servidor.

| Función | Versión mínima | Verificado | Qué pasa si falta |
|---|---|---|---|
| Herramientas del agente (llamadas nativas) | 0.3.0 | sí, notas de la 0.3.0 | el agente usa el modo estructurado (JSON), más limitado |
| Memoria semántica (`/api/embed`) | 0.3.4 | sí, notas de la 0.3.4 | la memoria busca por palabras |
| Salidas estructuradas (JSON Schema en `format`) | 0.5.0 | sí, notas de la 0.5.0 | se desactivan el extractor con modelo y la prueba de fiabilidad |
| Razonamiento (`think`) | 0.9.0 | sí, notas de la 0.9.0 | el pensamiento no se separa de la respuesta |
| Capacidades en `/api/show` | — | **no** (no se encontró la versión) | se detecta probando; si no hay, se asume modelo de chat |

## Qué cambia con la versión de Ollama

- **0.35.1+**: los modelos «decision» declaran sólo la capacidad `decision`. El selector de chat los oculta (F50).
- **0.40.0+**: en Apple Silicon los modelos compatibles corren en **MLX** por defecto. Las reglas de memoria y rendimiento son
  distintas; **el benchmark de Andromeda debe medirse en un Mac real**, no extrapolarse desde Linux o Windows.
- **0.40.2+**: Ollama **actualiza en segundo plano** los modelos ya descargados y conserva copias de seguridad temporales
  (ocupan disco). Si luego bajas a una versión **anterior a la 0.40**, tendrás que volver a descargar esos modelos.

## Tu versión

En un equipo con Windows (19-oct-2026) `ollama --version` indica el cliente **0.30.10**: cumple todos los mínimos de la tabla
(≥ 0.9.0), pero es anterior a 0.35.1 y 0.40.x, así que no le afectan todavía ni el filtrado de modelos «decision» ni la
actualización en segundo plano. Al subir a la 0.40.2+ conviene vigilar el espacio en disco (el panel «Estado» lo muestra).

## `/v1` (compatibilidad OpenAI)

Ollama expone rutas compatibles con OpenAI. Andromeda **no** las usa en lugar de las nativas: se perderían `think`,
`keep_alive` y `/api/ps`.
