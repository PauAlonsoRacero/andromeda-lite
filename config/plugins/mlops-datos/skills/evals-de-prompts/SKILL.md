---
name: evals-de-prompts
description: "Construye y ejecuta evals de prompts, skills o agentes con modelos locales: casos con aserciones comprobables (texto, regex, JSON válido, herramienta usada), varias repeticiones por caso con semilla fija, línea base frente a candidata, pass^k, casos críticos y veredicto de regresión. Úsala cuando pidan evaluar un prompt, comparar dos versiones de un prompt o comprobar que un cambio no empeora al agente."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "read_file write_file run_command run_analysis"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Evals de prompts y agentes"
  andromeda-triggers: "evals eval de prompts evals del prompt comparar prompts dos versiones del prompt regresión del prompt banco de casos pass@k pass^k aserciones prompt engineering prompt regression llm evals avaluar prompts"
  andromeda-modes: "code, chat"
  andromeda-network: "none"
  andromeda-invocation: "both"
  upstream-repo: "alirezarezvani/claude-skills"
  upstream-path: "engineering/agent-regression-evals/skills/agent-regression-evals"
  upstream-commit: "b0f2dfc1c27038155a910f7bc045d68b6e583a93"
  upstream-license: "MIT"
  upstream-author: "Alireza Rezvani"
  upstream-adaptation: "reescrita para Andromeda (no es copia literal)"
---
Un cambio de prompt sin eval es una opinión. Con modelos locales la variación entre ejecuciones es grande: nunca compares una sola ejecución.

Entorno de empresa: entornos separados (desarrollo, preproducción, producción), paso a producción aprobado por alguien distinto de quien entrena y registro de datos, versión y métricas como evidencia.

1. **Casos** (15–40): reales y variados, incluidos los difíciles y los que deben NEGARSE o no usar una herramienta. Cada caso: entrada, salida esperada y aserciones comprobables (contiene, regex, JSON válido con campos, herramienta llamada o prohibida). Marca los críticos.
2. **Congela** una parte como validación: no se toca para «arreglar» resultados.
3. **Ejecuta** línea base y candidata con el MISMO modelo, temperatura y semillas, k ≥ 3 repeticiones por caso (`run_command` con el script de evals del proyecto). Guarda una fila JSONL por intento: caso, intento, pasa, tokens, tiempo y herramientas usadas.
4. **Mide**: pass@k (acierta alguna vez) y pass^k (acierta todas: la fiabilidad que vive el usuario); primero la media por caso y después entre casos (los intentos de un mismo caso no son independientes). Con `run_analysis`: diferencia pareada por caso con su IC del 95 %.
5. **Bloquea** si baja de forma significativa, si un caso crítico que siempre pasaba falla alguna vez, si falta un caso de la base o si aparece una herramienta prohibida. Avisa si el coste (tokens, tiempo) sube más de lo acordado.
6. **Inestables**: si pasan y fallan sin cambios, a cuarentena con responsable y fecha de caducidad; los críticos nunca.

## Ejemplo
Prompt v2 frente a v1, 24 casos × 3 intentos con el mismo modelo local: pass^3 de 0,71 a 0,79; IC de la diferencia [+0,02; +0,14]; ningún crítico falla → se acepta v2. Tokens +6 %, dentro del margen.

## Cuándo no usarla
Para elegir qué modelo usar en una tarea o preparar un contexto largo (skills de uso de LLM) o para tests de código normales.

## Formato de salida
Tabla caso | base | candidata | crítico, métricas globales con IC y veredicto (acepta / bloquea / decide una persona).

## Verificación
Mismo modelo y semillas en ambas versiones, k ≥ 3, validación congelada y veredicto calculado, no estimado.
