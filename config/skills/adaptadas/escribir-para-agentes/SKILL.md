---
name: escribir-para-agentes
description: "Escribe o poda textos que va a leer un agente (una skill, el ANDROMEDA.md o AGENTS.md, un prompt o una instrucción de sistema): descripción que activa bien, pasos con criterio de terminado, referencia aparte, palabras guía y fuera lo que el modelo ya hace solo. Úsala cuando pidan escribir o mejorar un prompt, una skill o las instrucciones para un agente."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "read_file search_files edit_file write_file"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Escribir para agentes"
  andromeda-triggers: "escribir un prompt mejorar el prompt instrucciones de sistema system prompt prompt para el agente escribir skill descripción de la skill instrucciones para agentes writing for agents prompt engineering redactar prompt escriure un prompt improve prompt coding agent prompt del agente largo pódalo system prompt write prompt agent"
  andromeda-modes: "chat, code"
  andromeda-network: "none"
  andromeda-invocation: "both"
  upstream-repo: "mattpocock/skills"
  upstream-path: "skills/productivity/writing-for-agents"
  upstream-commit: "4cf254eb8ad1036500595515332f8b3030c25cce"
  upstream-license: "MIT"
  upstream-author: "Matt Pocock"
  upstream-adaptation: "reescrita para Andromeda (no es copia literal)"
---
Un texto para agentes se juzga por si el agente sigue el mismo proceso cada vez, no por lo bonito que queda.

1. **Dos costes**: lo que se carga siempre (descripciones, instrucciones del proyecto) gasta contexto en cada turno; lo que se carga bajo demanda solo cuando hace falta. Pon arriba solo lo que todos los casos necesitan.
2. **Puntero que activa**: una descripción dice qué es y cuándo usarlo, con la palabra clave delante y un disparador por cada caso distinto (los sinónimos del mismo caso cuentan como uno).
3. **Pasos con criterio de terminado**: cada paso acaba en una condición comprobable («cada archivo modificado tiene su test»), no en una vaga («entender el código»).
4. **Referencia aparte**: definiciones y reglas largas en un archivo propio al que se llega con un puntero; los pasos, en el principal.
5. **Palabras guía**: sustituye frases repetidas por un concepto que el modelo ya conoce (rojo, ajustado, línea base) y úsalo siempre igual.
6. **En positivo**: di qué hacer; una prohibición pone delante justo lo que quieres evitar. Reserva el «nunca» para lo que de verdad es peligroso y explica el porqué.
7. **Poda**: quita lo que el modelo ya hace por defecto, lo duplicado y lo que repite el entorno (comandos que ya están en los scripts del proyecto).

Lee el texto actual con `read_file`, busca duplicados con `search_files` y aplica cambios con `edit_file` solo con visto bueno.

## Ejemplo
Antes: «Es MUY importante que SIEMPRE revises bien el código y no te olvides de nada». Después: «Revisa el diff hasta que cada función cambiada tenga un test que la cubra». Más corto, con criterio de terminado y sin mayúsculas.

## Versión compacta
Arriba solo lo que siempre hace falta. Descripción con qué es y cuándo usarlo. Cada paso termina en algo comprobable. Di qué hacer, no qué evitar. Quita lo que el modelo ya hace solo y lo repetido.

## Ampliación
- Divide un texto en dos cuando los pasos siguientes tienten al agente a correr en el actual.
- Prueba el texto con dos o tres casos reales antes y después del cambio; si no mejora, no se cambia.
- Para modelos pequeños: frases cortas, una instrucción por línea y un ejemplo resuelto.

## Cuándo no usarla
Para documentación para personas (technical-writing) o para crear y evaluar una skill completa (crear-skill).

## Formato de salida
Texto propuesto (o diff) y una lista corta de qué se quitó, qué se movió y por qué.

## Verificación
Cada paso tiene criterio de terminado, no hay instrucciones duplicadas y el texto es igual o más corto que antes.
