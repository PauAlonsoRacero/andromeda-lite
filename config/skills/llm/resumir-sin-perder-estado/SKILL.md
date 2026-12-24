---
name: resumir-sin-perder-estado
description: "Compacta una conversación o tarea larga sin perder el estado: decisiones, archivos tocados, pendientes y errores abiertos. Úsala cuando la conversación sea muy larga, haya que compactar el historial, retomar una tarea o pasar el estado a otro modelo."
license: MIT
metadata:
  version: "1.0.0"
  andromeda-model-profile: "true"
  andromeda-triggers: compactar historial estado retomar traspaso handoff pendientes decisiones conversacion conversación larga continuar checkpoint compact
---
Para resumir sin perder estado:

1. Separa en bloques fijos: **Objetivo**, **Decisiones tomadas** (con motivo), **Hecho** (archivos y comandos con resultado real), **Pendiente**, **Errores abiertos**, **Datos que no se deben perder** (ids, rutas, versiones).
2. Copia literal lo que no admite paráfrasis: rutas, comandos, nombres, cifras.
3. Marca lo no confirmado como tal (p. ej. «cancelación solicitada, no confirmada»).
4. Elimina la charla, los intentos descartados y las salidas largas, dejando su conclusión.
5. Si el estado va a otro modelo, ajusta la longitud a su contexto efectivo medido; si es «no medido», sé breve.

## Cuándo no usarla
Para resumir un documento o artículo (usa resumen-de-documento).

## Formato de salida
Los seis bloques en ese orden, con viñetas cortas.

## Verificación
Cada pendiente y cada decisión del historial aparece en el resumen; nada nuevo que no esté en el historial.
