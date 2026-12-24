---
name: checklist-despliegue
description: "Lista de comprobación antes de desplegar: tests, migraciones, variables, plan de vuelta atrás y monitorización. Úsala cuando vayan a poner una versión en producción."
license: MIT
metadata:
  andromeda-triggers: desplegar despliegue deploy producción release checklist rollback migración
  andromeda-display-name: Preparar un despliegue
  andromeda-modes: code, chat
  andromeda-plugin: ingenieria
---
Antes de desplegar comprueba y marca cada punto:
- Tests y linters en verde en la rama que se despliega (pega la salida).
- Migraciones: reversibles, probadas con datos reales en copia; orden respecto al código.
- Configuración: variables y secretos nuevos presentes en el entorno; nada de valores de prueba.
- Plan de vuelta atrás concreto (comando o versión anterior) y quién lo ejecuta.
- Qué métricas y alertas mirar los primeros 30 minutos y el umbral para revertir.
- Comunicación: quién debe saberlo.
Si falta algo, dilo como bloqueante; no lo des por bueno.

## Cuándo no usarla
Si no hay despliegue previsto o se trata de un incidente en curso.

## Formato de salida
Lista de comprobaciones ordenada por fase (antes, durante, después) con responsable.

## Verificación
Cada punto debe poder marcarse como hecho con una evidencia; incluye cómo volver atrás.
