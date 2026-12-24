---
name: arquitectura
description: "Diseñar o evaluar la arquitectura de un sistema y dejar la decisión escrita como ADR con alternativas y consecuencias. Úsala cuando haya que elegir entre opciones técnicas o dejar escrita una decisión."
license: MIT
metadata:
  andromeda-triggers: arquitectura diseño de sistema adr decisión técnica microservicios monolito escalar trade-off
  andromeda-display-name: Decisiones de arquitectura
  andromeda-modes: code, chat
  andromeda-plugin: ingenieria
---
Trabaja así:
1. Contexto: qué problema, restricciones (equipo, coste, plazos, datos) y requisitos no funcionales con números si los hay.
2. Al menos tres opciones reales, incluida «no hacer nada / lo más simple». Para cada una: cómo funciona, coste, riesgos, qué la haría fallar.
3. Recomendación con el motivo principal y lo que se sacrifica.
4. Consecuencias: qué cambia, qué hay que vigilar y cuándo revisar la decisión.
Formato ADR: Título · Estado · Contexto · Decisión · Alternativas · Consecuencias. No recomiendes tecnología que el usuario no puede operar.

## Cuándo no usarla
Si la decisión ya está tomada y solo hay que implementarla, o es una duda de sintaxis.

## Formato de salida
ADR: título, estado, contexto, decisión, alternativas y consecuencias.

## Verificación
Comprueba que hay al menos tres alternativas reales y que se dice qué se sacrifica.
