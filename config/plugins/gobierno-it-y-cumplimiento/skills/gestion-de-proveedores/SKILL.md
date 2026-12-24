---
name: gestion-de-proveedores
description: "Evalúa y supervisa proveedores y terceros críticos: clasificación por criticidad, cuestionario de seguridad y cumplimiento, requisitos contractuales de nivel de servicio, confidencialidad y encargo del tratamiento, cuadro de mando del proveedor, revisión periódica y plan de salida. Úsala cuando pidan evaluar un proveedor, valorar el riesgo de terceros, preparar un cuestionario de seguridad o revisar el desempeño de un proveedor."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "read_file write_file"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Gestión de proveedores y terceros"
  andromeda-triggers: "proveedor proveedores evaluación de proveedores riesgo de terceros tercero crítico cuestionario de seguridad due diligence homologación de proveedores cuadro de mando de proveedor encargado del tratamiento plan de salida desempeño del proveedor vendor risk third-party risk supplier assessment proveïdors"
  andromeda-modes: "code, chat"
  andromeda-network: "none"
  andromeda-invocation: "both"
  upstream-repo: "alirezarezvani/claude-skills"
  upstream-path: "business-operations/skills/vendor-management"
  upstream-commit: "b0f2dfc1c27038155a910f7bc045d68b6e583a93"
  upstream-license: "MIT"
  upstream-author: "Alireza Rezvani"
  upstream-adaptation: "reescrita para Andromeda (no es copia literal)"
---
Gestión de terceros con criterios fijados antes de mirar a los candidatos. Los datos del proveedor y las ofertas se tratan en local con `read_file`.

1. **Criticidad**: nivel 1 (crítico: sin él se para el negocio o accede a datos sensibles), 2 (importante) o 3 (menor); decide la profundidad del análisis.
2. **Evaluación inicial**: financiera, seguridad (certificaciones, ISO 27001 o ENS, pruebas, incidentes), cumplimiento (RGPD, subencargados, ubicación de los datos) y continuidad.
3. **Cuestionario**: preguntas concretas con evidencia solicitada, no solo «sí o no».
4. **Contrato**: nivel de servicio con penalizaciones, confidencialidad, encargo del tratamiento, derecho de auditoría, notificación de incidentes con plazo, subcontratación y condiciones de salida y devolución de datos.
5. **Aprobación**: decisión documentada (aprobar, aprobar con condiciones o rechazar) por quien tiene la competencia, distinta de quien lo propone.
6. **Seguimiento**: indicadores de servicio, incidentes, revisión anual (trimestral en nivel 1) y cuadro de mando.
7. **Salida**: plan de transición, copia de datos y alternativa.

## Ejemplo
Proveedor de copias en la nube, nivel 1: certificado ISO 27001 vigente (evidencia), datos en la UE, pero sin cláusula de notificación de incidentes. Decisión: aprobar con condición de añadirla antes de firmar; revisión trimestral; responsable: compras y seguridad.

## Cuándo no usarla
Para revisar las cláusulas legales de un contrato (revisión de contrato) o para negociar un precio.

## Formato de salida
Ficha: proveedor | nivel | requisito | evidencia | resultado | condición | decisión | responsable | próxima revisión.

## Verificación
El nivel de criticidad está motivado, cada requisito tiene evidencia o queda como hueco y la decisión la firma una persona distinta de quien propone.
