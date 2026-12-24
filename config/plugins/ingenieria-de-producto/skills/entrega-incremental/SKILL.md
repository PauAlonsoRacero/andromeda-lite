---
name: entrega-incremental
description: "Implementa un cambio grande por incrementos finos y verificables: cada corte se implementa, se prueba y se comprueba antes del siguiente, el sistema queda siempre funcionando, se toca solo lo que la tarea pide y lo que se ve fuera de alcance se anota sin arreglarlo. Úsala cuando haya que implementar un cambio que toca varios archivos poco a poco, por incrementos o sin escribir todo de golpe."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "read_file find_files search_files edit_file write_file run_command command_output update_plan skill_resource"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Entrega incremental"
  andromeda-triggers: "por incrementos incremental poco a poco paso a paso verificando no escribas todo de golpe cambio grande en varios archivos implementar por partes cortes finos thin slices incremental implementation feature flag implementa i prova"
  andromeda-modes: "code, chat"
  andromeda-network: "none"
  andromeda-invocation: "both"
  upstream-repo: "addyosmani/agent-skills"
  upstream-path: "skills/incremental-implementation"
  upstream-commit: "57d90c8b288b6d87787e6451f24af6e095ef4488"
  upstream-license: "MIT"
  upstream-author: "Addy Osmani"
  upstream-adaptation: "reescrita para Andromeda (no es copia literal)"
---
Objetivo: que en ningún momento haya más de un incremento sin probar.

Ciclo por incremento: **implementa** lo mínimo completo → **prueba** (`run_command` con la suite o el test del corte) → **comprueba** que hace lo que debe → **marca** el paso en `update_plan` → siguiente.

1. **Corta** antes de escribir: lista los incrementos en `update_plan`. Estrategias en `references/estrategias-de-corte.md`: vertical (preferida), contrato primero o riesgo primero.
2. **Regla 0, sencillez**: antes de escribir, «¿qué es lo más simple que funciona?»; después, «¿se puede con menos?». Tres líneas parecidas son mejores que una abstracción prematura.
3. **Regla 0,5, alcance**: toca solo lo que la tarea pide. No «limpies» código vecino, no reordenes importaciones de archivos que no cambias, no borres comentarios que no entiendes, no añadas extras. Lo que veas, anótalo en una lista «visto y no tocado» y ofrécelo como tareas aparte.
4. **Siempre en verde**: tras cada incremento la suite pasa y la app arranca. Si un incremento falla, se arregla antes de seguir; no se acumulan.
5. **Tamaño**: si vas a escribir más de unas 100 líneas sin probar, el incremento es demasiado grande: pártelo.
6. **Cambios a medias visibles**: si algo no puede quedar a medias delante del usuario, ponlo tras un interruptor apagado por defecto (`references/estrategias-de-corte.md`).
7. **Revisa el conjunto** al final: diff completo, suite completa, y la lista «visto y no tocado».

## Ejemplo
Añadir etiquetas a las notas: 1) modelo y migración + test (verde) → 2) crear y listar etiquetas en la API + test → 3) asignar etiqueta a una nota de punta a punta → 4) filtrar por etiqueta. Visto y no tocado: la función de búsqueda tiene una importación sin usar (otra tarea).

## Versión compacta
Divide el trabajo en pasos pequeños. En cada paso: cambia poco, ejecuta los tests, comprueba que funciona y solo entonces sigue. No toques nada que la tarea no pida; apunta lo que veas para después.

## Ampliación
- Antes de cada incremento, relee el archivo: otro paso puede haberlo cambiado.
- Si un incremento destapa que el plan era malo, para y replantea los pasos restantes en lugar de forzar el plan.
- Mide el tiempo de la suite: si pasa de unos 90 s, ejecuta solo los tests del área en cada incremento y la suite completa cada pocos.

## Cuándo no usarla
Para un cambio de una sola función (hazlo directamente), para planificar sin implementar (plan-de-implementacion o cortes-verticales) o para un ciclo de test primero estricto (tdd-rojo-verde).

## Formato de salida
Lista de incrementos con su estado y la prueba que lo verificó, y la lista «visto y no tocado».

## Verificación
Cada incremento tiene una ejecución de tests en verde asociada, el diff no toca nada fuera de alcance y la suite completa pasa al final.
