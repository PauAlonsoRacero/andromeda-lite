---
name: registro-de-riesgos-proyecto
description: "Mantiene el registro de riesgos de un proyecto: identificación por categorías, probabilidad e impacto, puntuación, respuesta (evitar, mitigar, transferir o aceptar), disparadores, responsable, plan de contingencia, reserva y revisión periódica. Úsala cuando pidan un registro de riesgos de proyecto, evaluar los riesgos de un plan de proyecto o revisar los riesgos en el seguimiento."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "read_file write_file"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Registro de riesgos del proyecto"
  andromeda-triggers: "registro de riesgos del proyecto riesgos del proyecto riesgo de proyecto disparador plan de contingencia reserva de contingencia respuesta al riesgo evitar mitigar transferir aceptar responsable del riesgo project risk register risk log risks and issues registre de riscos del projecte"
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
Registro vivo del proyecto, revisado en cada seguimiento; distingue riesgo (puede ocurrir) de problema (ya ocurrió). Se guarda en local.

1. **Identificar** por categorías: alcance, plazo, coste, recursos, técnicos, proveedores, organizativos y externos; mediante revisión del plan, supuestos y lecciones de proyectos anteriores.
2. **Redactar** cada riesgo como causa, evento y consecuencia: «Si el proveedor retrasa las licencias, no podremos migrar en abril y se retrasará el cierre».
3. **Puntuar**: probabilidad (1 a 5) por impacto (1 a 5); las escalas figuran en el registro.
4. **Responder**: evitar, mitigar, transferir o aceptar; acción concreta, coste y fecha.
5. **Disparador y contingencia**: señal que indica que ocurre y qué se hace entonces; reserva de tiempo o de presupuesto asociada.
6. **Responsable** con nombre, que no tiene por qué ser quien lo trata.
7. **Revisar**: cada seguimiento, con riesgos cerrados, nuevos y cambios de puntuación; escalar a dirección los de puntuación alta.

## Ejemplo
R-04: si el proveedor retrasa las licencias, la migración pasa de abril a junio. P4, I4 = 16 (alto). Respuesta: mitigar, pedir las licencias ya y buscar un segundo proveedor; disparador: sin confirmación el 10/04; reserva: 5 días; responsable: compras.

## Cuándo no usarla
Para el análisis de riesgos de seguridad de los activos de TI (análisis de riesgos) o un incidente en curso.

## Formato de salida
Tabla: id | riesgo (causa, evento, consecuencia) | P | I | puntuación | respuesta | disparador | responsable | estado.

## Verificación
Cada riesgo alto tiene respuesta, responsable y fecha, y el registro se revisó en el último seguimiento.
