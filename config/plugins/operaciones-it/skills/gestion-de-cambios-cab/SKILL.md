---
name: gestion-de-cambios-cab
description: "Gestiona un cambio en producción según ITIL: solicitud de cambio (RFC), tipo (estándar, normal o de emergencia), evaluación de riesgo e impacto, plan de implantación, pruebas y retroceso, aprobación del comité de cambios (CAB), ventana de mantenimiento y revisión posterior. Úsala cuando pidan una solicitud de cambio, preparar el CAB, evaluar el riesgo de un cambio o planificar una ventana de mantenimiento."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "read_file write_file"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Gestión de cambios y CAB"
  andromeda-triggers: "solicitud de cambio rfc cab comité de cambios change advisory board ventana de mantenimiento cambio estándar cambio normal cambio de emergencia plan de retroceso aprobación del cambio gestión de cambios change management change request itil revisión posterior del cambio gestió de canvis"
  andromeda-modes: "code, chat"
  andromeda-network: "none"
  andromeda-invocation: "both"
  andromeda-authorship: "propia: escrita desde cero para Andromeda (licencia del proyecto)"
---
Control de cambios con segregación de funciones: quien propone el cambio no lo aprueba. Andromeda prepara los documentos; la ejecución en producción la hace y registra el equipo autorizado.

1. **Tipo**: estándar (preaprobado y repetible), normal (pasa por evaluación y CAB) o de emergencia (comité reducido, revisión después).
2. **RFC**: motivo, servicios y CI afectados, propietario, fechas, entorno de origen (desarrollo, preproducción, producción).
3. **Riesgo e impacto**: probabilidad por impacto, usuarios afectados, dependencias y ventana.
4. **Plan de implantación**: pasos numerados con responsable, duración y verificación de cada uno.
5. **Pruebas** en preproducción con evidencia y criterio de éxito.
6. **Plan de retroceso**: punto de no retorno, tiempo máximo antes de revertir y quién decide.
7. **CAB**: asistentes, decisión (aprobar, rechazar o aplazar), condiciones y acta.
8. **Revisión posterior**: ¿cumplió? incidencias provocadas, lecciones y cierre.

## Ejemplo
Actualizar el firewall perimetral: cambio normal, riesgo medio (impacto alto, probabilidad baja), probado en preproducción, ventana sábado 02:00 a 04:00, retroceso en 30 minutos con la configuración guardada; CAB aprueba con la condición de comunicar a las sedes.

## Cuándo no usarla
Para el despliegue de código de una aplicación (checklist de despliegue) o una incidencia en curso.

## Formato de salida
RFC en tabla (id, tipo, descripción, riesgo, ventana, responsable, retroceso, aprobadores) y el orden del día del CAB.

## Verificación
Hay plan de retroceso y evidencia de pruebas, el aprobador no es el solicitante y la decisión del CAB queda en acta con fecha.
