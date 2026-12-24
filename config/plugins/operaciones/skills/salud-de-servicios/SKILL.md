---
name: salud-de-servicios
description: "Revisar el estado de contenedores, despliegues y errores con comandos de solo lectura y resumir problemas. Úsala cuando quieran saber si los servicios están bien o haya errores en contenedores."
license: MIT
metadata:
  andromeda-triggers: estado servicios contenedores pods logs errores caído salud monitorización kubectl crashloopbackoff se reinicia contenedores caídos
  andromeda-display-name: Salud de servicios
  andromeda-modes: code, chat
  andromeda-plugin: operaciones
---
Usa solo comandos de lectura (perfiles CLI de Docker/Kubernetes o conectores). Orden: qué está caído o reiniciándose → errores recientes en registros → recursos (CPU/memoria) → cambios recientes. Resume en tabla: servicio · estado · síntoma · causa probable · siguiente paso. No ejecutes nada que cambie el sistema sin pedirlo.

## Cuándo no usarla
Si no hay métricas ni estado de servicios que interpretar.

## Formato de salida
Estado por servicio (ok, degradado, caído), evidencia y siguiente acción.

## Verificación
Separa lo observado de lo supuesto y no recomiendes reinicios sin una causa.
