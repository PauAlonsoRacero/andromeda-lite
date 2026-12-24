---
name: auditoria-de-documentacion
description: "Audita en solo lectura la documentación y los comentarios de un repositorio: públicos y estructura, cobertura, coherencia entre documentos, hechos y ejemplos comprobados contra el código y frescura, con un informe priorizado. Úsala cuando pidan comprobar si la documentación está al día, es fiable o le falta algo."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "read_file find_files search_files run_command"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Auditoría de documentación"
  andromeda-triggers: "auditar la documentación auditoría de documentación documentación desactualizada documentación obsoleta documentación del proyecto readme desactualizado docs desfasadas comentarios obsoletos documentación fiable docs audit stale docs outdated documentation documentació desfasada"
  andromeda-modes: "code, chat"
  andromeda-network: "none"
  andromeda-invocation: "both"
  upstream-repo: "levnikolaevich/claude-code-skills"
  upstream-path: "plugins/quality-assurance-suite/skills/ln-53-documentation-auditor"
  upstream-commit: "809845957a79a8e470d97a794ab7f19fa4f246b7"
  upstream-license: "MIT"
  upstream-author: "Lev Nikolaevich"
  upstream-adaptation: "reescrita para Andromeda (no es copia literal)"
---
Solo lectura: se informa, no se reescribe (para escribir documentación, redacción técnica).

1. **Alcance y públicos**: qué documentos entran (README, docs/, guías, comentarios) y para quién (quien contribuye, opera, usa o un agente). Lista con `find_files`.
2. **Estructura**: ¿desde el README se llega a todo?, ¿un único sitio por tema?, ¿enlaces internos rotos o documentos huérfanos?
3. **Cobertura y coherencia**: instalación, configuración, uso, errores frecuentes y arquitectura; marca huecos y contradicciones (dos valores distintos para el mismo dato).
4. **Hechos y ejemplos**: contrasta con el código (`search_files`, `read_file`) comandos, variables, rutas, puertos y opciones. Si es seguro, ejecuta un ejemplo con `run_command`. Cada hallazgo es HECHO (comprobado), INFERENCIA o NO COMPROBADO.
5. **Comentarios**: los que contradicen el código, TODO sin responsable, comentarios que explican el qué en vez del porqué.
6. **Frescura**: versiones, fechas y capturas antiguas frente a lo que hay hoy.
7. **Informe** priorizado por daño (alguien seguirá un paso falso > falta un tema > estilo) con la corrección exacta.

## Ejemplo
| Prioridad | Documento | Hallazgo | Tipo | Corrección |
|---|---|---|---|---|
| Alta | INSTALL.md | dice puerto 8000; la configuración usa 8765 | HECHO | cambiar a 8765 |
| Media | docs/api.md | falta el endpoint de exportación | HECHO | añadir sección |

## Cuándo no usarla
Para escribir documentación nueva (redacción técnica), notas de versión u onboarding de un repositorio.

## Formato de salida
Veredicto (fiable / fiable con reservas / no fiable), tabla de hallazgos y «Comprobado X de Y».

## Verificación
Cada hallazgo de prioridad alta cita archivo y línea o la salida que lo demuestra; nada se marca HECHO sin comprobarlo.
