# Contraste del cliente MCP con la especificación 2026-07-28 (Fase 8.1)

**Fuente primaria leída el 2026-10-29:** changelog oficial `docs/specification/2026-07-28/changelog.mdx` del repositorio `modelcontextprotocol/modelcontextprotocol` (vía GitHub). La página **no dice** si la revisión es final o candidata a versión; la especificación puede cambiar. **No se ha probado contra servidores MCP reales de terceros**, solo contra el servidor simulado `tests/fixtures/fake_mcp_server.py`.

## Hallazgo importante
La versión 2026-07-28 del cliente (F49) se escribió a partir de la **descripción del prompt, no de la especificación**. El contraste encontró **dos errores reales**, ya corregidos:
1. Las claves de `_meta` iban **sin espacio de nombres** (`protocolVersion`, `clientInfo`, `capabilities`). La spec exige `io.modelcontextprotocol/protocolVersion`, `…/clientCapabilities` (obligatorias) y `…/clientInfo` (recomendada).
2. Tras `server/discover` el cliente **seguía enviando `initialize`** (eliminado en 2026-07-28) y luego `notifications/initialized`. Ahora, si el servidor anuncia 2026-07-28, no se envía ninguno de los dos.

## Tabla requisito → estado
| Requisito (changelog) | Estado | Prueba |
|---|---|---|
| Sin `initialize` ni `notifications/initialized` ni sesiones (`Mcp-Session-Id`) | **Implementado** (stdio: no se envían; no hay HTTP) | `test_a_*`, `test_a2_*` |
| `_meta` con `io.modelcontextprotocol/protocolVersion` y `…/clientCapabilities`; `…/clientInfo` recomendada | **Implementado** (corregido hoy) | `test_meta_keys_use_official_namespace` |
| `server/discover` (el servidor DEBE implementarlo; sirve de sonda en STDIO). **La forma de la petición/respuesta no la especifica el changelog** | **Implementado como sonda** con plazo corto; acepta `supportedVersions` o `protocolVersion` (esquema **no verificado**) | `test_a_*`, `test_b_*` |
| Cliente bimodal: si falla discover, `initialize` con 2025-11-25 | **Implementado** | `test_b_*`, `test_b2_*` |
| `resultType` (`complete`\|`input_required`); ausente = `complete` | **Implementado** | `test_c_*`, F49 |
| MRTR: `input_required` + `inputRequests` → el cliente reintenta con `inputResponses` | **Decisión: NO implementado** (rechazo claro; coherente con A44, sin elicitation). No se reintenta. | `test_c_*`, `test_c2_*` |
| `subscriptions/listen` (sustituye a `resources/subscribe` y al GET) | **No implementado / no aplica** (Lite no usa recursos ni notificaciones de lista) | — |
| Eliminados `ping`, `logging/setLevel`, `notifications/roots/list_changed` | **No se usan** | `test_roots_sampling_logging_are_not_implemented` |
| Tasks → extensión `io.modelcontextprotocol/tasks` (`tasks/get`; `tasks/list` eliminado) | **No implementado** | — |
| Roots, Sampling, Logging **deprecados** | **No implementados** a propósito (Sampling daría acceso al LLM local al servidor) | `test_roots_sampling_*` |
| HTTP+SSE deprecado; sin reanudación SSE (`Last-Event-ID`) | **No aplica**: solo stdio | `test_e_*` |
| Servidores DEBERÍAN devolver `tools/list` en orden determinista | **Implementado en el cliente**: orden (servidor, nombre) aunque el servidor no lo haga | `test_d_*` |
| `ttlMs` / `cacheScope` en `tools/list`… | **`ttlMs` implementado** (caduca y refresca); `cacheScope` no se usa | F49 `test_ttl_*` |
| Contexto de traza `traceparent`/`tracestate`/`baggage` en `_meta` | **`traceparent` implementado** (contextvar `TRACE_CONTEXT`; ausente por defecto). `tracestate` y `baggage` no. Guardarlo en los eventos 0.4: **no cableado** | `test_traceparent_*` |
| OAuth: `iss` (RFC 9207), credenciales por emisor, Client ID Metadata Documents, DCR deprecado | **No aplica hoy** (sin cliente OAuth/HTTP). Test centinela: falla el día que aparezca un flujo OAuth para obligar a implementarlo | `test_e_*` |
| Cabeceras `Mcp-Method` / `Mcp-Name` en Streamable HTTP | **No aplica** (solo stdio) | — |
| Códigos de error renumerados: `HeaderMismatch` -32001→-32020, `MissingRequiredClientCapability` -32003→-32021, `UnsupportedProtocolVersion` -32004→-32022 | **No manejados por código**: cualquier `error` JSON-RPC se registra y la llamada falla. Documentado. | `test_error_code_renumbering_documented` |
| Recurso no encontrado: -32002 → -32602 | **No aplica** (no se leen recursos) | — |

## Qué no se hizo
- El SDK oficial `mcp` 2.x no se evaluó (no sé si ya implementa 2026-07-28; no lo leí).
- Forma exacta de `server/discover`: el changelog no la define; hay que leer la página del protocolo base (`/specification/2026-07-28/basic`) antes de endurecer el parseo.
- Nada contra servidores reales.
