---
name: runbook
description: "Escribir un procedimiento operativo paso a paso, verificable y con vuelta atrás. Úsala cuando pidan documentar cómo se opera o se mantiene un servicio."
license: MIT
metadata:
  andromeda-triggers: runbook procedimiento operativo guía de operación paso a paso mantenimiento
  andromeda-display-name: Runbook operativo
  andromeda-modes: code, chat
  andromeda-plugin: operaciones
---
Formato: Propósito · Cuándo usarlo · Requisitos y permisos · Pasos numerados (cada uno con el comando exacto y cómo comprobar que funcionó) · Vuelta atrás · Contactos. Un paso = una acción. Señala los pasos destructivos en negrita y pide confirmación antes de ellos.

## Cuándo no usarla
Si no hay un procedimiento repetible que documentar o se trata de un incidente en curso.

## Formato de salida
Procedimiento numerado con comprobaciones, comandos y qué hacer si falla un paso.

## Verificación
Cada comando debe poder ejecutarse tal como está escrito; marca los destructivos y cómo deshacerlos.
