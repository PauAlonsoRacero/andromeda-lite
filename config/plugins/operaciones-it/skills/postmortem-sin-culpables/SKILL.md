---
name: postmortem-sin-culpables
description: "Dirige la revisión posterior a un incidente sin buscar culpables: cronología verificada, impacto medido, causa raíz y factores contribuyentes (cinco porqués), qué funcionó y qué no, acciones correctivas y preventivas con responsable y fecha, y seguimiento hasta cerrarlas. Úsala cuando pidan un postmortem, una revisión posterior al incidente, la cronología de un incidente o el informe de causa raíz."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "read_file write_file"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Postmortem sin culpables"
  andromeda-triggers: "postmortem post-mortem pir revisión posterior al incidente análisis de causa raíz cronología del incidente sin culpables blameless cinco porqués 5 porqués lecciones aprendidas del incidente informe de causa raíz acciones preventivas incident review root cause analysis informe postincidente"
  andromeda-modes: "code, chat"
  andromeda-network: "none"
  andromeda-invocation: "both"
  upstream-repo: "alirezarezvani/claude-skills"
  upstream-path: "engineering-team/skills/incident-commander"
  upstream-commit: "b0f2dfc1c27038155a910f7bc045d68b6e583a93"
  upstream-license: "MIT"
  upstream-author: "Alireza Rezvani"
  upstream-adaptation: "reescrita para Andromeda (no es copia literal)"
---
Revisión orientada a mejorar el sistema, no a señalar personas: describe decisiones con la información que había en ese momento. El informe se guarda con acceso restringido.

1. **Resumen**: qué pasó, cuánto duró, a quién afectó y gravedad (SEV1 a SEV4).
2. **Cronología** con hora de cada evento (detección, aviso, diagnóstico, mitigación, resolución), fuente de cada dato y tiempos clave: detección, respuesta y resolución.
3. **Impacto**: usuarios, ingresos o SLA afectados, con las cifras que se puedan comprobar; lo estimado se marca como tal.
4. **Causa raíz** con cinco porqués hasta llegar a algo del proceso o del sistema, más los factores contribuyentes.
5. **Qué funcionó y qué no**: detección, comunicación, herramientas y documentación.
6. **Acciones**: correctivas (arreglan esto) y preventivas (evitan que se repita), con responsable, fecha y prioridad; máximo las que se puedan cumplir.
7. **Seguimiento**: revisión de las acciones a 30 días y cierre del informe.

## Ejemplo
Caída de 47 minutos por certificado caducado. Porqué 1: no se renovó; 2: el aviso iba a un buzón sin dueño; 3: el inventario no tenía responsable. Causa raíz: inventario sin propietarios. Acción: asignar propietario a cada certificado, responsable: operaciones, fecha: 15/12.

## Cuándo no usarla
Para atender la incidencia mientras sigue abierta o clasificar un ticket.

## Formato de salida
Informe con resumen, cronología en tabla, impacto, causa raíz, factores, acciones (id | acción | responsable | fecha | estado) y lecciones.

## Verificación
No hay nombres como causa, cada hecho de la cronología tiene fuente, y toda acción tiene responsable y fecha.
