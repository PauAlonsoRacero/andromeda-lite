# ADR SEC-07 — Un solo criterio de permisos en todos los caminos de herramientas

Fecha: 11-nov-2026 · Estado: aceptado · Plan Maestro v10, SEC-07 (G-004, G-067).

## 1. Inventario de caminos que ejecutan herramientas

| Camino | Quién lo dispara | Motor que decide |
|---|---|---|
| Agente (Chat y Code), `POST /api/agent/jobs` | el modelo | `agent/permissions.PermissionEngine` |
| Herramientas MCP del proyecto en Code (`code/mcp_project`) | el modelo | `PermissionEngine` (se registran como `mcp__<servidor>__<herramienta>`) |
| Conectores en el chat (`mcp/executor`, streaming y no streaming) | el modelo | `core/permissions.check` |
| `POST /api/mcp/call` | el usuario | `core/permissions.check` (`source=user`) |
| Bloques ```andromeda:*``` del chat (`core/file_actions`) | el modelo | `core/permissions.check` |
| `POST /api/sandbox/run` | el usuario | `core/permissions.check` + aislamiento (SEC-01) |
| `POST /api/system/open-url` | el usuario | `core/permissions.check` |
| Tareas programadas (`core/schedule_agent`) | el sistema | `PermissionEngine` en modo `plan` (+ concesiones explícitas) |
| CLI (`cli/andromeda_cli.py`) y extensión de VS Code | el usuario | ninguno propio: llaman a las rutas HTTP de arriba |

## 2. Hipótesis H-04: confirmada, y es correcta

`PermissionEngine.decide` deniega con «herramienta desconocida» cualquier `mcp__*` que no esté en el registro local. Es fallar cerrado: los conectores globales no se registran en el agente, así que el agente no puede usarlos. No se cambia. Las herramientas MCP del proyecto sí se registran y se deciden con las reglas normales: lectura si el usuario la declaró en `read_only_tools`; si no, se pregunta, y en Plan se deniega. Lo prueban `tests/test_v10_sec07_matriz_permisos.py::test_h04_*`, con un servidor simulado de lectura y otro de escritura.

## 3. Lo que encontró la matriz

Se cruzaron 7 herramientas (integradas, MCP verificada y MCP no verificada de lectura y de escritura) × 2 modos (plan, accept_edits) × 2 contextos (con y sin contenido externo). Salieron 5 discrepancias en los dos modos que tienen ambos caminos, y en todas el permisivo era el chat:

1. Una herramienta de un conector **no verificado** llamada `get_…`, `list_…` o `search_…` se trataba como lectura por su nombre (el nombre lo elige el servidor). Se permitía **incluso en modo Plan**; el agente la deniega.
2. En `accept_edits`, una escritura del modelo en un servicio externo (`create_issue`) pasaba sin preguntar; el agente pregunta.

## 4. Decisiones

- **Se endurece el lado permisivo; nunca se amplía el estricto.** En `core/permissions._prepara`, una herramienta con `open_world` que no declara de forma fiable que solo lee deja de ser «lectura» por su nombre. En `nivel2`, el modelo actuando en un servicio externo (`open_world`, sin solo lectura) se confirma.
- **La declaración de solo lectura llega al motor.** Si el conector es de confianza (`trust: trusted` + `readOnlyHint`) o el usuario lista la herramienta en `read_only_tools`, el ejecutor lo marca en las anotaciones y es lectura en los dos caminos.
- **«Preguntar» en el chat ya no es «bloqueado sin salida».** Hasta ahora el chat no tenía tarjeta de aprobación para MCP. Ahora la llamada queda pendiente, ligada al hash exacto de herramienta + argumentos y con caducidad de 120 s, y aparece en la tarjeta de acciones del mensaje. Al aprobarla se ejecuta esa llamada exacta una vez (`POST /api/files/actions/approve`, `kind: mcp_call`). El modelo no ve el resultado de la llamada aprobada; si hace falta, el usuario se lo dice en el siguiente mensaje.
- **Los modos «ask» del agente y «manual» del chat son distintos.** «ask» deja crear archivos nuevos y pregunta al cambiar algo existente; «manual» lo pregunta todo. No se igualan: hacerlo exigía relajar uno o endurecer el modo por defecto del agente, y es trabajo de CODE-03 («Modos de permisos efectivos»). La matriz exige decisión idéntica en los modos que existen en los dos caminos (plan, accept_edits).
- **Analizador:** `JSON_TOOL_RE` se sustituye por `json.JSONDecoder.raw_decode` (G-067). Si el modelo intenta una llamada que no se puede leer, recibe un aviso (`malformed_tool_call_hint`) una sola vez por turno, en lugar de ignorarla en silencio.

## 5. Consecuencia que se nota

En el chat, leer de un conector no verificado (los 32 del catálogo lo son: ninguno tiene `trust: trusted`) pasa a pedir aprobación, como ya hacía el agente. Para evitarlo con un conector concreto, el usuario declara sus herramientas de lectura en `read_only_tools`; poder hacerlo desde la interfaz es trabajo de UI-01.

## 6. Pendiente (HAR-01)

Unificar los dos motores en un despachador común. Este ADR deja la decisión igual en los caminos, pero no fusiona el código.
