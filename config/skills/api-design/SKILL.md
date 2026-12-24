---
name: api-design
description: 'Diseñar o revisar una API REST o RPC: nombres de rutas, códigos de estado, versionado, paginación y contratos de request/response. Úsala cuando se diseñe o revise una API / use when designing an API.'
license: MIT
metadata:
  andromeda-triggers: endpoint endpoints REST API ruta contrato versionado paginación design API REST endpoints routes versioning pagination
  andromeda-specialists: software-engineering
  andromeda-display-name: API Design Review
---
Al diseñar o revisar una API:

1. **Recursos y verbos**: sustantivos en plural y verbos HTTP con significado (no `/getUser`, sino `GET /users/{id}`). Acciones que no son CRUD, como subrecurso (`POST /pedidos/{id}/cancelacion`).
2. **Códigos de estado**: 200/201/204 según haya cuerpo o recurso nuevo; 400 petición mal formada, 422 válida pero rechazada por reglas, 401 sin identidad, 403 sin permiso, 404, 409 conflicto de estado, 429 límite.
3. **Errores con un único formato** en toda la API, con un código legible además del estado HTTP y sin trazas internas.
4. **Listas paginadas** (cursor u offset) siempre que puedan crecer, con límite máximo.
5. **Versionado** desde el día uno (`/v1/`) aunque solo haya una versión; un cambio incompatible es una versión nueva.
6. **Idempotencia** donde importe (clave de idempotencia en `POST` de pagos; `PUT` y `DELETE` repetibles).
7. **Datos sensibles**: nunca en la URL; las respuestas no devuelven más campos de los necesarios.

Si revisas una API existente en el proyecto, lee sus rutas y esquemas con `search_files` antes de opinar. Propón el contrato completo antes de la implementación.

## Ejemplo
`POST /v1/pedidos` con `Idempotency-Key` → 201 y `Location: /v1/pedidos/123`; repetir la misma clave → 201 con el mismo pedido; stock insuficiente → 409 `{"code": "sin_stock", "message": "…"}`.

## Versión compacta
Rutas con sustantivos en plural y verbos HTTP. Códigos de estado correctos (400, 401, 403, 404, 409, 422). Un formato de error único. Paginación en listas. Versión en la ruta. Da el contrato con un ejemplo de petición y respuesta.

## Ampliación
- Escribe el contrato en OpenAPI y genera los ejemplos desde él para que no se desincronicen.
- Compatibilidad: añadir campos opcionales no rompe; quitar o renombrar sí. Documenta la retirada con fecha.
- Límites de uso por cliente con cabeceras de cuota y `Retry-After`.
- Para RPC o gRPC: nombres de método con verbo, mensajes versionados y errores tipados.

## Cuándo no usarla
Si ya existe un contrato aprobado y solo se pide implementarlo; si la pregunta es sobre consumir una API ajena.

## Formato de salida
Recurso/ruta, método, esquema de petición y respuesta, códigos de error y un ejemplo; en lista o tabla.

## Verificación
Para listados, define el orden total, cómo continuar y qué pasa si cambia la colección entre peticiones. Especifica el último lote y los errores de entrada.

Si el caso exige profundizar en «Paginación estable», tras activar la skill con `use_skill`, llama a `skill_resource` con `name="api-design"` y `file="references/cursor.md"`. Para contrastar la regla, carga `assets/cursor.json` con la misma herramienta, calcula el resultado y compáralo con `expected`. Es un caso sintético. Repite la comprobación con el material real y señala cualquier limitación.

Comprueba que cada ruta tiene verbo coherente, códigos de estado explícitos y que ningún campo sensible sale en las respuestas.
