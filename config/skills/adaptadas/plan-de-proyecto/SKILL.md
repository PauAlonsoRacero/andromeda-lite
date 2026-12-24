---
name: plan-de-proyecto
description: "Planifica un proyecto ya autorizado: EDT con paquetes de trabajo, cronograma con hitos, dependencias y camino crítico, diagrama de Gantt, matriz RACI, recursos y línea base para el seguimiento. Úsala cuando pidan planificar un proyecto, una EDT, un diagrama de Gantt, el cronograma con hitos o una matriz RACI."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "read_file write_file create_document"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Plan de proyecto (EDT, cronograma y RACI)"
  andromeda-triggers: "plan de proyecto planificar el proyecto gestión de proyectos project management gantt diagrama de gantt edt wbs hitos cronograma camino crítico dependencias matriz raci línea base recursos del proyecto gestió de projectes pla de projecte"
  andromeda-modes: "code, chat"
  andromeda-network: "none"
  andromeda-invocation: "both"
  upstream-repo: "alirezarezvani/claude-skills"
  upstream-path: "project-management/skills/senior-pm"
  upstream-commit: "b0f2dfc1c27038155a910f7bc045d68b6e583a93"
  upstream-license: "MIT"
  upstream-author: "Alireza Rezvani"
  upstream-adaptation: "reescrita para Andromeda (no es copia literal)"
---
Plan de ejecución de un proyecto ya autorizado: el acta de constitución, el informe de estado y el registro de riesgos tienen su propia skill. Los planes se guardan en local con versión y fecha.

1. **Punto de partida**: objetivo, alcance, fechas y restricciones del acta de constitución; si no existe, pídela antes de planificar.
2. **EDT** (desglose del trabajo): entregables → paquetes de trabajo de 1–5 días con un responsable cada uno.
3. **Cronograma**: duración y dependencias de cada paquete, hitos con fecha y camino crítico. Deja un margen explícito (10–20 %) en lugar de inflar cada tarea.
4. **RACI** por entregable: quién lo hace (R), quién responde (A, solo uno), a quién se consulta (C) y a quién se informa (I).
5. **Recursos y presupuesto**: dedicación por persona, coste por paquete y reserva; marca como supuesto lo que no esté confirmado.
6. **Línea base**: el plan aprobado se guarda como versión base; el avance se mide por entregables terminados y los cambios de alcance o fecha pasan por control de cambios con aprobación del patrocinador.
7. Si piden archivo, genera la hoja o el documento con `create_document`; si no, Markdown con `write_file`. Si hay un plan previo, léelo con `read_file` y actualízalo.

## Ejemplo
| Paquete | Duración | Depende de | Responsable | Hito |
|---|---|---|---|---|
| Inventario de buzones | 3 d | — | Ana | — |
| Piloto con 20 usuarios | 5 d | Inventario | Luis | H1: piloto validado (12/05) |

## Cuándo no usarla
Para una lista rápida de pendientes (gestión de tareas), priorizar un backlog, escribir una especificación de producto, el acta de constitución, el informe de estado o los riesgos del proyecto.

## Formato de salida
Secciones EDT · Cronograma (tabla con dependencias e hitos) · RACI · Recursos · Línea base.

## Verificación
Cada paquete tiene responsable y fecha, cada entregable un único A y el camino crítico y los supuestos están indicados.
