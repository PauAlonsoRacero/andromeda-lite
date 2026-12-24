---
name: acta-de-constitucion-proyecto
description: "Redacta el acta de constitución de un proyecto (project charter) para su aprobación: justificación, objetivos medibles, alcance y exclusiones, entregables, hitos, presupuesto, supuestos y restricciones, interesados y responsabilidades, amenazas iniciales, criterios de éxito y autoridad del director de proyecto. Úsala cuando pidan un acta de constitución, un project charter o el documento de arranque y aprobación de un proyecto."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "read_file write_file"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Acta de constitución del proyecto"
  andromeda-triggers: "acta de constitución project charter arranque del proyecto autorización del proyecto patrocinador sponsor criterios de éxito justificación del proyecto alcance y exclusiones objetivos smart documento de inicio kick-off acta de constitució del projecte"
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
Documento corto que autoriza el proyecto y fija el marco; sin aprobación del patrocinador no hay proyecto. Los borradores se guardan en local.

1. **Justificación**: problema u oportunidad, beneficio esperado y alineación con la estrategia.
2. **Objetivos SMART**: específicos, medibles, con fecha, y el indicador de cada uno.
3. **Alcance y exclusiones**: qué entra, qué no entra y entregables principales.
4. **Hitos y calendario** de alto nivel con las fechas supuestas.
5. **Presupuesto** y fuente de financiación, con el margen de contingencia.
6. **Supuestos y restricciones**: lo que se da por cierto sin comprobar y los límites de plazo, coste o recursos.
7. **Interesados y RACI**: patrocinador, director de proyecto, equipo, usuarios y proveedores, con quién decide.
8. **Riesgos iniciales** (los tres principales) y criterios de éxito.
9. **Autoridad** del director y aprobación con firma y fecha.

## Ejemplo
Proyecto «Migración del correo a la nube»: objetivo, migrar 250 buzones antes del 30/06 con menos de 4 horas de corte total; exclusión: archivado histórico; presupuesto 28.000 euros más 10 % de contingencia; supuesto: licencias disponibles en abril; patrocinador: director de operaciones.

## Cuándo no usarla
Para el plan detallado con tareas y diagrama de Gantt (plan de proyecto) o el seguimiento del proyecto en marcha.

## Formato de salida
Documento de dos páginas con las nueve secciones, tabla RACI y bloque de firmas.

## Verificación
Cada objetivo tiene indicador y fecha, las exclusiones y los supuestos están escritos y figura quién aprueba y autoriza.
