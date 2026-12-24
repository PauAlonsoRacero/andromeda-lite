---
name: desarrollo-de-funcionalidad
description: "Guía el desarrollo de una funcionalidad en un proyecto existente de principio a fin: entender lo pedido, explorar el código y sus convenciones, aclarar dudas, elegir un enfoque, implementar con tests y revisar. Úsala cuando pidan añadir una funcionalidad nueva a un repositorio o proyecto que ya existe."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "list_dir find_files search_files find_symbol read_symbol read_file update_plan edit_file write_file run_command"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Desarrollo de una funcionalidad"
  andromeda-triggers: "nueva funcionalidad añadir funcionalidad implementar feature añade una función al proyecto desarrollar feature nueva característica integrar en el código existente feature development add feature implement feature build feature nova funcionalitat"
  andromeda-modes: "code"
  andromeda-network: "none"
  andromeda-invocation: "both"
  andromeda-authorship: "propia: texto escrito para Andromeda (licencia del proyecto)"
  andromeda-inspiration: "anthropics/claude-plugins-official, plugins/feature-dev (Apache-2.0, Anthropic): fases de descubrimiento, exploración, preguntas, arquitectura, implementación y revisión; texto propio"
---
Fases, en orden. No empieces a escribir código antes de la fase 4.

1. **Entender**: resume en dos o tres frases qué se pide y para quién. Si es ambiguo, pregunta. Crea el plan de fases con `update_plan`.
2. **Explorar el código**: estructura con `list_dir` y `find_files`; busca una funcionalidad parecida ya hecha con `search_files` y `find_symbol` y léela entera con `read_symbol` o `read_file`. Anota: archivos que habrá que tocar, convenciones (nombres, errores, tests) y puntos de integración.
3. **Aclarar**: lista las dudas concretas que cambian el resultado (casos límite, errores, permisos, compatibilidad, rendimiento) y espera las respuestas.
4. **Enfoque**: propone dos opciones (cambio mínimo reutilizando lo que hay, o versión más limpia) con su coste y recomienda una. Espera el visto bueno.
5. **Implementar**: test que falla primero, cambio mínimo con `edit_file` o `write_file`, siguiendo las convenciones del paso 2; actualiza `update_plan` al cerrar cada tarea.
6. **Revisar**: ejecuta los tests con `run_command` (con permiso), relee el diff buscando fallos y duplicación y resume qué se hizo, qué se probó y qué no.

Para diseños grandes, apóyate en de-idea-a-diseno y plan-de-implementacion.

## Ejemplo
«Exportar facturas a CSV»: ya existe exportación a PDF en facturas/export.py → mismo patrón; duda: ¿separador «;» o «,»? → «;»; opción mínima elegida; test de una factura con acentos; 2 archivos tocados; tests en verde.

## Versión compacta
Entiende lo pedido. Busca en el proyecto algo parecido ya hecho y copia su forma de hacerlo. Pregunta las dudas que cambien el resultado. Pide visto bueno al enfoque. Implementa con un test y pásalos.

## Ampliación
- Antes de implementar, enumera qué puede romperse fuera del cambio (llamadores, migraciones, configuración).
- Divide la funcionalidad en entregas que funcionen solas si toca más de cinco archivos.
- Documenta la funcionalidad donde el proyecto lo haga (README, docs, CHANGELOG).
- Revisión final con ojos frescos: lee el diff entero como si fuera de otra persona.

## Cuándo no usarla
Para corregir un fallo (debugging), un cambio de una línea, o un proyecto que empieza de cero sin código previo (de-idea-a-diseno).

## Formato de salida
Resumen por fases: lo entendido, hallazgos del código, preguntas, enfoque elegido, cambios hechos y resultado de los tests.

## Verificación
El código nuevo sigue las convenciones encontradas, hay tests que fallaban antes y pasan después, y nada se implementó sin visto bueno.
