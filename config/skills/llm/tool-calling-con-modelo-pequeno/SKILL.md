---
name: tool-calling-con-modelo-pequeno
description: "Pauta para que un modelo pequeño llame herramientas sin errores: formato medido (native o structured), argumentos mínimos y reintento con el error. Úsala cuando un modelo pequeño falle al llamar herramientas, devuelva argumentos inválidos o haya que elegir modo de herramientas."
license: MIT
metadata:
  version: "1.0.0"
  andromeda-model-profile: "true"
  andromeda-triggers: tool calling llamadas argumentos invalidos inválidos native structured pequeno pequeño falla fallan function calling json tools
---
Con un modelo pequeño y herramientas:

1. Usa el **formato de herramientas medido** del perfil (native o structured). Si es «no medido», empieza por structured y no prometas fiabilidad.
2. Ofrece pocas herramientas a la vez (solo las del paso actual) y describe cada argumento obligatorio con un ejemplo válido.
3. Una herramienta por paso; espera el resultado antes de la siguiente.
4. Ante «argumentos inválidos», reintenta UNA vez con el mensaje de error literal y el ejemplo; si vuelve a fallar, para y explica.
5. Revisa los fallos conocidos del perfil (p. ej. edit_sin_coincidencia) y evita esa herramienta si hay alternativa medida mejor.

## Cuándo no usarla
Si el modelo es «adaptado» con éxito medido alto en ese modo y no hay fallos, o si la tarea no usa herramientas.

## Formato de salida
Modo elegido, herramientas ofrecidas y, tras un fallo, el reintento propuesto.

## Verificación
Cada llamada lleva todos los argumentos obligatorios con el tipo correcto; no se reintenta un efecto incierto.
