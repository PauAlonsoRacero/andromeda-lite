---
name: elegir-modelo-por-tarea
description: "Elige qué modelo local usar para una tarea según su perfil medido en el banco (clase, formato de herramientas, coste). Úsala cuando pregunten qué modelo conviene, cuál es mejor o más rápido para una tarea, o al cambiar de modelo."
license: MIT
metadata:
  version: "1.0.0"
  andromeda-model-profile: "true"
  andromeda-triggers: agente elegir elige eliges cambiar cambio modelo modelos conviene mac equipo recomiendas recomendado rapido rápido ollama gemma qwen phi lfm flint mimo cual cuál mejor benchmark banco which model choose
---
Para elegir modelo:

1. Identifica la tarea: chat, herramientas (agente), código, contexto largo o salida estructurada.
2. Lee el **perfil del modelo activo** que acompaña a esta skill y, si hace falta comparar, [criterios](references/criterios.md) con skill_resource.
3. Para herramientas o código, prefiere la clase «adaptado» con el formato medido; «compatible» sirve con aviso; «solo_chat» nunca para agente ni Code.
4. Entre modelos válidos, decide por coste medido (tok/s, latencia p50, energía por tarea) solo si la diferencia está medida en la misma suite.
5. Si el dato que decide la elección es «no medido», dilo y propone medirlo (Ajustes → Modelos → Verificar ahora) en lugar de suponer.

## Cuándo no usarla
Si la persona ya fijó un modelo y no pide cambiarlo, o la pregunta es sobre modelos en la nube sin medición local.

## Formato de salida
Recomendación en una línea, motivo con la cifra medida y su fuente, y qué falta por medir.

## Verificación
Cada cifra citada aparece en el perfil o en el banco; sin cifra medida, no se afirma la capacidad.
