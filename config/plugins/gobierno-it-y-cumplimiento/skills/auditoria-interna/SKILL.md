---
name: auditoria-interna
description: "Planifica y ejecuta una auditoría interna de un sistema de gestión (ISO 27001, ISO 9001, ENS o procedimientos propios): programa por prioridades, plan y lista de verificación, muestreo de evidencias, clasificación de hallazgos (no conformidad mayor o menor, observación, oportunidad de mejora), informe y seguimiento de acciones. Úsala cuando pidan preparar o realizar una auditoría interna, un informe de auditoría o clasificar hallazgos."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "read_file write_file search_files"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Auditoría interna"
  andromeda-triggers: "auditoría interna programa de auditoría plan de auditoría lista de verificación hallazgos no conformidad mayor no conformidad menor observación evidencias de auditoría muestreo reunión de apertura reunión de cierre informe de auditoría auditor interno internal audit audit findings nonconformity auditoria interna"
  andromeda-modes: "code, chat"
  andromeda-network: "none"
  andromeda-invocation: "both"
  upstream-repo: "alirezarezvani/claude-skills"
  upstream-path: "ra-qm-team/skills/isms-audit-expert"
  upstream-commit: "b0f2dfc1c27038155a910f7bc045d68b6e583a93"
  upstream-license: "MIT"
  upstream-author: "Alireza Rezvani"
  upstream-adaptation: "reescrita para Andromeda (no es copia literal)"
---
Auditoría con independencia y trazabilidad; el auditor no audita su propio trabajo. Las evidencias se leen en local con `read_file` y se citan, no se copian a terceros.

1. **Programa**: frecuencia según riesgo, resultados previos y cambios; cobertura de todo el alcance en el ciclo.
2. **Plan**: objetivo, alcance, criterios (norma o procedimiento), equipo auditor, auditados, fechas y confidencialidad.
3. **Lista de verificación**: por requisito, la pregunta, la evidencia esperada y el método (entrevista, documento, observación o prueba).
4. **Reunión de apertura**: alcance, método, calendario y canal de dudas.
5. **Evidencias**: muestra y su criterio, referencia al registro; hecho observado, no opinión.
6. **Hallazgos**: criterio incumplido, evidencia, causa y clasificación (no conformidad mayor si falla un requisito o el sistema; menor si es puntual; observación; oportunidad de mejora).
7. **Reunión de cierre** e informe con conclusión sobre la conformidad.
8. **Seguimiento**: acción correctiva con responsable y fecha, y verificación de su eficacia.

## Ejemplo
Requisito: copias de seguridad probadas. Evidencia: el registro de restauración es de hace 14 meses. Hallazgo: no conformidad menor; criterio: procedimiento PR-07, restauración semestral; causa: sin responsable asignado; acción: asignar responsable y probar antes del 15/02.

## Cuándo no usarla
Para evaluar a un proveedor (gestión de proveedores) o revisar la documentación de un proyecto de software.

## Formato de salida
Plan de auditoría, lista de verificación en tabla y el informe: hallazgo | criterio | evidencia | clasificación | acción | responsable | fecha.

## Verificación
Cada hallazgo cita criterio y evidencia, la clasificación está justificada y toda no conformidad tiene acción con responsable y fecha.
