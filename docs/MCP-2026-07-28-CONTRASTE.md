# Contraste del cliente MCP con el texto oficial 2026-07-28 (18.4)

Fuentes leídas: changelog 2026-07-28, página `server/discover`, transporte stdio (sección de compatibilidad hacia atrás), de modelcontextprotocol.io.
Alcance: `backend/app/mcp/protocol.py` (cliente **solo stdio**). **No probado contra un servidor real de esa versión**: solo contra `tests/fixtures/fake_mcp_server.py`.

| Punto del spec | Estado |
|---|---|
| `server/discover` lleva `_meta` (versión, clientInfo, capacidades) | Corregido |
| `serverInfo` viene en `_meta["io.modelcontextprotocol/serverInfo"]` | Corregido (se acepta también el campo antiguo) |
| Error moderno `UnsupportedProtocolVersionError` (-32022, lista `supported`) → elegir de la lista, sin caer a `initialize` | Corregido; sin versión común se rechaza con motivo |
| Cualquier otro error o silencio en discover → servidor antiguo → `initialize` | Ya estaba; no depende de un código concreto |
| Cierre stdio: cerrar stdin, esperar, luego terminar | Corregido |
| `_meta` por petición, `resultType`, `ttlMs`/`cacheScope`, orden determinista de herramientas | Ya estaba |
| `ping`, `logging/setLevel` eliminados | No se envían |
| Roots / Sampling / Logging obsoletos | El cliente solo anuncia `tools` |
| `input_required` (MRTR: `inputRequests`/`inputResponses`/`requestState`) | **No soportado**: error explicado al usuario |
| `notifications/cancelled`, reinicio tras terminación inesperada | **No implementado** |
| `subscriptions/listen`, extensión de tareas | No soportado |
| HTTP/Streamable (cabeceras `Mcp-Method`, `Mcp-Name`) y OAuth (`iss` RFC 9207, CIMD, DCR obsoleto) | No aplica: cliente solo stdio |

Lagunas honestas: el número exacto de código -32022 y la ubicación de `supported` en `error.data` los leí del texto oficial pero el código es tolerante (`supported` o `supportedVersions`). Hasta probar con un servidor real, tómalo como contrastado en papel.
