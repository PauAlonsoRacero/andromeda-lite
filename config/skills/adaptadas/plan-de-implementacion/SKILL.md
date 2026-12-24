---
name: plan-de-implementacion
description: "Convierte un diseño aprobado en un plan de implementación por tareas pequeñas (archivos, prueba que falla, cambio mínimo y comando de verificación) y lo ejecuta tarea a tarea con un punto de control tras cada una. Úsala cuando haya un diseño o una especificación aprobada y toque escribir o ejecutar el plan de implementación."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "read_file write_file edit_file run_command update_plan"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Plan de implementación"
  andromeda-triggers: "plan de implementación implementation plan escribe el plan ejecuta el plan ejecutar el plan desglosar en tareas desglosa tareas pequeñas tarea a tarea desde la especificación desde el diseño writing plan executing plan pla d'implementació executar el pla"
  andromeda-modes: "code, chat"
  andromeda-network: "none"
  andromeda-invocation: "both"
  upstream-repo: "obra/superpowers"
  upstream-path: "skills/writing-plans"
  upstream-commit: "22f0b463e7a5e579904dd6211a520321035526f7"
  upstream-license: "MIT"
  upstream-author: "Jesse Vincent"
  upstream-adaptation: "reescrita para Andromeda (no es copia literal)"
---
Un buen plan lo puede seguir alguien sin contexto: cada paso dice qué archivo, qué cambio y cómo se comprueba.

**Escribir el plan**
1. Alcance: si el diseño cubre varios subsistemas independientes, un plan por subsistema.
2. Lista los archivos que se crean o cambian y la responsabilidad de cada uno.
3. Divide en tareas de 2–5 pasos que dejen el proyecto en verde. Cada tarea:
   - **Archivos**: rutas exactas.
   - **Prueba**: nombre del test, qué afirma, comando y fallo esperado (rojo).
   - **Cambio**: firma exacta (nombre, parámetros, retorno) y lo mínimo para pasar.
   - **Verificación**: comando y salida que significa «hecho».
4. Autorrevisión: cada requisito del diseño tiene tarea; nada de «TODO», «etc.» ni pasos vagos; nombres coherentes entre tareas.
5. Guárdalo con `write_file` (docs/plan-tema.md) y carga las tareas con `update_plan`.

**Ejecutar el plan**
6. Una tarea cada vez (en `update_plan`, solo una en curso). Sigue los pasos, ejecuta la verificación con `run_command` y lee la salida.
7. Si no coincide: si el código está mal, busca la causa; si el plan está mal (contradice el diseño o una interfaz no existe), para y propón el cambio del plan antes de seguir.
8. Tras cada tarea: qué cambió y su evidencia, márcala hecha y sigue. Cada 3 tareas, o ante una duda de diseño, pide confirmación.
9. Al final: suite completa y repaso de los requisitos contra el diseño.

## Ejemplo
Tarea 2 · Archivos: app/tarifas.py y tests/test_tarifas.py · Prueba: descuento del 10 % para mayores de 65 (falla: la función no existe) · Cambio: tarifa(edad: int, base: float) -> float · Verificación: pytest tests/test_tarifas.py → 3 passed.

## Cuándo no usarla
Sin diseño acordado (primero, de la idea al diseño), para una tarea larga sin código (plan en archivos) o para un cambio de una línea.

## Formato de salida
Plan en Markdown con «Tarea N» y los cuatro campos; durante la ejecución, una línea de estado por tarea con su evidencia.

## Verificación
Cada tarea terminada tiene la salida de su comando de verificación y ningún requisito del diseño queda sin tarea.
