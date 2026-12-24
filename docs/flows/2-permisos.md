# Flujo 2: pipeline de permisos (inspirado en el modo automático de Claude Code)

```mermaid
flowchart TD
  T[Llamada a herramienta] --> N0{Nivel 0: reglas deny/ask del usuario}
  N0 -- deny --> X[Denegar y devolver al modelo]
  N0 -- ask --> H[Preguntar al humano con acción literal + hash]
  N0 -- sin regla --> N1{Nivel 1: solo lectura de confianza o lectura en workspace}
  N1 -- sí --> OK[Permitir]
  N1 -- no --> N2{Nivel 2: escritura en workspace, sesión NO contaminada y hay versionado}
  N2 -- sí --> OK
  N2 -- no --> N3[Nivel 3: Guard reglas + etapa B opcional]
  N3 -- allow --> OK
  N3 -- deny --> X
  N3 -- duda --> H
  X --> C{¿3 seguidas o 20 totales?}
  C -- sí --> P[Parar el bucle y preguntar]
  C -- no --> R[El modelo busca otra vía]
  OK --> S[Ejecutar dentro del sandbox si procede]
  S --> W[Sonda de inyección sobre la salida]
```

**Texto equivalente.** Implementado en `core/permissions.py` (`PIPELINE`): nivel 0 reglas del usuario (deny gana) → nivel 1 lecturas → nivel 2 escritura en workspace sin contaminación → nivel 3 guard (P49). Las denegaciones las cuenta `core/agent_loop.DenialCounter` (3 seguidas / 20 en total).

**Después de un comando.** `execution/leftovers.py` compara la carpeta antes y después: ganchos y configuración de git que ejecuta programas, carpetas del IDE y de otros asistentes, programas y `.pth` de los entornos de Python y `node_modules/.bin`. Si algo cambió, `harness/command_review.py` lo desactiva y pregunta (`command_leftovers`): dejarlo lo vuelve a poner; denegar, caducar o no tener a nadie lo deja en la papelera. Las comprobaciones automáticas lo deshacen sin preguntar. No se mira el código normal del proyecto ni el interior de los paquetes instalados; un comando en segundo plano se revisa al leerlo, detenerlo o lanzar otro.
